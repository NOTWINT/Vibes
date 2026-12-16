"""Token-authenticated FastAPI + uvicorn Local LAN Phone Companion ('Vibes Pocket Remote')."""

from __future__ import annotations

import logging
from pathlib import Path
import socket
import threading
from typing import Any, Callable

from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from vibes import APP_VERSION
from vibes.bridge.companion_sync import CompanionSyncManager
from vibes.bridge.file_drop import HolocronDropManager

logger = logging.getLogger("vibes.bridge.server")


class CommandPayload(BaseModel):
    command: str = ""
    text: str = ""
    speak_on_pc: bool = False


class ClipboardPayload(BaseModel):
    text: str
    open_url: bool = False


class NotesSyncPayload(BaseModel):
    notes: list[dict[str, Any]] = []


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.3)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


_POCKET_REMOTE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Vibes Pocket Remote</title>
<style>
  body{margin:0;background:#0a0e17;color:#e6f1ff;font-family:system-ui,-apple-system,sans-serif;padding:18px;}
  .card{background:#121927;border:1px solid #1e2d44;border-radius:14px;padding:16px;margin-bottom:14px;}
  h1{font-size:20px;margin:0 0 8px;color:#38bdf8;}
  .muted{color:#8aa0bd;font-size:13px;}
  input,textarea{width:100%;box-sizing:border-box;background:#0d1320;color:#e6f1ff;border:1px solid #263854;border-radius:10px;padding:10px;font-size:15px;margin-top:8px;}
  button{background:#0284c7;color:#fff;border:0;border-radius:10px;padding:10px 14px;font-weight:600;margin-top:8px;margin-right:6px;cursor:pointer;}
  button.danger{background:#dc2626;}
  button.sec{background:#1e293b;}
</style>
</head>
<body>
  <div class="card">
    <h1>Vibes Pocket Remote</h1>
    <div id="status" class="muted">Loading telemetry...</div>
  </div>
  <div class="card">
    <strong>Send Voice/Text Command</strong>
    <input id="cmd" placeholder="e.g. brief me, open youtube, split vscode left and edge right" />
    <button onclick="sendCmd()">Execute</button>
    <div style="margin-top:10px">
      <button class="sec" onclick="quick('workshop mode')">Workshop Mode</button>
      <button class="sec" onclick="quick('brief me')">Diagnostics</button>
      <button class="danger" onclick="quick('instant kill mode')">Instant Kill</button>
    </div>
  </div>
  <div class="card">
    <strong>Push Clipboard / URL to Laptop</strong>
    <textarea id="clip" rows="2" placeholder="Paste text or URL..."></textarea>
    <button onclick="pushClip(false)">Sync Clipboard</button>
    <button class="sec" onclick="pushClip(true)">Open URL in Edge</button>
  </div>
  <div class="card">
    <strong>Send File to Laptop (VibesDrop)</strong>
    <input id="upfile" type="file" />
    <button onclick="uploadFile()">Upload File</button>
    <div id="upstat" class="muted"></div>
  </div>
<script>
const token = new URLSearchParams(location.search).get('token') || '';
const hdr = {'Content-Type':'application/json','X-Vibes-Token':token};
async function refresh(){
  try{
    const r = await fetch('/api/status?token='+encodeURIComponent(token));
    if(!r.ok){document.getElementById('status').textContent='Unauthorized or offline';return;}
    const d = await r.json();
    document.getElementById('status').textContent =
      `Persona: ${d.persona} | CPU ${d.cpu_pct}% | RAM ${d.ram_pct}% | ${d.now_playing || 'Idle'}`;
  }catch(e){}
}
async function sendCmd(){
  const v = document.getElementById('cmd').value.trim();
  if(!v) return;
  await fetch('/api/command?token='+encodeURIComponent(token),{method:'POST',headers:hdr,body:JSON.stringify({command:v})});
  document.getElementById('cmd').value='';
}
async function quick(v){
  await fetch('/api/command?token='+encodeURIComponent(token),{method:'POST',headers:hdr,body:JSON.stringify({command:v})});
}
async function pushClip(openUrl){
  const t = document.getElementById('clip').value;
  await fetch('/api/clipboard?token='+encodeURIComponent(token),{method:'POST',headers:hdr,body:JSON.stringify({text:t,open_url:openUrl})});
  document.getElementById('clip').value='';
}
async function uploadFile(){
  const inp = document.getElementById('upfile');
  if(!inp.files.length) return;
  const fd = new FormData();
  fd.append('file', inp.files[0]);
  const r = await fetch('/api/upload?token='+encodeURIComponent(token),{method:'POST',headers:{'X-Vibes-Token':token},body:fd});
  document.getElementById('upstat').textContent = r.ok ? 'Uploaded to VibesDrop!' : 'Upload failed';
  inp.value='';
}
refresh(); setInterval(refresh, 4000);
</script>
</body>
</html>"""


def create_bridge_app(
    auth_token: str,
    on_command: Callable[[str], Any] | None = None,
    on_command_v2: Callable[[str, bool], dict[str, Any]] | None = None,
    on_clipboard: Callable[[str, bool], Any] | None = None,
    get_status: Callable[[], dict[str, Any]] | None = None,
    drop_manager: HolocronDropManager | None = None,
    on_file_uploaded: Callable[[Path], Any] | None = None,
    sync_manager: CompanionSyncManager | None = None,
) -> FastAPI:
    app = FastAPI(title="Vibes Pocket Remote", version=APP_VERSION)
    drops = drop_manager or HolocronDropManager()
    sync = sync_manager or CompanionSyncManager()

    def _verify(token_q: str | None, x_token: str | None, authorization: str | None) -> None:
        supplied = token_q or x_token or ""
        if not supplied and authorization and authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        if not auth_token or supplied != auth_token:
            raise HTTPException(status_code=401, detail="Invalid or missing Vibes bridge token")
        sync.record_heartbeat()

    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse(_POCKET_REMOTE_HTML)

    @app.get("/api/status")
    def status(
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        base = {
            "version": APP_VERSION,
            "persona": "karen",
            "cartridge": "default",
            "proactive_speech_mode": "visual_only",
            "active_window": "",
            "battery_pct": None,
            "c_drive_free_gb": 0.0,
            "island_state": "IDLE",
            "companion_connected": sync.is_connected(),
        }
        if get_status:
            base.update(get_status())
        base["version"] = APP_VERSION
        base["companion_connected"] = sync.is_connected()
        return base

    @app.post("/api/command")
    def command(
        payload: CommandPayload,
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        cmd_text = (payload.text or payload.command or "").strip()
        if on_command_v2:
            res = on_command_v2(cmd_text, payload.speak_on_pc)
            return {"ok": True, "command": cmd_text, "intent": res.get("intent", "ACTION"), "reply": res.get("reply", "")}
        if on_command:
            on_command(cmd_text)
        return {"ok": True, "command": cmd_text, "intent": "ACTION", "reply": ""}

    @app.get("/api/clipboard")
    def get_clipboard(
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        return {"ok": True, "text": sync.get_clipboard()}

    @app.post("/api/clipboard")
    def clipboard(
        payload: ClipboardPayload,
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        ok, msg = sync.set_clipboard(payload.text)
        if not ok:
            raise HTTPException(status_code=413, detail=msg)
        if on_clipboard:
            on_clipboard(payload.text, payload.open_url)
        return {"ok": True, "open_url": payload.open_url}

    @app.get("/api/notes/sync")
    def get_notes_sync(
        since: float = Query(default=0.0),
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        return {"ok": True, "notes": sync.get_notes(since_ts=since)}

    @app.post("/api/notes/sync")
    def post_notes_sync(
        payload: NotesSyncPayload,
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        res = sync.merge_notes(payload.notes)
        return {"ok": True, **res}

    @app.get("/api/drop/{drop_id}")
    def get_holocron_drop(drop_id: str):
        drop = drops.consume_drop(drop_id)
        if drop is None:
            raise HTTPException(status_code=404, detail="Holocron drop expired or already consumed")
        if drop.file_path is not None and drop.file_path.exists():
            return FileResponse(str(drop.file_path), filename=drop.filename)
        return PlainTextResponse(drop.text_content)

    @app.post("/api/upload")
    async def upload_file(
        file: UploadFile = File(...),
        token: str | None = Query(default=None),
        x_vibes_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        _verify(token, x_vibes_token, authorization)
        raw = await file.read()
        saved = drops.save_upload(file.filename or "upload.bin", raw)
        if on_file_uploaded:
            on_file_uploaded(saved)
        return {"ok": True, "filename": saved.name, "path": str(saved)}

    return app


class LanBridgeServer:
    """Runs FastAPI + uvicorn in a daemon thread when enabled."""

    def __init__(
        self,
        port: int = 8765,
        auth_token: str = "",
        on_command: Callable[[str], Any] | None = None,
        on_command_v2: Callable[[str, bool], dict[str, Any]] | None = None,
        on_clipboard: Callable[[str, bool], Any] | None = None,
        get_status: Callable[[], dict[str, Any]] | None = None,
        drop_manager: HolocronDropManager | None = None,
        on_file_uploaded: Callable[[Path], Any] | None = None,
        sync_manager: CompanionSyncManager | None = None,
    ) -> None:
        self.port = int(port)
        self.auth_token = auth_token
        self.on_command = on_command
        self.on_command_v2 = on_command_v2
        self.on_clipboard = on_clipboard
        self.get_status = get_status
        self.drop_manager = drop_manager or HolocronDropManager()
        self.on_file_uploaded = on_file_uploaded
        self.sync_manager = sync_manager or CompanionSyncManager()
        self._server = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def lan_url(self) -> str:
        return f"http://{get_lan_ip()}:{self.port}/?token={self.auth_token}"

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self.is_running:
                return
            import uvicorn

            app = create_bridge_app(
                auth_token=self.auth_token,
                on_command=self.on_command,
                on_command_v2=self.on_command_v2,
                on_clipboard=self.on_clipboard,
                get_status=self.get_status,
                drop_manager=self.drop_manager,
                on_file_uploaded=self.on_file_uploaded,
                sync_manager=self.sync_manager,
            )
            cfg = uvicorn.Config(app, host="0.0.0.0", port=self.port, log_level="warning")
            self._server = uvicorn.Server(cfg)

            def _run() -> None:
                try:
                    self._server.run()
                except Exception as exc:
                    logger.warning("LAN Bridge server stopped: %s", exc)

            self._thread = threading.Thread(target=_run, daemon=True, name="VibesLanBridge")
            self._thread.start()
            logger.info("LAN Bridge started at %s", self.lan_url())

    def stop(self) -> None:
        with self._lock:
            if self._server is not None:
                self._server.should_exit = True
                self._server = None
            self._thread = None

