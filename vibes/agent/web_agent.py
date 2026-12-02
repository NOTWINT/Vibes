"""Autonomous Playwright WebAgent with CDP attach, persistent profile, and destructive-action gate."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import Any, Awaitable, Callable

import httpx

from vibes.agent.dom_distiller import DISTILL_DOM_JS, is_destructive_element_text
from vibes.models import WebStepAction, WebStepPlan
from vibes.windows_control.browser_launcher import find_chrome_executable, find_edge_executable

logger = logging.getLogger("vibes.web_agent")


def launch_edge_with_cdp(port: int = 9222) -> tuple[bool, str]:
    """Launch Microsoft Edge (or Chrome fallback) with CDP port and dedicated user-data-dir."""
    exe = find_edge_executable() or find_chrome_executable()
    if not exe:
        return False, "Microsoft Edge or Chrome executable not found."
    profile_dir = Path(os.environ.get("APPDATA", Path.home())) / "Vibes" / "edge_agent_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.Popen(
            [
                exe,
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile_dir}",
            ],
            shell=False,
        )
        return True, f"Launched Edge on CDP port {port}"
    except Exception as exc:
        return False, f"Failed to launch Edge: {exc}"


launch_chrome_with_cdp = launch_edge_with_cdp


class WebAgent:
    """Runs multi-step Playwright browser missions on a dedicated background asyncio loop."""

    def __init__(
        self,
        cdp_url: str = "http://localhost:9222",
        max_steps: int = 12,
        preferred_channel: str = "msedge",
    ) -> None:
        self.cdp_url = cdp_url
        self.max_steps = max_steps
        self.preferred_channel = preferred_channel

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="WebAgentLoop")
        self._thread.start()

        self._playwright = None
        self._browser = None
        self._context = None
        self._owns_context = False

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def shutdown(self) -> None:
        if self._loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._close_async(), self._loop)
            try:
                fut.result(timeout=2.0)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)

    async def _close_async(self) -> None:
        try:
            if self._owns_context and self._context is not None:
                await self._context.close()
            elif self._browser is not None:
                await self._browser.close()
        except Exception:
            pass
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:
            pass
        self._context = None
        self._browser = None
        self._playwright = None

    async def _ensure_context(self):
        if self._context is not None:
            try:
                _ = self._context.pages
                return self._context
            except Exception:
                self._context = None

        from playwright.async_api import async_playwright

        if self._playwright is None:
            self._playwright = await async_playwright().start()

        # 1. Probe CDP endpoint with strict 1.5s timeout before connect_over_cdp
        cdp_ready = False
        try:
            probe_url = f"{self.cdp_url.rstrip('/')}/json/version"
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(probe_url)
                cdp_ready = resp.status_code == 200
        except Exception:
            cdp_ready = False

        if cdp_ready:
            try:
                browser = await self._playwright.chromium.connect_over_cdp(self.cdp_url, timeout=2000)
                self._browser = browser
                self._owns_context = False
                self._context = browser.contexts[0] if browser.contexts else await browser.new_context()
                logger.info("WebAgent attached via CDP (%s)", self.cdp_url)
                return self._context
            except Exception as cdp_exc:
                logger.debug("CDP attach failed (%s); falling back to persistent profile.", cdp_exc)

        # 2. Persistent Vibes Edge Profile Fallback
        profile_dir = Path(os.environ.get("APPDATA", Path.home())) / "Vibes" / "edge_agent_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        channels = [self.preferred_channel, "msedge", "chrome", None]
        seen_ch = []
        for ch in channels:
            if ch not in seen_ch:
                seen_ch.append(ch)
        last_err: Exception | None = None
        for ch in seen_ch:
            try:
                kwargs: dict[str, Any] = {"user_data_dir": str(profile_dir), "headless": False}
                if ch:
                    kwargs["channel"] = ch
                ctx = await self._playwright.chromium.launch_persistent_context(**kwargs)
                self._context = ctx
                self._owns_context = True
                logger.info("WebAgent launched persistent browser (channel=%s)", ch or "chromium")
                return ctx
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Could not launch browser: {last_err}")

    async def _get_active_page(self):
        ctx = await self._ensure_context()
        pages = ctx.pages
        if pages:
            return pages[-1]
        return await ctx.new_page()

    def run_mission_sync(
        self,
        goal: str,
        planner_fn: Callable[[str, dict, list[str]], Awaitable[WebStepPlan]],
        on_progress: Callable[[int, int, str], None] | None = None,
        on_extract: Callable[[str], None] | None = None,
        confirm_fn: Callable[[str, str], bool] | None = None,
        abort_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        fut = asyncio.run_coroutine_threadsafe(
            self.run_mission(
                goal=goal,
                planner_fn=planner_fn,
                on_progress=on_progress,
                on_extract=on_extract,
                confirm_fn=confirm_fn,
                abort_event=abort_event,
            ),
            self._loop,
        )
        return fut.result(timeout=180.0)

    async def run_mission(
        self,
        goal: str,
        planner_fn: Callable[[str, dict, list[str]], Awaitable[WebStepPlan]],
        on_progress: Callable[[int, int, str], None] | None = None,
        on_extract: Callable[[str], None] | None = None,
        confirm_fn: Callable[[str, str], bool] | None = None,
        abort_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        history: list[str] = []
        page = await self._get_active_page()

        for step_num in range(1, self.max_steps + 1):
            if abort_event is not None and abort_event.is_set():
                return False, "Mission aborted"

            if on_progress:
                on_progress(step_num, self.max_steps, "Observing page...")

            try:
                dom_snapshot = await page.evaluate(DISTILL_DOM_JS)
            except Exception:
                dom_snapshot = {"url": page.url, "title": "", "elements": [], "page_excerpt": ""}

            plan = await planner_fn(goal, dom_snapshot, history)
            if abort_event is not None and abort_event.is_set():
                return False, "Mission aborted"

            act = plan.action
            args = plan.args or {}
            desc = plan.thought or f"{act.value} {args}"
            if on_progress:
                on_progress(step_num, self.max_steps, desc)

            if act == WebStepAction.DONE:
                summary = str(args.get("summary") or plan.thought or "Done")
                return True, summary

            if act == WebStepAction.EXTRACT:
                answer = str(args.get("answer") or dom_snapshot.get("page_excerpt", ""))
                if on_extract and answer:
                    on_extract(answer)
                return True, "Extracted page summary"

            # Safety Gate for destructive CLICK / TYPE(submit=True)
            if act in (WebStepAction.CLICK, WebStepAction.TYPE):
                el_id = args.get("element_id")
                el_text = self._lookup_element_text(dom_snapshot, el_id)
                if is_destructive_element_text(el_text):
                    if confirm_fn is not None:
                        approved = await asyncio.to_thread(
                            confirm_fn,
                            "Confirm Web Action",
                            f"About to {act.value} on '{el_text}'. Proceed?",
                        )
                        if not approved:
                            return False, f"Cancelled destructive action: {el_text}"

            page = await self._execute_web_step(page, act, args)
            history.append(f"Step {step_num}: {act.value} {args}")
            await asyncio.sleep(0.35)

        return False, f"Reached max steps ({self.max_steps})"

    @staticmethod
    def _lookup_element_text(dom_snapshot: dict, element_id: Any) -> str:
        if element_id is None:
            return ""
        for el in dom_snapshot.get("elements", []):
            if str(el.get("id")) == str(element_id):
                return str(el.get("text", ""))
        return ""

    async def _execute_web_step(self, page, action: WebStepAction, args: dict[str, Any]):
        if action == WebStepAction.GOTO:
            url = str(args.get("url", "")).strip()
            if url and not url.startswith(("http://", "https://")):
                url = "https://" + url
            await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            return page

        if action == WebStepAction.CLICK:
            el_id = args.get("element_id")
            loc = page.locator(f'[data-vibes-id="{el_id}"]').first
            await loc.scroll_into_view_if_needed(timeout=8000)
            await loc.click(timeout=8000)
            return page

        if action == WebStepAction.TYPE:
            el_id = args.get("element_id")
            text = str(args.get("text", ""))
            submit = bool(args.get("submit", False))
            loc = page.locator(f'[data-vibes-id="{el_id}"]').first
            await loc.scroll_into_view_if_needed(timeout=8000)
            await loc.fill(text, timeout=8000)
            if submit:
                await loc.press("Enter")
            return page

        if action == WebStepAction.PRESS:
            key = str(args.get("key", "Enter"))
            await page.keyboard.press(key)
            return page

        if action == WebStepAction.SCROLL:
            direction = str(args.get("direction", "down")).lower()
            amount = int(args.get("amount", 500))
            dy = -amount if direction == "up" else amount
            await page.mouse.wheel(0, dy)
            return page

        if action == WebStepAction.BACK:
            await page.go_back(wait_until="domcontentloaded", timeout=10000)
            return page

        if action == WebStepAction.NEW_TAB:
            ctx = page.context
            new_p = await ctx.new_page()
            url = str(args.get("url", "")).strip()
            if url:
                await new_p.goto(url, wait_until="domcontentloaded", timeout=15000)
            return new_p

        if action == WebStepAction.SWITCH_TAB:
            idx = int(args.get("index", 0))
            pages = page.context.pages
            if 0 <= idx < len(pages):
                await pages[idx].bring_to_front()
                return pages[idx]
            return page

        return page

