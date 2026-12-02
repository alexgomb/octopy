"""Local PyInstaller build helper for OCToPy (Windows --onefile/--onedir and macOS .app/.dmg)."""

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


def _package_macos_dmg(app_bundle: Path) -> Path:
    """Ad-hoc sign OCToPy.app and wrap it in a drag-to-Applications compressed .dmg."""
    print("\n=== Ad-hoc signing OCToPy.app for Apple Silicon / macOS ===")
    subprocess.check_call(
        ["codesign", "--force", "--deep", "--sign", "-", str(app_bundle)],
        cwd=str(ROOT),
    )

    arch = platform.machine().lower()
    arch_tag = "arm64" if arch in ("arm64", "aarch64") else arch
    dmg_path = ROOT / "dist" / f"OCToPy-macOS-{arch_tag}.dmg"
    staging_dir = ROOT / "dist" / "dmg_staging"

    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    staged_app = staging_dir / app_bundle.name
    shutil.copytree(app_bundle, staged_app, symlinks=True)
    (staging_dir / "Applications").symlink_to("/Applications")

    if dmg_path.exists():
        dmg_path.unlink()

    print(f"\n=== Creating macOS disk image: {dmg_path.name} ===")
    subprocess.check_call(
        [
            "hdiutil",
            "create",
            "-volname",
            "OCToPy",
            "-srcfolder",
            str(staging_dir),
            "-ov",
            "-format",
            "UDZO",
            str(dmg_path),
        ],
        cwd=str(ROOT),
    )
    shutil.rmtree(staging_dir, ignore_errors=True)
    print(f"Created macOS DMG installer: {dmg_path}")
    return dmg_path


def build(mode: str = "both") -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is not installed. Run: pip install pyinstaller", file=sys.stderr)
        sys.exit(1)

    if mode == "macos":
        if platform.system() != "Darwin":
            print("Warning: --mode macos is intended to run on macOS (Darwin).", file=sys.stderr)
        print("\n=== Building macOS Application Bundle (OCToPy.app) ===")
        _run_pyinstaller(ROOT / "packaging" / "octopy_macos.spec")
        app_bundle = ROOT / "dist" / "OCToPy.app"
        if app_bundle.is_dir() and platform.system() == "Darwin":
            _package_macos_dmg(app_bundle)
        print("\nBuild completed! Artifacts are located in dist/.")
        return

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
            zip_path = shutil.make_archive(
                str(archive_base),
                "zip",
                root_dir=portable_dir.parent,
                base_dir=portable_dir.name,
            )
            print(f"Created portable archive: {zip_path}")

    print("\nBuild completed! Artifacts are located in dist/.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build OCToPy standalone executables and macOS .app/.dmg bundles with PyInstaller."
    )
    parser.add_argument(
        "--mode",
        choices=("onefile", "onedir", "both", "macos"),
        default="both",
        help="Build mode: onefile, onedir, both, or macos (.app + .dmg).",
    )
    args = parser.parse_args()
    build(args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
