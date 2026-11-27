"""Application bootstrap for OCToPy desktop workstation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from octopy import APP_NAME, __version__
from octopy.ui.branding import find_asset_path
from octopy.ui.main_window import MainWindow


def _run_smoke_test(window: MainWindow) -> int:
    """Verify bundled SVG assets and core scientific imports inside frozen or local builds."""
    required_svgs = (
        "octopy_logo_light.svg",
        "octopy_logo_dark.svg",
        "umh_nbio_light.svg",
        "umh_nbio_dark.svg",
    )
    for fname in required_svgs:
        asset = find_asset_path(fname)
        if asset is None or not QSvgRenderer(str(asset)).isValid():
            print(f"[SMOKE TEST FAILED] Missing or invalid SVG asset: {fname}", file=sys.stderr)
            return 2

    # Verify runtime imports required by readers, analysis, and exporters
    import cv2  # noqa: F401
    import openpyxl  # noqa: F401
    import pyqtgraph  # noqa: F401
    from oct_converter.readers import E2E  # noqa: F401

    window.show()
    QApplication.processEvents()
    window.close()
    print(f"OCToPy v{__version__} smoke test passed.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Launch the OCToPy PySide6 desktop application."""
    # Guard against opencv-python overriding Qt's plugin path on Linux desktops
    qpa_path = os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", "")
    if "cv2" in qpa_path:
        os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)

    args = list(sys.argv if argv is None else argv)
    smoke_mode = "--smoke-test" in args
    positional = [a for a in args[1:] if not a.startswith("-")]

    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(args)

    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("nBio-UMH")

    window = MainWindow()
    if smoke_mode:
        return _run_smoke_test(window)

    window.show()

    # Optional CLI argument: open an .e2e file or connect a HEYEX patients/ directory on startup
    if positional:
        initial = Path(positional[0])
        if initial.is_file() and initial.suffix.lower() == ".e2e":
            window.sidebar.load_e2e_paths([initial])
        elif initial.is_dir():
            window.sidebar.connect_nas_folder(initial)

    if owns_app:
        return app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
