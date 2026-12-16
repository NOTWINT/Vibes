# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir spec for Vibes v8.4.0 (Windows 11 standalone build)."""

import importlib.util
import os
from pathlib import Path
import site
import sys

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

block_cipher = None

BUNDLE_CUDA = os.environ.get("VIBES_BUNDLE_CUDA", "0") == "1"
BUNDLE_OPTIONAL_VISION = os.environ.get("VIBES_BUNDLE_OPTIONAL_VISION", "0") == "1"
WHISPER_DIR = os.environ.get("VIBES_BUNDLE_WHISPER_DIR", "").strip()

datas = []
binaries = []
hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "faster_whisper",
    "ctranslate2",
    "onnxruntime",
    "sounddevice",
    "_sounddevice_data",
    "pyaudiowpatch",
    "pycaw",
    "pycaw.pycaw",
    "comtypes",
    "comtypes.stream",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "win32api",
    "win32con",
    "win32gui",
    "win32com.client",
    "pythoncom",
    "pywintypes",
]

for pkg in ("winrt", "ctranslate2", "faster_whisper", "uvicorn", "pycaw", "comtypes", "pynput"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass

for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "sounddevice"):
    try:
        datas += collect_data_files(pkg)
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass

try:
    binaries += collect_dynamic_libs("pyaudiowpatch")
except Exception:
    pass

# Optional kokoro_onnx & espeakng_loader support
if importlib.util.find_spec("kokoro_onnx") is not None:
    hiddenimports.append("kokoro_onnx")
    try:
        datas += collect_data_files("kokoro_onnx")
        binaries += collect_dynamic_libs("kokoro_onnx")
    except Exception:
        pass
if importlib.util.find_spec("espeakng_loader") is not None:
    hiddenimports.append("espeakng_loader")
    try:
        datas += collect_data_files("espeakng_loader")
        binaries += collect_dynamic_libs("espeakng_loader")
    except Exception:
        pass

# Bundle openwakeword .onnx models into BOTH models/openwakeword and openwakeword/resources/models
try:
    oww_spec = importlib.util.find_spec("openwakeword")
    if oww_spec and oww_spec.origin:
        oww_models_dir = Path(oww_spec.origin).parent / "resources" / "models"
        if oww_models_dir.is_dir():
            for onnx_file in oww_models_dir.glob("*.onnx"):
                datas.append((str(onnx_file), "models/openwakeword"))
                datas.append((str(onnx_file), "openwakeword/resources/models"))
        datas += collect_data_files("openwakeword")
except Exception:
    pass

# Optional Whisper base.en snapshot -> _internal/models/base.en
if WHISPER_DIR:
    w_path = Path(WHISPER_DIR)
    if w_path.is_dir():
        for item in w_path.rglob("*"):
            if item.is_file():
                rel_parent = item.relative_to(w_path).parent
                dest = str(Path("models") / "base.en" / rel_parent)
                datas.append((str(item), dest))

# Optional CUDA DLLs (nvidia/cublas/bin, nvidia/cudnn/bin) -> _internal/nvidia/*/bin
if BUNDLE_CUDA:
    candidate_sp = [Path(p) for p in site.getsitepackages()]
    candidate_sp.append(Path(sys.executable).resolve().parent.parent / "Lib" / "site-packages")
    seen_dlls = set()
    for sp in candidate_sp:
        nvidia_root = sp / "nvidia"
        if not nvidia_root.is_dir():
            continue
        for pkg_name in ("cublas", "cudnn"):
            bin_dir = nvidia_root / pkg_name / "bin"
            if bin_dir.is_dir():
                for dll in bin_dir.glob("*.dll"):
                    res = str(dll.resolve())
                    if res not in seen_dlls:
                        seen_dlls.add(res)
                        binaries.append((res, f"nvidia/{pkg_name}/bin"))

excludes = [
    "pytest",
    "_pytest",
    "pip",
    "setuptools",
    "wheel",
    "tkinter",
]
if not BUNDLE_OPTIONAL_VISION:
    excludes += [
        "torch",
        "torchvision",
        "torchaudio",
        "ultralytics",
        "mediapipe",
        "playwright",
        "cv2",
    ]

a = Analysis(
    ["vibes/main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Vibes",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Vibes",
)

