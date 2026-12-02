# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for native macOS application bundle (OCToPy.app)."""

from pathlib import Path
import sys

ROOT = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from octopy import __version__  # noqa: E402

ICON_PATH = ROOT / "packaging" / "octopy.icns"

EXCLUDES = [
    "tkinter",
    "_tkinter",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "pytestqt",
    "ruff",
    # Unused heavy PySide6 modules (keeps OCToPy.app lean without affecting QtWidgets/QtSvg)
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

# Match both macOS Qt framework names (QtQuick.framework) and Qt6 shared-lib names
_DROP_BINARY_TOKENS = (
    "qtwebengine",
    "qt6webengine",
    "qtpdf",
    "qt6pdf",
    "qtquick",
    "qt6quick",
    "qtqml",
    "qt6qml",
    "qt3d",
    "qt63d",
    "qtmultimedia",
    "qt6multimedia",
    "qtcharts",
    "qt6charts",
    "qtgraphs",
    "qt6graphs",
    "qtdesigner",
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
    name="OCToPy",
)

app = BUNDLE(
    coll,
    name="OCToPy.app",
    icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
    bundle_identifier="es.umh.nbio.octopy",
    version=__version__,
    info_plist={
        "CFBundleName": "OCToPy",
        "CFBundleDisplayName": "OCToPy",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "LSMinimumSystemVersion": "12.0",
        "LSApplicationCategoryType": "public.app-category.medical",
    },
)
