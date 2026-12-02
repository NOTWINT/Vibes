"""Universal MCP Client Hub supporting stdio & streamable_http with strict safety gating."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import threading
from typing import Any, Callable

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.mcp.hub")

READ_ONLY_PREFIXES = ("get_", "list_", "read_", "search_", "query_", "fetch_", "find_")

_DEFAULT_TEMPLATE = {
    "_comment": "Add MCP servers under 'servers' using transport 'stdio' or 'http'.",
    "servers": {},
}


def get_mcp_config_path() -> Path:
    return get_app_data_dir() / "mcp_servers.json"


def classify_tool_safety(tool_name: str) -> str:
    """Return 'READ_ONLY' for safe query prefixes, else 'WRITE' (requires CommandConfirmCard)."""
    low = (tool_name or "").strip().lower()
    return "READ_ONLY" if low.startswith(READ_ONLY_PREFIXES) else "WRITE"


@dataclass
class McpToolInfo:
    server: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    safety: str = "WRITE"


@dataclass
class McpServerState:
    name: str
    transport: str
    enabled: bool = True
    status: str = "disconnected"
    error: str = ""
    tools: list[McpToolInfo] = field(default_factory=list)


class McpClientHub:
    """Manages MCP servers on a dedicated background asyncio event loop thread."""

    def __init__(
        self,
        config_path: Path | None = None,
        connect_timeout: float = 10.0,
        call_timeout: float = 20.0,
    ) -> None:
        self.config_path = config_path or get_mcp_config_path()
        self.connect_timeout = connect_timeout
        self.call_timeout = call_timeout

        self._lock = threading.Lock()
        self._servers: dict[str, McpServerState] = {}
        self._sessions: dict[str, Any] = {}
        self._server_configs: dict[str, dict[str, Any]] = {}
        self._stacks: list[AsyncExitStack] = []

        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None

    def ensure_config_template(self) -> Path:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.config_path.exists():
            self.config_path.write_text(json.dumps(_DEFAULT_TEMPLATE, indent=2), encoding="utf-8")
        return self.config_path

    def load_server_configs(self) -> dict[str, dict[str, Any]]:
        self.ensure_config_template()
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            servers = raw.get("servers") if isinstance(raw, dict) else {}
            if not isinstance(servers, dict):
                return {}
            out: dict[str, dict[str, Any]] = {}
            for name, cfg in servers.items():
                if isinstance(cfg, dict):
                    out[str(name)] = cfg
            self._server_configs = out
            return out
        except Exception as exc:
            logger.warning("Failed to parse %s: %s", self.config_path, exc)
            return {}

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is not None and self._loop.is_running():
                return self._loop
            ready = threading.Event()

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                ready.set()
                loop.run_forever()

            self._loop_thread = threading.Thread(target=_runner, daemon=True, name="VibesMcpLoop")
            self._loop_thread.start()
            ready.wait(timeout=2.0)
            assert self._loop is not None
            return self._loop

    def start(self) -> None:
        self.reload_servers()

    def reload_servers(self) -> dict[str, McpServerState]:
        configs = self.load_server_configs()
        if not configs:
            with self._lock:
                self._servers.clear()
            return {}
        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(self._connect_all(configs), loop)
        try:
            fut.result(timeout=self.connect_timeout + 6.0)
        except Exception as exc:
            logger.warning("MCP reload wait failed: %s", exc)
            with self._lock:
                for name, cfg in configs.items():
                    if name not in self._servers:
                        self._servers[name] = McpServerState(
                            name=name,
                            transport=str(cfg.get("transport", "stdio")).lower(),
                            enabled=bool(cfg.get("enabled", True)),
                            status="error",
                            error=str(exc)[:140] or "connect timeout",
                        )
        return self.list_servers()

    async def _close_sessions(self) -> None:
        self._sessions.clear()
        for stack in self._stacks:
            try:
                await stack.aclose()
            except Exception:
                pass
        self._stacks.clear()

    async def _connect_all(self, configs: dict[str, dict[str, Any]]) -> None:
        await self._close_sessions()
        new_states: dict[str, McpServerState] = {}

        async def _connect_one(name: str, cfg: dict[str, Any]) -> None:
            transport = str(cfg.get("transport", "stdio")).lower()
            enabled = bool(cfg.get("enabled", True))
            state = McpServerState(name=name, transport=transport, enabled=enabled)
            if not enabled:
                state.status = "disabled"
                new_states[name] = state
                return

            stack = AsyncExitStack()
            try:
                async def _do_connect() -> Any:
                    from mcp import ClientSession, StdioServerParameters, stdio_client

                    if transport in ("http", "streamable_http"):
                        url = str(cfg.get("url", "")).strip()
                        if not url:
                            raise ValueError("Missing 'url' for HTTP MCP server")
                        from mcp.client.streamable_http import streamable_http_client

                        try:
                            read_s, write_s, _ = await stack.enter_async_context(
                                streamable_http_client(url)
                            )
                        except TypeError:
                            read_s, write_s = await stack.enter_async_context(
                                streamable_http_client(url)
                            )
                    else:
                        cmd = str(cfg.get("command", "")).strip()
                        if not cmd:
                            raise ValueError("Missing 'command' for stdio MCP server")
                        params = StdioServerParameters(
                            command=cmd,
                            args=list(cfg.get("args") or []),
                            env=cfg.get("env"),
                        )
                        read_s, write_s = await stack.enter_async_context(stdio_client(params))

                    session = await stack.enter_async_context(ClientSession(read_s, write_s))
                    await session.initialize()
                    return session

                session = await asyncio.wait_for(_do_connect(), timeout=self.connect_timeout)
                tools_resp = await asyncio.wait_for(session.list_tools(), timeout=self.connect_timeout)
                tool_objs = getattr(tools_resp, "tools", tools_resp) or []
                for t in tool_objs:
                    tname = str(getattr(t, "name", ""))
                    if not tname:
                        continue
                    state.tools.append(
                        McpToolInfo(
                            server=name,
                            name=tname,
                            description=str(getattr(t, "description", "") or ""),
                            input_schema=dict(getattr(t, "inputSchema", {}) or {}),
                            safety=classify_tool_safety(tname),
                        )
                    )
                state.status = "connected"
                self._sessions[name] = session
                self._stacks.append(stack)
            except Exception as exc:
                await stack.aclose()
                state.status = "error"
                state.error = str(exc)[:140]
                logger.warning("MCP server '%s' connection failed (isolated): %s", name, exc)
            new_states[name] = state

        await asyncio.gather(*[_connect_one(n, c) for n, c in configs.items()], return_exceptions=True)
        with self._lock:
            self._servers = new_states

    def list_servers(self) -> dict[str, McpServerState]:
        with self._lock:
            return dict(self._servers)

    def list_tools(self) -> list[McpToolInfo]:
        with self._lock:
            out: list[McpToolInfo] = []
            for st in self._servers.values():
                out.extend(st.tools)
            return out

    def get_compact_tool_catalog(self, max_tools: int = 25) -> list[dict[str, str]]:
        tools = self.list_tools()[:max_tools]
        return [
            {
                "server": t.server,
                "tool": t.name,
                "safety": t.safety,
                "description": t.description[:120],
            }
            for t in tools
        ]

    def call_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        confirm_fn: Callable[[str, str], bool] | None = None,
    ) -> tuple[bool, str]:
        """Invoke an MCP tool with strict confirmation gating for WRITE/unknown tools."""
        args = dict(arguments or {})
        safety = classify_tool_safety(tool_name)
        if safety != "READ_ONLY":
            if confirm_fn is None:
                return False, f"Blocked write MCP tool '{tool_name}' without confirmation gate."
            preview = f"Server: {server_name}\nTool: {tool_name} [WRITE]\nArguments:\n{json.dumps(args, indent=2)[:400]}"
            if not confirm_fn(f"Run MCP Tool: {tool_name}", preview):
                return False, f"Cancelled MCP tool '{tool_name}'."

        session = self._sessions.get(server_name)
        if session is None:
            return False, f"MCP server '{server_name}' is not connected."

        loop = self._ensure_loop()

        async def _invoke() -> str:
            res = await asyncio.wait_for(
                session.call_tool(tool_name, args),
                timeout=self.call_timeout,
            )
            blocks = getattr(res, "content", None) or []
            texts = [str(getattr(b, "text", b)) for b in blocks]
            return "\n".join(texts).strip() or str(res)

        try:
            out = asyncio.run_coroutine_threadsafe(_invoke(), loop).result(timeout=self.call_timeout + 2.0)
            return True, out
        except Exception as exc:
            logger.warning("MCP tool '%s.%s' failed: %s", server_name, tool_name, exc)
            return False, f"MCP tool error: {exc}"

    def shutdown(self) -> None:
        if self._loop is not None and self._loop.is_running():
            try:
                fut = asyncio.run_coroutine_threadsafe(self._close_sessions(), self._loop)
                fut.result(timeout=2.5)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop = None

