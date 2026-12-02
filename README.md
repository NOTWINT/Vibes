# Vibes — Windows 11 Desktop Voice Assistant

**Vibes** is an ultra-low-latency Windows 11 voice assistant combining Wispr Flow–style smart dictation (filler-free, self-correction-aware text injection into any focused window) with deterministic desktop navigation and live Windows UI Automation (UIA) control.

## Key Features

- **Non-Focus-Stealing Floating Pill (`vibes/overlay/`)**: Frameless, translucent obsidian capsule (`WS_EX_NOACTIVATE | WS_EX_TOPMOST`) with live RMS audio waveform bars, mode indicator (`AUTO` | `DICTATE` | `NAVIGATE`), and auto-fading latency toast chip.
- **Zero-Wake-Word Global Hotkeys (`vibes/hotkeys/`)**:
  - **Hold-to-Talk**: `Right Ctrl` (configurable)
  - **Hands-Free Lock**: Double-tap `Right Ctrl`
  - **Cycle Mode**: `Ctrl + Shift + V`
  - **Emergency Abort**: `Esc`
- **Pluggable Speech-to-Text (`vibes/voice/`)**:
  - **Local**: `faster-whisper` preloaded in the background with automatic CUDA `float16` / CPU `int8` detection.
  - **Cloud/API**: OpenAI & Groq Whisper-compatible HTTP client.
- **Hybrid Fast-Path + Smart LLM Router (`vibes/router/`)**:
  - **FastPathRouter (<30ms)**: 100% local deterministic commands (`open <app>`, `switch to <window>`, `new tab`, `scroll down`, `click <label>`, media/window controls).
  - **SmartRouter**: Async `httpx` client supporting **Gemini Flash** and any **OpenAI-compatible** endpoint (Ollama, LM Studio, llama.cpp, Groq, OpenRouter) with strict Pydantic JSON validation and deterministic offline fallback.
- **Windows UIA & Clipboard-Safe Injection (`vibes/windows_control/`)**:
  - Bounded `UiTreePruner` (max depth 8, max 60 nodes, 150ms budget).
  - Clipboard-preserving `Ctrl+V` `SendInput` injection + optional Unicode `SendInput` fallback.
- **Control Center Dashboard (`vibes/ui/`)**: 4-tab dark-mode PySide6 UI (Home, Live Inspector, Dictionary & Tone, Settings) persisted in `%APPDATA%\Vibes\config.json`.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

## Running Vibes

Double-click **`run_vibes.bat`** (uses `pythonw.exe` with no lingering console window), or run from PowerShell:

```powershell
.\.venv\Scripts\python.exe -m vibes.main
```

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m tests.smoke_test_windows
```

