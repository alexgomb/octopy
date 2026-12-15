"""Unit & headless Qt UI tests for Check for Updates and accent-insensitive NAS search."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings

from octopy.core.models import NASPatientRecord, PatientMetadata
from octopy.core.nas_index import NASIndexCache
from octopy.core.updater import (
    ReleaseAsset,
    UpdateCheckResult,
    build_linux_update_command,
    check_for_updates,
    is_newer_version,
    parse_version_tuple,
    pick_recommended_asset,
)
from octopy.ui.dialogs import AboutDialog, UpdateDialog
from octopy.ui.main_window import MainWindow
from octopy.ui.sidebar import SidebarWidget, _fold_search_text


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None


def test_parse_version_and_comparison() -> None:
    assert parse_version_tuple("v3.1.0") == parse_version_tuple("3.1")
    assert is_newer_version("v3.1.1", "3.1.0") is True
    assert is_newer_version("3.10.0", "3.2.0") is True
    assert is_newer_version("3.1.0", "3.1.0") is False
    assert is_newer_version("3.0.9", "3.1.0") is False
    assert is_newer_version("3.1.1", "3.1.1-rc1") is True
    assert is_newer_version("3.1.1-rc1", "3.1.1") is False


def test_pick_recommended_asset_by_platform() -> None:
    assets = [
        ReleaseAsset("OCToPy.exe", "https://example.test/OCToPy.exe", 112_000_000),
        ReleaseAsset(
            "OCToPy-Windows-portable.zip",
            "https://example.test/OCToPy-Windows-portable.zip",
            113_000_000,
        ),
        ReleaseAsset(
            "OCToPy-macOS-arm64.dmg",
            "https://example.test/OCToPy-macOS-arm64.dmg",
            96_000_000,
        ),
    ]
    win = pick_recommended_asset(assets, platform_name="win32")
    assert win is not None and win.name == "OCToPy-Windows-portable.zip"

    mac = pick_recommended_asset(assets, platform_name="darwin")
    assert mac is not None and mac.name == "OCToPy-macOS-arm64.dmg"

    linux = pick_recommended_asset(assets, platform_name="linux")
    assert linux is None


def test_check_for_updates_available_and_up_to_date() -> None:
    payload = {
        "tag_name": "v3.2.0",
        "name": "OCToPy v3.2.0",
        "html_url": "https://github.com/alexgomb/octopy/releases/tag/v3.2.0",
        "published_at": "2026-12-20T10:00:00Z",
        "body": "## What's Changed\n* Added new feature",
        "assets": [
            {
                "name": "OCToPy-Windows-portable.zip",
                "browser_download_url": "https://github.com/alexgomb/octopy/releases/download/v3.2.0/OCToPy-Windows-portable.zip",
                "size": 110_000_000,
            },
            {
                "name": "OCToPy-macOS-arm64.dmg",
                "browser_download_url": "https://github.com/alexgomb/octopy/releases/download/v3.2.0/OCToPy-macOS-arm64.dmg",
                "size": 95_000_000,
            },
        ],
    }

    with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(payload)):
        res = check_for_updates(current_version="3.1.1", platform_name="win32")
    assert res.ok is True
    assert res.update_available is True
    assert res.latest_version == "3.2.0"
    assert res.published_at == "2026-12-20"
    assert res.recommended_asset is not None
    assert res.recommended_asset.name == "OCToPy-Windows-portable.zip"

    with patch("urllib.request.urlopen", return_value=_FakeHTTPResponse(payload)):
        res_same = check_for_updates(current_version="3.2.0", platform_name="linux")
    assert res_same.ok is True
    assert res_same.update_available is False
    assert res_same.recommended_asset is None


def test_check_for_updates_handles_offline_and_rate_limit() -> None:
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
        res_offline = check_for_updates(current_version="3.1.1")
    assert res_offline.ok is False
    assert "offline" in res_offline.error.lower()

    http403 = urllib.error.HTTPError(
        url="https://api.github.com/repos/alexgomb/octopy/releases/latest",
        code=403,
        msg="Forbidden",
        hdrs=None,  # type: ignore[arg-type]
        fp=None,
    )
    with patch("urllib.request.urlopen", side_effect=http403):
        res_403 = check_for_updates(current_version="3.1.1")
    assert res_403.ok is False
    assert "rate limit" in res_403.error.lower()


def test_update_dialog_ui_linux_windows_and_offline(qtbot, tmp_path: Path) -> None:
    # 1. Update available on Linux -> shows copyable git pull commands
    res_linux = UpdateCheckResult(
        current_version="3.1.0",
        latest_version="3.1.1",
        update_available=True,
        release_name="v3.1.1",
        published_at="2026-12-15",
        release_notes="* Fixed Spanish accented names (Mónaco)",
    )
    dlg_linux = UpdateDialog(res_linux, theme="light", platform_name="linux", repo_dir=tmp_path)
    qtbot.addWidget(dlg_linux)
    assert "Update Available" in dlg_linux.lbl_status_pill.text()
    assert dlg_linux.linux_cmd_box is not None
    assert str(tmp_path) in dlg_linux.linux_cmd_box.toPlainText()
    assert dlg_linux.btn_copy_cmd is not None
    dlg_linux.btn_copy_cmd.click()
    assert "Copied" in dlg_linux.btn_copy_cmd.text()

    # 2. Update available on Windows -> shows primary Download button
    win_asset = ReleaseAsset(
        "OCToPy-Windows-portable.zip",
        "https://github.com/alexgomb/octopy/releases/download/v3.1.1/OCToPy-Windows-portable.zip",
        112_891_632,
    )
    res_win = UpdateCheckResult(
        current_version="3.1.0",
        latest_version="3.1.1",
        update_available=True,
        recommended_asset=win_asset,
    )
    dlg_win = UpdateDialog(res_win, theme="dark", platform_name="win32")
    qtbot.addWidget(dlg_win)
    assert dlg_win.btn_download is not None
    assert "OCToPy-Windows-portable.zip" in dlg_win.btn_download.text()

    # 3. Offline error state -> clean warning without crash
    res_err = UpdateCheckResult(current_version="3.1.1", error="Network unreachable")
    dlg_err = UpdateDialog(res_err, theme="light", platform_name="linux", repo_dir=tmp_path)
    qtbot.addWidget(dlg_err)
    assert dlg_err.lbl_error is not None
    assert "Network unreachable" in dlg_err.lbl_error.text()


def test_help_menu_and_about_dialog_expose_check_for_updates(qtbot, tmp_path: Path) -> None:
    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    win = MainWindow(cache=cache, settings=settings)
    qtbot.addWidget(win)
    assert hasattr(win, "act_check_updates")
    assert "Check for Updates" in win.act_check_updates.text()

    triggered = []
    about = AboutDialog(theme="light", on_check_updates=lambda: triggered.append(True))
    qtbot.addWidget(about)
    assert about.btn_check_updates.isVisibleTo(about)
    about.btn_check_updates.click()
    assert triggered == [True]


def test_sidebar_accent_insensitive_nas_search(qtbot, tmp_path: Path) -> None:
    assert _fold_search_text("Mouse 101 Cage Mónaco") == "mouse 101 cage monaco"
    assert _fold_search_text("España ü") == "espana u"

    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    sb = SidebarWidget(cache=cache)
    qtbot.addWidget(sb)

    recs = [
        NASPatientRecord(
            pat_dir=tmp_path / "00009101.pat",
            pat_folder="00009101.pat",
            pdb_filename="00009101.pdb",
            pdb_mtime_ns=1,
            pdb_size=100,
            patient=PatientMetadata(
                patient_db_id=9101,
                pat_folder="00009101.pat",
                first_name="Mouse 101 Cage Mónaco",
                surname="Mouse 101 Cage Mónaco",
            ),
        ),
        NASPatientRecord(
            pat_dir=tmp_path / "00009102.pat",
            pat_folder="00009102.pat",
            pdb_filename="00009102.pdb",
            pdb_mtime_ns=1,
            pdb_size=100,
            patient=PatientMetadata(
                patient_db_id=9102,
                pat_folder="00009102.pat",
                first_name="Mouse 102 Cage Berlin",
                surname="Mouse 102 Cage Berlin",
            ),
        ),
    ]
    sb.nas_model.append_batch(recs)
    assert sb.nas_proxy.rowCount() == 2

    # Unaccented query matches accented animal name
    sb.edit_nas_search.setText("monaco")
    assert sb.nas_proxy.rowCount() == 1
    assert sb.nas_proxy.index(0, 0).data() == "Mouse 101 Cage Mónaco"

    # Accented query also matches cleanly
    sb.edit_nas_search.setText("Mónaco")
    assert sb.nas_proxy.rowCount() == 1

    # Clearing restores both
    sb.edit_nas_search.setText("")
    assert sb.nas_proxy.rowCount() == 2


def test_build_linux_update_command_includes_repo_path(tmp_path: Path) -> None:
    cmd = build_linux_update_command(tmp_path)
    assert f"cd {tmp_path}" in cmd
    assert "git pull origin main" in cmd
    assert "pip install -e . --no-deps" in cmd
