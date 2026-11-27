# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for fast-startup portable directory build (--onedir)."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
ICON_PATH = ROOT / "packaging" / "octopy.ico"

EXCLUDES = [
    "tkinter",
    "_tkinter",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "pytestqt",
    "ruff",
    # Unused heavy PySide6 modules
    "PySide6.QtWebEngine",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebChannel",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DExtras",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtLocation",
    "PySide6.QtPositioning",
    "PySide6.QtNetworkAuth",
    "PySide6.QtSql",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtTextToSpeech",
    "PySide6.QtSpatialAudio",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtTest",
    "imageio_ffmpeg",
]

_DROP_BINARY_TOKENS = (
    "qt6webengine",
    "qt6pdf",
    "qt6quick",
    "qt6qml",
    "qt63d",
    "qt6multimedia",
    "qt6charts",
    "qt6graphs",
    "qt6designer",
    "ffmpeg",
)

a = Analysis(
    [str(ROOT / "src" / "octopy" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(ROOT / "src" / "octopy" / "assets"), "octopy/assets"),
        (str(ROOT / "LICENSE"), "."),
    ],
    hiddenimports=[
        "PySide6.QtSvg",
        "pyqtgraph",
        "pyqtgraph.exporters",
        "oct_converter",
        "oct_converter.readers",
        "oct_converter.readers.e2e",
        "oct_converter.readers.binary_structs.e2e_binary",
        "construct",
        "openpyxl",
        "sqlite3",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

a.binaries = [
    b for b in a.binaries if not any(tok in b[0].lower() for tok in _DROP_BINARY_TOKENS)
]
a.datas = [
    d for d in a.datas if not any(tok in d[0].lower() for tok in _DROP_BINARY_TOKENS)
]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OCToPy",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="OCToPy-portable",
)
