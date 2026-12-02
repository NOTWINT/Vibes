"""Native OBS Studio WebSocket v5 Controller using websockets + SHA256 auth."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import uuid
from typing import Any

logger = logging.getLogger("vibes.actions.obs")


def compute_obs_v5_auth(password: str, salt: str, challenge: str) -> str:
    """Compute OBS WebSocket v5 SHA256 challenge-response authentication string."""
    secret_hash = hashlib.sha256((password + salt).encode("utf-8")).digest()
    secret_b64 = base64.b64encode(secret_hash).decode("ascii")
    auth_hash = hashlib.sha256((secret_b64 + challenge).encode("utf-8")).digest()
    return base64.b64encode(auth_hash).decode("ascii")


class ObsController:
    """Lightweight OBS WebSocket v5 client with strict 3s timeout."""

    def __init__(self, host: str = "127.0.0.1", port: int = 4455, password: str = "") -> None:
        self.host = host
        self.port = int(port)
        self.password = password

    def call_request(
        self,
        request_type: str,
        request_data: dict[str, Any] | None = None,
        timeout: float = 3.0,
    ) -> tuple[bool, dict[str, Any] | str]:
        try:
            from websockets.sync.client import connect
        except ImportError:
            return False, "websockets package not installed"

        url = f"ws://{self.host}:{self.port}"
        try:
            with connect(url, open_timeout=timeout, close_timeout=1.0) as ws:
                hello_raw = ws.recv(timeout=timeout)
                hello = json.loads(hello_raw)
                d = hello.get("d") or {}
                ident_d: dict[str, Any] = {"rpcVersion": 1}
                auth_info = d.get("authentication")
                if auth_info:
                    if not self.password:
                        return False, "OBS requires a WebSocket password"
                    ident_d["authentication"] = compute_obs_v5_auth(
                        self.password,
                        str(auth_info.get("salt", "")),
                        str(auth_info.get("challenge", "")),
                    )
                ws.send(json.dumps({"op": 1, "d": ident_d}))
                identified_raw = ws.recv(timeout=timeout)
                identified = json.loads(identified_raw)
                if identified.get("op") != 2:
                    return False, "OBS WebSocket authentication failed"

                req_id = uuid.uuid4().hex[:12]
                req_d: dict[str, Any] = {
                    "requestType": request_type,
                    "requestId": req_id,
                }
                if request_data:
                    req_d["requestData"] = request_data
                ws.send(json.dumps({"op": 6, "d": req_d}))

                while True:
                    msg = json.loads(ws.recv(timeout=timeout))
                    if msg.get("op") == 7 and (msg.get("d") or {}).get("requestId") == req_id:
                        resp_d = msg["d"]
                        status = resp_d.get("requestStatus") or {}
                        if status.get("result"):
                            return True, resp_d.get("responseData") or {}
                        return False, str(status.get("comment") or f"OBS error {status.get('code')}")
        except Exception as exc:
            logger.debug("OBS WebSocket call '%s' failed: %s", request_type, exc)
            return False, f"OBS unreachable ({exc})"

    def execute_action(self, action: str, scene_name: str = "") -> tuple[bool, str]:
        act = (action or "").strip().lower()
        if act == "start_record":
            ok, res = self.call_request("StartRecord")
            return ok, "OBS recording started" if ok else str(res)
        if act == "stop_record":
            ok, res = self.call_request("StopRecord")
            return ok, "OBS recording stopped" if ok else str(res)
        if act == "pause_record":
            ok, res = self.call_request("ToggleRecordPause")
            return ok, "Toggled OBS recording pause" if ok else str(res)
        if act == "save_replay":
            ok, res = self.call_request("SaveReplayBuffer")
            return ok, "Saved OBS replay clip" if ok else str(res)
        if act == "switch_scene":
            ok, res = self.call_request("SetCurrentProgramScene", {"sceneName": scene_name})
            return ok, f"Switched OBS scene to {scene_name}" if ok else str(res)
        if act == "status":
            ok_r, rec = self.call_request("GetRecordStatus")
            if not ok_r:
                return False, str(rec)
            ok_s, strm = self.call_request("GetStreamStatus")
            rec_on = isinstance(rec, dict) and rec.get("outputActive")
            strm_on = ok_s and isinstance(strm, dict) and strm.get("outputActive")
            return True, f"OBS: Recording {'ON' if rec_on else 'OFF'}, Streaming {'ON' if strm_on else 'OFF'}"
        return False, f"Unknown OBS action: {action}"

