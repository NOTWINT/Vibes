# Vibes v8.4.0 — Offline-First Windows Desktop Voice & Vision Operator

**Vibes** is an offline-first voice and vision AI desktop operator for Windows 11 — zero cloud screen streaming, zero monthly subscriptions or hourly caps, millisecond Win32 FastPath native execution + local AI, engineered to run on everyday Windows laptops (4 GB VRAM and CPU-only `int8` tested).

---

## Why Vibes?

| Capability | Cloud Screen-Streaming Agents | Vibes (v8.4.0) |
|---|---|---|
| **Windows Native Today** | Often Mac-first or browser-sandboxed | Built natively on Win32, `pycaw`, `WinRT`, and Windows UI Automation |
| **Offline Capability** | Requires constant internet & cloud API | **100% offline capable** (bundled `Faster-Whisper` + `OpenWakeWord` + WinRT OCR) |
| **Command Latency** | Round-trip LLM + screenshot per action | **<30ms Win32 FastPath** for OS, volume, window, and app controls |
| **Screen Privacy** | Streams screenshots to remote servers | Local-only by default; optional local VLM (`LM Studio` / `Ollama`) |
| **License & Cost** | Closed SaaS / hourly usage caps | **GNU GPLv3** open-source — free forever, no caps |

---

## Feature Split

### Included Out-of-the-Box (`Vibes-v8.4.0-Windows.zip` slim offline build)
- **Offline Speech-to-Text:** Bundled `Faster-Whisper` (`base.en` `int8`) with studio mic conditioning and automatic CPU fallback.
- **Offline Wake Word:** Bundled `OpenWakeWord` (`hey_jarvis`) + full-duplex **Workshop Mode**.
- **Win32 FastPath Control:** Instant OS/per-app volume (`pycaw`), window snap/pin/ghost-opacity, app launching, media controls, and smart clipboard pipelines.
- **0-VRAM WinRT OCR:** **Scouter Eyes** screen text extraction, **Snip-to-Solve** region capture, and floating **Sticky Pins**.
- **PySide6 HUD & Overlays:** Apple × Samsung **Liquid Now Island**, **Command Palette**, **Live Captions** (`Babel Fish`), **Focus Sprint**, and **Meeting Mode**.
- **Local Knowledge & Tools:** Incremental FTS5 + cosine **Local RAG**, **Notes Vault**, **MCP Client Hub**, and **Kokoro ONNX / Windows SAPI** offline TTS support.

### Optional Add-Ons (Run from source or build with `-IncludeOptionalVision` / `-IncludeCuda`)
- **YOLOv11 Suit Sentry:** Webcam presence / shoulder-surf guard (`ultralytics` + `opencv-python`).
- **MediaPipe Air-Gestures:** Webcam hand-tracking controls (`mediapipe` + `opencv-python`).
- **Playwright WebAgent:** DOM-level browser automation (`playwright`).
- **CUDA Whisper Acceleration:** Bundle `nvidia/cublas/bin` & `nvidia/cudnn/bin` via `-IncludeCuda`.
- **Local VLM Screen Reasoning:** Point `Screen Watch` at `LM Studio` or `Ollama` (`http://127.0.0.1:1234`) for private multimodal visual Q&A.

---

## Quick Start

### 1. Standalone Windows Release (No Python Required)
1. Download `Vibes-v8.4.0-Windows.zip` from **GitHub Releases**.
2. Extract the archive and run **`Vibes.exe`** (works completely offline with Wi-Fi turned off).

### 2. Run from Source & Reproduce the Standalone Build
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```
Double-click **`run_vibes.bat`** (or run `.\.venv\Scripts\python.exe -m vibes.main`).

To run tests or reproduce the standalone Windows `.zip` build:
```powershell
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\build_windows.ps1 -BundleBaseModel
```

---

## Default Controls
- **`~` (Tilde):** Hold-to-Talk push-to-talk (double-tap for hands-free lock)
- **`Ctrl + Shift + V`:** Cycle mode (`AUTO` | `DICTATE` | `NAVIGATE`)
- **`Ctrl + Space`:** Open Universal Command Palette
- **`Ctrl + Shift + S`:** Snip-to-Solve region capture
- **`Esc`:** Emergency abort / dismiss overlays

---

## License
**Vibes** is licensed under the **GNU General Public License v3.0 (GNU GPLv3)** — see [LICENSE](./LICENSE). Anyone distributing modified versions or binaries must keep the source code open under GPLv3.
