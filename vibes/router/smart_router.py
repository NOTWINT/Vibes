"""LLM-backed SmartRouter (Gemini Flash + OpenAI-compatible) supporting Dictation, Action, Rewrite, Hinglish, and Vision."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import weakref

import httpx

from vibes.config import VibesConfig
from vibes.models import (
    ActionStep,
    ActionType,
    DesktopStepPlan,
    RouterIntent,
    RouterResult,
    ShellCommandPlan,
    VibesMode,
    WebStepAction,
    WebStepPlan,
    WindowContext,
)
from vibes.router.fast_path import FastPathRouter
from vibes.router.site_resolver import SiteResolver
from vibes.router.text_cleanup import apply_custom_vocabulary, deterministic_cleanup

logger = logging.getLogger("vibes.smart_router")

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)

REWRITE_TRIGGER_RE = re.compile(
    r"\b(?:rewrite|make this|fix this|shorten|translate|bullet points|add type hints|formal|casual|summarize this|rephrase|polish this)\b",
    re.IGNORECASE,
)

ASK_SCREEN_TRIGGER_RE = re.compile(
    r"\b(?:explain this error|what'?s on my screen|what is on my screen|summarize this page|what'?s wrong with this code|read this|ask screen)\b",
    re.IGNORECASE,
)


def is_rewrite_trigger(transcript: str) -> bool:
    return bool(REWRITE_TRIGGER_RE.search(transcript or ""))


def is_ask_screen_trigger(transcript: str) -> bool:
    return bool(ASK_SCREEN_TRIGGER_RE.search(transcript or ""))


REFUSAL_PATTERNS = [
    r"cannot fulfill this request",
    r"against (?:my|the) safety (?:guidelines|policies)",
    r"as an ai (?:language model|assistant),? i (?:cannot|am not able)",
    r"unable to (?:assist|help) with this request",
    r"offensive or inappropriate",
    r"i am unable to provide",
    r"violates safety guidelines",
]


def is_refusal_response(text: str) -> bool:
    """Detect corporate RLHF refusal templates in LLM output (ported from GYAL_OS)."""
    if not text:
        return False
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in REFUSAL_PATTERNS)


def extract_json_object(raw_text: str) -> dict:
    """Strip optional markdown code fences and parse JSON dict."""
    cleaned = raw_text.strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


class SmartRouter:
    """Routes transcripts via Gemini or OpenAI-compatible endpoints with offline fallback."""

    def __init__(
        self,
        config: VibesConfig,
        app_launcher=None,
        skill_registry=None,
        learning_engine=None,
        mcp_hub=None,
        cartridge_manager=None,
        vision_context_provider=None,
    ) -> None:
        self.config = config
        self.fast_path = FastPathRouter()
        self.site_resolver = SiteResolver(bookmarks=config.custom_bookmarks, smart_router=self)
        self.app_launcher = app_launcher
        self.skill_registry = skill_registry
        self.learning_engine = learning_engine
        self.mcp_hub = mcp_hub
        self.cartridge_manager = cartridge_manager
        self.vision_context_provider = vision_context_provider
        self._conversation_turns: list[tuple[float, str, str]] = []
        self._loop_clients: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

    def _get_async_client(self) -> httpx.AsyncClient | None:
        """Return a loop-local persistent httpx.AsyncClient for TLS connection pooling."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        client = self._loop_clients.get(loop)
        if client is None or getattr(client, "is_closed", False):
            client = httpx.AsyncClient(
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
            self._loop_clients[loop] = client
        return client

    async def _post_json(
        self, url: str, timeout: httpx.Timeout, headers: dict | None = None, json_body: dict | None = None
    ) -> httpx.Response:
        client = self._get_async_client()
        if client is not None and hasattr(client, "post") and not hasattr(client, "__aenter__"):
            # Fallback if mocked
            return await client.post(url, headers=headers, json=json_body, timeout=timeout)
        if client is not None and httpx.AsyncClient is type(client):
            return await client.post(url, headers=headers, json=json_body, timeout=timeout)
        async with httpx.AsyncClient(timeout=timeout) as temp_client:
            return await temp_client.post(url, headers=headers, json=json_body)

    def close(self) -> None:
        """Close any cached HTTP clients on shutdown."""
        for loop, client in list(self._loop_clients.items()):
            try:
                if not getattr(client, "is_closed", False) and not loop.is_closed():
                    asyncio.run_coroutine_threadsafe(client.aclose(), loop)
            except Exception:
                pass
        self._loop_clients.clear()

    def clear_conversation(self) -> None:
        self._conversation_turns.clear()

    def add_conversation_turn(self, user_text: str, assistant_text: str) -> None:
        now = time.monotonic()
        self._conversation_turns = [
            t for t in self._conversation_turns if (now - t[0]) <= 180.0
        ][-4:]
        self._conversation_turns.append((now, user_text, assistant_text))

    def get_recent_turns(self) -> list[dict[str, str]]:
        now = time.monotonic()
        self._conversation_turns = [
            t for t in self._conversation_turns if (now - t[0]) <= 180.0
        ]
        return [{"user": u, "assistant": a} for _, u, a in self._conversation_turns]

    @staticmethod
    def _build_timeout(is_heavy: bool = False) -> httpx.Timeout:
        return httpx.Timeout(connect=5.0, read=35.0 if is_heavy else 25.0, write=10.0, pool=5.0)

    def _resolve_tone(self, process_name: str) -> str:
        proc = (process_name or "").lower().strip()
        return self.config.app_tones.get(proc, "professional")

    def _language_instructions(self) -> str:
        lm = self.config.language_mode
        if lm == "hinglish_roman":
            return (
                "- LANGUAGE MODE (hinglish_roman): Output natural Romanized Hinglish using Latin script "
                "(e.g., 'bhai 10 min mein aata hu'). NEVER output Devanagari script unless explicitly asked.\n"
            )
        if lm == "hinglish_to_english":
            return (
                "- LANGUAGE MODE (hinglish_to_english): The speaker may speak Hindi or Hinglish. "
                "Translate and polish the meaning into crisp, fluent English.\n"
            )
        return (
            "- MULTILINGUAL MIRRORING: If the user speaks in Hindi or Hinglish, understand it naturally "
            "and reply in concise, natural Hinglish (matching your active persona) unless the user asks for pure English.\n"
        )

    def _build_system_prompt(self, tone: str) -> str:
        from vibes.persona.tars_dials import format_dial_directives

        dial_line = format_dial_directives(self.config.persona.dials)
        cart_hint = ""
        if self.cartridge_manager is not None:
            h = self.cartridge_manager.get_prompt_hint()
            if h:
                cart_hint = f"\nACTIVE CARTRIDGE FRAMING: {h}"
        return (
            "You are Vibes, an ultra-low-latency Windows 11 voice assistant.\n"
            f"{dial_line}{cart_hint}\n"
            "Return ONLY valid JSON matching this exact schema:\n"
            '{"intent": "DICTATE" | "ACTION" | "HYBRID" | "REWRITE" | "ASK_SCREEN" | "SCREEN_REACT" | "MCP_TOOL", "cleaned_text": "...", '
            '"actions": [{"type": "TYPE|CLICK|SCROLL|OPEN_APP|SWITCH_WINDOW|WINDOW_OP|HOTKEY|OPEN_URL|SCREEN_REACT|MCP_TOOL", "args": {...}}]}\n\n'
            "DICTATION RULES (Wispr Flow parity):\n"
            "- Strip filler words (um, uh, like, you know, basically).\n"
            "- Resolve mid-sentence self-corrections ('send it at 4 actually make that 5' -> 'send it at 5').\n"
            "- Fix grammar, capitalization, and punctuation; format spoken lists cleanly.\n"
            "- Note: Transcripts come from raw STT; infer obvious phonetic mishearings of website/app names.\n"
            f"- Adapt tone to '{tone}' (casual: relaxed; professional: crisp & polished; technical: literal, preserve code terms).\n"
            f"{self._language_instructions()}\n"
            "SPECIAL INTENTS:\n"
            "- SCREEN_REACT: Reserve STRICTLY for open-ended reaction/roast requests ('react to this', 'roast my screen', 'comment on this').\n"
            "- ASK_SCREEN PRIORITY: If the user asks ANY specific QUESTION about what is visible on screen (comparing, picking, counting, reading, rating, or identifying items/thumbnails), ALWAYS return intent='ASK_SCREEN' — NEVER 'SCREEN_REACT' and NEVER plain text chat.\n"
            "- NEVER click browser AI sidebars (Edge Copilot, Discover, Bing Chat) or launch the Windows Copilot app when the user asks to react to, comment on, judge, summarize, or explain the screen — ALWAYS return SCREEN_REACT or ASK_SCREEN.\n"
            "- REWRITE: If selected_text is provided and the user gives an editing instruction (rewrite, shorten, formal, casual, bullet points, add type hints, translate), "
            "return intent='REWRITE' with ONLY the transformed replacement text in cleaned_text and actions=[].\n"
            "- ASK_SCREEN: If a screenshot is attached and the user asks about what is on their screen, "
            "return intent='ASK_SCREEN' with a concise, helpful markdown answer in cleaned_text and actions=[].\n"
            "- MCP_TOOL: If mcp_tools are provided and the user's request maps to one of them, return intent='MCP_TOOL' with actions=[{\"type\": \"MCP_TOOL\", \"args\": {\"server\": \"...\", \"tool\": \"...\", \"arguments\": {...}}}].\n\n"
            "ROUTING RULES:\n"
            "- If mode is DICTATE, ALWAYS return intent='DICTATE' with a single TYPE action (unless REWRITE applies).\n"
            "- If mode is AUTO and is_input_focused is true, strongly prefer DICTATE unless the user gives an explicit OS/UI command.\n"
            "- If mode is AUTO and is_input_focused is FALSE (no text box is active), NEVER return DICTATE for conversational or reaction phrases — return SCREEN_REACT or ASK_SCREEN with a short in-character reply in cleaned_text.\n"
            "- For CLICK actions, reference node_id and label from the provided uia_nodes list.\n"
            "- Multi-step plans are allowed up to 5 steps max.\n"
        )

    def _build_user_payload(
        self,
        transcript: str,
        mode: VibesMode,
        context: WindowContext,
        selected_text: str | None = None,
    ) -> str:
        payload: dict = {
            "transcript": transcript,
            "mode": mode.value,
            "language_mode": self.config.language_mode,
            "process_name": context.process_name,
            "window_title": context.window_title,
            "is_input_focused": context.is_input_focused,
            "custom_vocabulary": self.config.custom_vocabulary,
            "uia_nodes": [n.model_dump() for n in context.nodes[:60]],
        }
        if selected_text:
            payload["selected_text"] = selected_text
        if self.mcp_hub is not None:
            catalog = self.mcp_hub.get_compact_tool_catalog()
            if catalog:
                payload["mcp_tools"] = catalog
        recent = self.get_recent_turns()
        if recent:
            payload["conversation_history"] = recent
        if callable(self.vision_context_provider):
            try:
                vis_ctx = self.vision_context_provider()
                if vis_ctx:
                    payload["live_vision_context"] = vis_ctx
            except Exception:
                pass
        return json.dumps(payload, ensure_ascii=False)

    async def route(
        self,
        transcript: str,
        mode: VibesMode,
        context: WindowContext,
        hints_active: bool = False,
        clipboard_active: bool = False,
        selected_text: str | None = None,
        screenshot_b64: str | None = None,
    ) -> RouterResult:
        if not transcript.strip():
            return RouterResult(intent=RouterIntent.DICTATE, cleaned_text="", actions=[], source="fast_path")

        # 1. Try <30ms local FastPathRouter first (when not locked to DICTATE and not vision/rewrite)
        if not screenshot_b64 and not (selected_text and is_rewrite_trigger(transcript)):
            fast = self.fast_path.route(
                transcript,
                mode=mode,
                context=context,
                hints_active=hints_active,
                clipboard_active=clipboard_active,
                snippets=self.config.snippets,
                webhooks=self.config.webhooks,
                routines=self.config.routines,
                custom_bookmarks=self.config.custom_bookmarks,
                site_resolver=self.site_resolver,
                app_launcher=self.app_launcher,
                skill_registry=self.skill_registry,
                learning_engine=self.learning_engine,
            )
            if fast is not None:
                return fast

        tone = self._resolve_tone(context.process_name)

        # 2. Try LLM SmartRouter
        try:
            if self.config.llm.backend == "gemini":
                raw_json = await self._call_gemini(
                    transcript, mode, context, tone, selected_text=selected_text, screenshot_b64=screenshot_b64
                )
            else:
                raw_json = await self._call_openai_compatible(
                    transcript, mode, context, tone, selected_text=selected_text, screenshot_b64=screenshot_b64
                )

            if self.config.llm.abliterated_fallback_enabled and is_refusal_response(raw_json):
                logger.info("Refusal detected from primary LLM; rerouting to abliterated fallback model.")
                raw_json = await self._call_openai_compatible(
                    transcript,
                    mode,
                    context,
                    tone,
                    selected_text=selected_text,
                    screenshot_b64=screenshot_b64,
                    base_url_override=self.config.llm.abliterated_fallback_url,
                    model_override=self.config.llm.abliterated_fallback_model,
                )

            parsed = extract_json_object(raw_json)
            result = RouterResult.model_validate(parsed)
            if (
                self.config.llm.abliterated_fallback_enabled
                and not result.actions
                and is_refusal_response(result.cleaned_text)
            ):
                logger.info("Refusal detected in RouterResult.cleaned_text; rerouting to abliterated fallback.")
                raw_json = await self._call_openai_compatible(
                    transcript,
                    mode,
                    context,
                    tone,
                    selected_text=selected_text,
                    screenshot_b64=screenshot_b64,
                    base_url_override=self.config.llm.abliterated_fallback_url,
                    model_override=self.config.llm.abliterated_fallback_model,
                )
                result = RouterResult.model_validate(extract_json_object(raw_json))
            result.source = "smart"

            if result.cleaned_text:
                result.cleaned_text = apply_custom_vocabulary(
                    result.cleaned_text, self.config.custom_vocabulary
                )

            if result.intent == RouterIntent.SCREEN_REACT:
                result.actions = [ActionStep(type=ActionType.SCREEN_REACT)]
                return result

            if result.intent == RouterIntent.MCP_TOOL:
                return result

            if screenshot_b64 or result.intent == RouterIntent.ASK_SCREEN:
                result.intent = RouterIntent.ASK_SCREEN
                result.actions = [
                    ActionStep(type=ActionType.ASK_SCREEN, args={"answer": result.cleaned_text})
                ]
                return result

            if (selected_text and is_rewrite_trigger(transcript)) or result.intent == RouterIntent.REWRITE:
                result.intent = RouterIntent.REWRITE
                if result.cleaned_text:
                    result.actions = [
                        ActionStep(type=ActionType.TYPE, args={"text": result.cleaned_text, "submit": False})
                    ]
                return result

            if mode == VibesMode.DICTATE:
                text = result.cleaned_text or deterministic_cleanup(
                    transcript, self.config.custom_vocabulary, tone
                )
                return RouterResult(
                    intent=RouterIntent.DICTATE,
                    cleaned_text=text,
                    actions=[ActionStep(type=ActionType.TYPE, args={"text": text, "submit": False})],
                    source="smart",
                )

            if mode == VibesMode.AUTO and not context.is_input_focused and result.intent == RouterIntent.DICTATE:
                reply = result.cleaned_text or "I'm listening. Focus a text box to dictate, or ask me about your screen."
                return RouterResult(
                    intent=RouterIntent.ASK_SCREEN,
                    cleaned_text=reply,
                    actions=[ActionStep(type=ActionType.ASK_SCREEN, args={"answer": reply})],
                    source="smart",
                )

            if result.intent == RouterIntent.DICTATE and not result.actions and result.cleaned_text:
                result.actions = [
                    ActionStep(
                        type=ActionType.TYPE,
                        args={"text": result.cleaned_text, "submit": False},
                    )
                ]
            return result

        except Exception as exc:
            logger.warning("SmartRouter LLM failed (%s); using offline fallback.", exc)
            if screenshot_b64:
                return RouterResult(
                    intent=RouterIntent.ASK_SCREEN,
                    cleaned_text=f"Ask Screen unavailable: {exc}",
                    actions=[ActionStep(type=ActionType.ASK_SCREEN, args={"answer": f"Ask Screen unavailable: {exc}"})],
                    source="offline_fallback",
                )
            return self.offline_fallback(transcript, mode, tone, is_input_focused=context.is_input_focused)

    def offline_fallback(
        self,
        transcript: str,
        mode: VibesMode,
        tone: str = "professional",
        is_input_focused: bool = True,
    ) -> RouterResult:
        """Deterministic fallback when no LLM API or local server is reachable."""
        cleaned = deterministic_cleanup(
            transcript,
            vocab=self.config.custom_vocabulary,
            tone=tone,
        )
        if mode == VibesMode.AUTO and not is_input_focused:
            return RouterResult(
                intent=RouterIntent.ASK_SCREEN,
                cleaned_text=cleaned,
                actions=[ActionStep(type=ActionType.ASK_SCREEN, args={"answer": cleaned})],
                source="offline_fallback",
            )
        return RouterResult(
            intent=RouterIntent.DICTATE,
            cleaned_text=cleaned,
            actions=[ActionStep(type=ActionType.TYPE, args={"text": cleaned, "submit": False})],
            source="offline_fallback",
        )

    async def _call_gemini(
        self,
        transcript: str,
        mode: VibesMode,
        context: WindowContext,
        tone: str,
        selected_text: str | None = None,
        screenshot_b64: str | None = None,
    ) -> str:
        api_key = self.config.llm.gemini_api_key or os.environ.get("GEMINI_API_KEY", "")
        if not api_key:
            raise RuntimeError("No Gemini API key configured.")

        model = self.config.llm.gemini_model or "gemini-4-hydrogen"
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        parts: list[dict] = [
            {"text": self._build_user_payload(transcript, mode, context, selected_text=selected_text)}
        ]
        if screenshot_b64:
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": screenshot_b64}})

        body = {
            "systemInstruction": {"parts": [{"text": self._build_system_prompt(tone)}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        timeout = self._build_timeout(is_heavy=bool(screenshot_b64))
        last_exc: Exception | None = None
        for attempt in range(2):
            t0 = time.perf_counter()
            try:
                resp = await self._post_json(url, timeout=timeout, json_body=body)
                resp.raise_for_status()
                data = resp.json()
                break
            except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                status = getattr(getattr(exc, "response", None), "status_code", "timeout")
                logger.warning("Gemini HTTP error status=%s elapsed=%.1fms (attempt %d): %s", status, elapsed_ms, attempt + 1, exc)
                last_exc = exc
                if attempt == 0 and (status == "timeout" or (isinstance(status, int) and status >= 500)):
                    continue
                raise
        else:
            if last_exc:
                raise last_exc

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Empty Gemini candidates.")
        out_parts = candidates[0].get("content", {}).get("parts") or []
        return "".join(p.get("text", "") for p in out_parts)

    async def _call_openai_compatible(
        self,
        transcript: str,
        mode: VibesMode,
        context: WindowContext,
        tone: str,
        selected_text: str | None = None,
        screenshot_b64: str | None = None,
        base_url_override: str | None = None,
        model_override: str | None = None,
    ) -> str:
        base_url = (base_url_override or self.config.llm.openai_base_url).rstrip("/")
        api_key = (
            self.config.llm.openai_api_key
            or os.environ.get("OPENAI_API_KEY", "")
            or os.environ.get("GROQ_API_KEY", "")
            or "local-no-key"
        )
        url = f"{base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}

        user_text = self._build_user_payload(transcript, mode, context, selected_text=selected_text)
        if screenshot_b64:
            user_content: str | list[dict] = [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{screenshot_b64}"}},
            ]
        else:
            user_content = user_text

        body = {
            "model": model_override or self.config.llm.openai_model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": self._build_system_prompt(tone)},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
        }
        timeout = self._build_timeout(is_heavy=bool(screenshot_b64))
        last_exc: Exception | None = None
        for attempt in range(2):
            t0 = time.perf_counter()
            try:
                resp = await self._post_json(url, timeout=timeout, headers=headers, json_body=body)
                if resp.status_code == 400:
                    body.pop("response_format", None)
                    resp = await self._post_json(url, timeout=timeout, headers=headers, json_body=body)
                resp.raise_for_status()
                data = resp.json()
                break
            except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                status = getattr(getattr(exc, "response", None), "status_code", "timeout")
                logger.warning("OpenAI-compat HTTP error status=%s elapsed=%.1fms (attempt %d): %s", status, elapsed_ms, attempt + 1, exc)
                last_exc = exc
                if attempt == 0 and (status == "timeout" or (isinstance(status, int) and status >= 500)):
                    continue
                raise
        else:
            if last_exc:
                raise last_exc

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Empty OpenAI-compatible choices.")
        return str(choices[0].get("message", {}).get("content", ""))

    async def test_connection(self) -> tuple[bool, str]:
        """Verify LLM endpoint connectivity for the Settings UI."""
        try:
            dummy_ctx = WindowContext(
                hwnd=0,
                process_name="notepad.exe",
                window_title="Test",
                is_input_focused=True,
                nodes=[],
            )
            if self.config.llm.backend == "gemini":
                raw = await self._call_gemini("hello world", VibesMode.DICTATE, dummy_ctx, "professional")
            else:
                raw = await self._call_openai_compatible(
                    "hello world", VibesMode.DICTATE, dummy_ctx, "professional"
                )
            parsed = extract_json_object(raw)
            RouterResult.model_validate(parsed)
            return True, f"Connected ({self.config.llm.backend})"
        except Exception as exc:
            return False, f"Failed: {exc}"

    async def _call_llm_json(
        self, system_prompt: str, user_text: str, timeout_override: httpx.Timeout | None = None
    ) -> dict:
        """Shared JSON-mode LLM call across Gemini & OpenAI-compatible backends with 1 retry."""
        timeout = timeout_override or self._build_timeout(is_heavy=True)
        last_exc: Exception | None = None
        for attempt in range(2):
            t0 = time.perf_counter()
            try:
                if self.config.llm.backend == "gemini":
                    api_key = self.config.llm.gemini_api_key or os.environ.get("GEMINI_API_KEY", "")
                    if not api_key:
                        raise RuntimeError("No Gemini API key configured.")
                    model = self.config.llm.gemini_model or "gemini-4-hydrogen"
                    url = (
                        f"https://generativelanguage.googleapis.com/v1beta/models/"
                        f"{model}:generateContent?key={api_key}"
                    )
                    body = {
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
                        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                    }
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(url, json=body)
                        resp.raise_for_status()
                        data = resp.json()
                    parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts") or []
                    raw = "".join(p.get("text", "") for p in parts)
                else:
                    base_url = self.config.llm.openai_base_url.rstrip("/")
                    api_key = (
                        self.config.llm.openai_api_key
                        or os.environ.get("OPENAI_API_KEY", "")
                        or os.environ.get("GROQ_API_KEY", "")
                        or "local-no-key"
                    )
                    url = f"{base_url}/chat/completions"
                    headers = {"Authorization": f"Bearer {api_key}"}
                    body = {
                        "model": self.config.llm.openai_model,
                        "temperature": 0.1,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_text},
                        ],
                        "response_format": {"type": "json_object"},
                    }
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        resp = await client.post(url, headers=headers, json=body)
                        if resp.status_code == 400:
                            body.pop("response_format", None)
                            resp = await client.post(url, headers=headers, json=body)
                        resp.raise_for_status()
                        data = resp.json()
                    raw = str((data.get("choices") or [{}])[0].get("message", {}).get("content", ""))

                return extract_json_object(raw)
            except Exception as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                status = getattr(getattr(exc, "response", None), "status_code", "error")
                logger.warning("LLM JSON call failed status=%s elapsed=%.1fms (attempt %d): %s", status, elapsed_ms, attempt + 1, exc)
                last_exc = exc
        raise RuntimeError(f"LLM planning failed: {last_exc}")

    async def resolve_official_url(self, query: str) -> str | None:
        """Resolve an unknown brand/site query to its official HTTPS URL within 3.5s."""
        try:
            sys_prompt = 'Return ONLY valid JSON: {"url": "https://..."} for the official website of the query.'
            timeout = httpx.Timeout(connect=2.0, read=3.5, write=2.0, pool=2.0)
            parsed = await self._call_llm_json(sys_prompt, query, timeout_override=timeout)
            url = str(parsed.get("url", "")).strip()
            if url.startswith(("http://", "https://")):
                return url
        except Exception:
            pass
        return None

    async def plan_web_step(self, goal: str, dom_snapshot: dict, history: list[str]) -> WebStepPlan:
        """Plan the next Playwright WebAgent step from distilled DOM and history."""
        sys_prompt = (
            "You are Vibes WebAgent. Plan ONE next browser action as strict JSON:\n"
            '{"action": "GOTO|CLICK|TYPE|PRESS|SCROLL|BACK|NEW_TAB|SWITCH_TAB|EXTRACT|DONE", "args": {...}, "thought": "..."}\n'
            "Arg schemas:\n"
            "- GOTO: {\"url\": str}\n"
            "- CLICK: {\"element_id\": int}\n"
            "- TYPE: {\"element_id\": int, \"text\": str, \"submit\": bool}\n"
            "- PRESS: {\"key\": str}\n"
            "- SCROLL: {\"direction\": \"down\"|\"up\", \"amount\": int}\n"
            "- BACK: {}\n"
            "- NEW_TAB: {\"url\": str}\n"
            "- SWITCH_TAB: {\"index\": int}\n"
            "- EXTRACT: {\"answer\": str}\n"
            "- DONE: {\"summary\": str}\n"
            "Use element_id from dom.elements. When the goal is satisfied, return DONE or EXTRACT."
        )
        user_payload = json.dumps(
            {"goal": goal, "dom": dom_snapshot, "history": history[-8:]},
            ensure_ascii=False,
        )
        parsed = await self._call_llm_json(sys_prompt, user_payload)
        return WebStepPlan.model_validate(parsed)

    async def plan_desktop_step(
        self, goal: str, context: WindowContext, history: list[str]
    ) -> DesktopStepPlan:
        """Plan the next DesktopAgent step from Windows UIA context and history."""
        sys_prompt = (
            "You are Vibes DesktopAgent. Plan ONE next Windows OS action as strict JSON:\n"
            '{"action": "OPEN_APP|SWITCH_WINDOW|TYPE|CLICK|HOTKEY|SCROLL|WINDOW_OP|DONE", '
            '"args": {...}, "thought": "...", "done": bool, "summary": "..."}\n'
            "When the goal is complete, set action='DONE' and done=true with summary."
        )
        user_payload = json.dumps(
            {
                "goal": goal,
                "process_name": context.process_name,
                "window_title": context.window_title,
                "is_input_focused": context.is_input_focused,
                "uia_nodes": [n.model_dump() for n in context.nodes[:45]],
                "history": history[-8:],
            },
            ensure_ascii=False,
        )
        parsed = await self._call_llm_json(sys_prompt, user_payload)
        return DesktopStepPlan.model_validate(parsed)

    async def generate_shell_command(self, request: str, cwd: str = "") -> ShellCommandPlan:
        """Generate a PowerShell command with destructive flag from natural language."""
        sys_prompt = (
            "You are Vibes Shell Assistant for Windows PowerShell. Return ONLY JSON:\n"
            '{"command": "...", "explanation": "...", "destructive": bool}\n'
            "Set destructive=true if the command deletes, overwrites, stops processes, or modifies system state."
        )
        user_payload = json.dumps({"request": request, "cwd": cwd}, ensure_ascii=False)
        parsed = await self._call_llm_json(sys_prompt, user_payload)
        return ShellCommandPlan.model_validate(parsed)

    async def synthesize_skill(self, description: str) -> str:
        """Generate a clean Python skill plugin conforming to SKILL_META + run(query, context)."""
        from vibes.skills.synthesizer import load_developer_playbook_rules  # noqa: PLC0415

        rules = load_developer_playbook_rules()
        rules_block = ("\nPLAYBOOK RULES:\n" + "\n".join(f"- {r}" for r in rules)) if rules else ""
        sys_prompt = (
            "Generate a self-contained Python skill module for Vibes. Return ONLY JSON: {\"code\": \"...\"}.\n"
            "Contract:\n"
            "SKILL_META = {\"name\": \"...\", \"description\": \"...\", \"triggers\": [r\"...\"]}\n"
            "def run(query: str, context: dict) -> str:\n"
            "Keep it concise, safe, and return a short string result."
            f"{rules_block}"
        )
        parsed = await self._call_llm_json(sys_prompt, json.dumps({"description": description}))
        return str(parsed.get("code", "")).strip()

    async def repair_skill(
        self, skill_name: str, source_code: str, traceback_str: str, query: str
    ) -> str:
        """Repair a failing Python skill module and return patched code."""
        from vibes.skills.synthesizer import load_developer_playbook_rules  # noqa: PLC0415

        rules = load_developer_playbook_rules()
        rules_block = ("\nPLAYBOOK RULES:\n" + "\n".join(f"- {r}" for r in rules)) if rules else ""
        sys_prompt = (
            "You are repairing a failing Vibes Python skill. Return ONLY JSON: {\"code\": \"...\"}.\n"
            "Preserve SKILL_META and def run(query: str, context: dict) -> str. Fix the exception cleanly."
            f"{rules_block}"
        )
        payload = json.dumps(
            {
                "skill_name": skill_name,
                "query": query,
                "traceback": traceback_str[-1500:],
                "source_code": source_code[:4000],
            },
            ensure_ascii=False,
        )
        parsed = await self._call_llm_json(sys_prompt, payload)
        return str(parsed.get("code", "")).strip()

    async def analyze_dev_error(
        self,
        traceback_text: str = "",
        screenshot_b64: str | None = None,
        window_title: str = "",
    ) -> dict:
        """Analyze a terminal/IDE error or traceback and return root_cause, plain_english_fix, patch_snippet."""
        sys_prompt = (
            "You are Vibes Dev Co-Pilot. Inspect the traceback/screen and return ONLY JSON:\n"
            '{"root_cause": "1 concise sentence", "plain_english_fix": "1-2 sentences", "patch_snippet": "code or command fix"}'
        )
        user_text = json.dumps(
            {
                "window_title": window_title,
                "traceback": (traceback_text or "")[:3500],
            },
            ensure_ascii=False,
        )
        try:
            if screenshot_b64 and self.config.llm.backend == "gemini":
                api_key = self.config.llm.gemini_api_key or os.environ.get("GEMINI_API_KEY", "")
                if api_key:
                    model = self.config.llm.gemini_model or "gemini-4-hydrogen"
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                    body = {
                        "systemInstruction": {"parts": [{"text": sys_prompt}]},
                        "contents": [
                            {
                                "role": "user",
                                "parts": [
                                    {"text": user_text},
                                    {"inline_data": {"mime_type": "image/jpeg", "data": screenshot_b64}},
                                ],
                            }
                        ],
                        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
                    }
                    async with httpx.AsyncClient(timeout=self._build_timeout(is_heavy=True)) as client:
                        resp = await client.post(url, json=body)
                        resp.raise_for_status()
                        data = resp.json()
                    raw = "".join(
                        p.get("text", "")
                        for p in (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                    )
                    return extract_json_object(raw)
            return await self._call_llm_json(sys_prompt, user_text, timeout_override=self._build_timeout(is_heavy=True))
        except Exception as exc:
            return {
                "root_cause": f"Could not reach LLM ({exc})",
                "plain_english_fix": "Check the highlighted error line in your terminal or IDE.",
                "patch_snippet": "",
            }

    async def synthesize_research_brief(self, topic: str, sources_text: str) -> str:
        """Synthesize fetched web/Wikipedia snippets into a crisp 3-4 sentence executive brief."""
        sys_prompt = (
            "Synthesize the provided research snippets into a crisp 3-4 sentence executive brief. "
            "Return ONLY JSON: {\"brief\": \"...\"}."
        )
        payload = json.dumps({"topic": topic, "snippets": sources_text[:5000]}, ensure_ascii=False)
        parsed = await self._call_llm_json(sys_prompt, payload)
        return str(parsed.get("brief", "")).strip()

    async def summarize_text(self, instruction: str, context_text: str) -> str:
        """Summarize or answer a question from transcripts, RAG passages, or rewind context."""
        sys_prompt = (
            "Answer concisely in 2-4 clear sentences based on the provided context. "
            "Return ONLY JSON: {\"answer\": \"...\"}."
        )
        payload = json.dumps(
            {"instruction": instruction, "context": (context_text or "")[:6000]},
            ensure_ascii=False,
        )
        parsed = await self._call_llm_json(sys_prompt, payload)
        return str(parsed.get("answer", "")).strip()

    async def generate_council_debate(self, question: str) -> dict:
        """Generate a 3-way persona debate {jarvis_take, edith_take, karen_take, final_verdict}."""
        sys_prompt = (
            "Generate a concise 3-way debate between J.A.R.V.I.S. (refined, strategic), "
            "E.D.I.T.H. (tactical, risk-focused), and Karen (warm, practical). "
            "Max 2 sentences per take, 1 sentence verdict. Return ONLY JSON:\n"
            '{"jarvis_take": "...", "edith_take": "...", "karen_take": "...", "final_verdict": "..."}'
        )
        parsed = await self._call_llm_json(sys_prompt, json.dumps({"question": question}, ensure_ascii=False))
        return {
            "jarvis_take": str(parsed.get("jarvis_take", "")).strip(),
            "edith_take": str(parsed.get("edith_take", "")).strip(),
            "karen_take": str(parsed.get("karen_take", "")).strip(),
            "final_verdict": str(parsed.get("final_verdict", "")).strip(),
        }
