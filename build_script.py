"""Local PyInstaller build helper for OCToPy (--onefile, --onedir ZIP, or both)."""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _run_pyinstaller(spec_path: Path) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", str(spec_path)]
    print(f"Running: {' '.join(cmd)}")
    subprocess.check_call(cmd, cwd=str(ROOT))


def build(mode: str = "both") -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is not installed. Run: pip install pyinstaller", file=sys.stderr)
        sys.exit(1)

    if mode in ("onefile", "both"):
        print("\n=== Building single-file executable (--onefile) ===")
        _run_pyinstaller(ROOT / "packaging" / "octopy_onefile.spec")

    if mode in ("onedir", "both"):
        print("\n=== Building portable directory bundle (--onedir) ===")
        _run_pyinstaller(ROOT / "packaging" / "octopy_onedir.spec")
        portable_dir = ROOT / "dist" / "OCToPy-portable"
        if portable_dir.is_dir():
            os_tag = {"Windows": "Windows", "Darwin": "macOS"}.get(platform.system(), "Linux")
            archive_base = ROOT / "dist" / f"OCToPy-{os_tag}-portable"
            zip_path = shutil.make_archive(str(archive_base), "zip", root_dir=portable_dir.parent, base_dir=portable_dir.name)
            print(f"Created portable archive: {zip_path}")

    print("\nBuild completed! Artifacts are located in dist/.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build OCToPy standalone executables with PyInstaller.")
    parser.add_argument(
        "--mode",
        choices=("onefile", "onedir", "both"),
        default="both",
        help="Build single-file executable, portable directory ZIP, or both (default: both).",
    )
    args = parser.parse_args()
    build(args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
