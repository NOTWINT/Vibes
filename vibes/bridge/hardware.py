"""Physical Hardware Hooks for Wi-Fi ESP32 (HTTP) and USB Arduino/ESP32 (lazy pyserial)."""

from __future__ import annotations

import logging
from typing import Iterable

import httpx

from vibes.config import HardwareDeviceConfig

logger = logging.getLogger("vibes.bridge.hardware")


class HardwareBridge:
    """Dispatches voice commands to configured HTTP or Serial microcontrollers."""

    def dispatch(
        self,
        devices: Iterable[HardwareDeviceConfig],
        device_name: str,
        action: str,
    ) -> tuple[bool, str]:
        dev_list = list(devices)
        if not dev_list:
            return False, "No hardware devices configured in Evolution & Bridge."

        q_dev = (device_name or "").strip().lower()
        q_act = (action or "").strip().lower()
        target: HardwareDeviceConfig | None = None

        if q_dev in {"", "esp", "esp32", "arduino"} and len(dev_list) == 1:
            target = dev_list[0]
        else:
            for d in dev_list:
                if d.name.strip().lower() == q_dev or q_dev in d.name.strip().lower():
                    target = d
                    break

        if target is None:
            return False, f"Hardware device '{device_name}' not found."

        payload = target.commands.get(q_act, q_act)
        if target.kind == "http":
            return self._send_http(target, payload, q_act)
        return self._send_serial(target, payload, q_act)

    def _send_http(self, device: HardwareDeviceConfig, payload: str, action: str) -> tuple[bool, str]:
        base = device.endpoint.strip().rstrip("/")
        if not base:
            return False, f"Device '{device.name}' has no HTTP endpoint configured."
        try:
            with httpx.Client(timeout=2.5) as client:
                if payload.startswith(("http://", "https://")):
                    resp = client.get(payload)
                elif payload.startswith("/"):
                    resp = client.get(f"{base}{payload}")
                else:
                    resp = client.post(base, json={"action": payload})
                resp.raise_for_status()
            return True, f"Sent '{action}' to {device.name}."
        except Exception as exc:
            logger.warning("Hardware HTTP error for %s: %s", device.name, exc)
            return False, f"Hardware HTTP error: {exc}"

    def _send_serial(self, device: HardwareDeviceConfig, payload: str, action: str) -> tuple[bool, str]:
        port = device.endpoint.strip()
        if not port:
            return False, f"Device '{device.name}' has no serial COM port configured."
        try:
            import serial  # type: ignore
        except ImportError:
            return False, "Install pyserial (`pip install pyserial`) to control USB serial boards."

        try:
            with serial.Serial(port, 115200, timeout=1.5) as ser:
                ser.write((payload.strip() + "\n").encode("utf-8"))
            return True, f"Sent '{action}' to {device.name} on {port}."
        except Exception as exc:
            logger.warning("Hardware serial error for %s: %s", device.name, exc)
            return False, f"Serial error on {port}: {exc}"

