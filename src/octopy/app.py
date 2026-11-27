"""Application bootstrap for OCToPy desktop workstation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from octopy import APP_NAME, __version__
from octopy.ui.main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    """Launch the OCToPy PySide6 desktop application."""
    # Guard against opencv-python overriding Qt's plugin path on Linux desktops
    qpa_path = os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", "")
    if "cv2" in qpa_path:
        os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)

    args = list(sys.argv if argv is None else argv)
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication(args)

    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("nBio-UMH")

    window = MainWindow()
    window.show()

    # Optional CLI argument: open an .e2e file or connect a HEYEX patients/ directory on startup
    if len(args) > 1:
        initial = Path(args[1])
        if initial.is_file() and initial.suffix.lower() == ".e2e":
            window.sidebar.load_e2e_paths([initial])
        elif initial.is_dir():
            window.sidebar.connect_nas_folder(initial)

    if owns_app:
        return app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
