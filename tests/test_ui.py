"""Headless PySide6 + PyQtGraph UI tests (assets, themes, sliders, sectors, ROIs, dialogs)."""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import numpy as np
from PySide6.QtCore import QSettings
from PySide6.QtSvg import QSvgRenderer

from octopy.core.models import (
    ContourSet,
    OCTSeriesData,
    PatientMetadata,
    SeriesSummary,
)
from octopy.core.nas_index import NASIndexCache
from octopy.ui.branding import find_asset_path
from octopy.ui.dialogs import AboutDialog, SettingsDialog
from octopy.ui.main_window import MainWindow


def _build_synthetic_series() -> OCTSeriesData:
    w, h, n = 400, 300, 5
    rng = np.random.default_rng(42)
    slices = [rng.uniform(0.0, 0.8, size=(h, w)).astype(np.float32) for _ in range(n)]
    ilm = [np.full(w, 80.0 + i * 2.0, dtype=np.float32) for i in range(n)]
    bm = [
        np.concatenate(
            [np.full(w // 2, 120.0 + i * 2.0), np.full(w - w // 2, 145.0 + i * 2.0)]
        ).astype(np.float32)
        for i in range(n)
    ]
    return OCTSeriesData(
        patient=PatientMetadata(
            first_name="Demo",
            surname="C57BL6_Control_01",
            pat_folder="00000001.pat",
            sex="F",
            source_type="heyex_nas",
            source_path="/demo/patients/00000001.pat",
        ),
        summary=SeriesSummary(
            volume_key="1_1_1",
            laterality="L",
            num_slices=n,
            width=w,
            height=h,
            scaley_mm=0.004,
            has_oct=True,
            has_fundus=True,
            has_contours=True,
            source_label="00000001.sdb",
        ),
        slices=slices,
        pixel_spacing=[0.01, 0.004, 0.05],
        contours=ContourSet(ilm=ilm, bm=bm, source="heyex"),
        fundus_image=rng.uniform(0.0, 1.0, size=(128, 128)).astype(np.float32),
    )


def test_bundled_svgs_are_pure_vector_and_valid(qtbot) -> None:
    for fname in (
        "octopy_logo_light.svg",
        "octopy_logo_dark.svg",
        "umh_nbio_light.svg",
        "umh_nbio_dark.svg",
    ):
        svg_path = find_asset_path(fname)
        assert svg_path is not None and svg_path.is_file(), f"Missing SVG asset: {fname}"
        content = svg_path.read_text(encoding="utf-8")
        # Must be valid XML and contain zero embedded raster <image> tags
        ElementTree.fromstring(content)
        assert "<image" not in content.lower()
        renderer = QSvgRenderer(str(svg_path))
        assert renderer.isValid(), f"QSvgRenderer rejected {fname}"


def test_main_window_workflow_sliders_sectors_rois_and_themes(qtbot, tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "octopy_test.ini"), QSettings.Format.IniFormat)
    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    win = MainWindow(cache=cache, settings=settings)
    qtbot.addWidget(win)
    win.show()

    # Load synthetic segmented series
    series = _build_synthetic_series()
    win.load_series(series)
    assert win.viewer.current_slice_index == 2  # Middle of 5 slices
    assert win.metrics_panel.tbl_sectors.rowCount() == 5

    # Step slices via both slider and step helper
    win.viewer.step_slice(1)
    assert win.viewer.current_slice_index == 3
    win.viewer.slider_slice.setValue(0)
    assert win.viewer.current_slice_index == 0

    # Move horizontal window slider & pin custom ROI
    win.viewer.slider_window.setValue(100)
    win.viewer.pin_current_window_as_roi()
    assert len(win._custom_rois) == 1
    assert win.metrics_panel.tbl_rois.rowCount() == 1

    # Rename ROI via table edit & delete
    roi_id = win._custom_rois[0].roi_id
    win._on_roi_renamed(roi_id, "Laser_Spot_A")
    assert win._custom_rois[0].name == "Laser_Spot_A"

    # Change sector count dynamically
    win.sidebar.spin_sectors.setValue(7)
    assert win.metrics_panel.tbl_sectors.rowCount() == 7

    # Toggle Light -> Dark -> Light theme & check QSettings persistence
    assert win.current_theme == "light"
    win.toggle_theme()
    assert win.current_theme == "dark"
    assert settings.value("ui/theme") == "dark"
    win.toggle_theme()
    assert win.current_theme == "light"

    # Export annotated PNG from viewer
    png_out = win.viewer.export_annotated_png(tmp_path / "annotated.png")
    assert png_out.is_file() and png_out.stat().st_size > 1000

    # Delete ROI
    win._on_roi_deleted(roi_id)
    assert len(win._custom_rois) == 0


def test_about_and_settings_dialogs(qtbot, tmp_path: Path) -> None:
    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    for theme in ("light", "dark"):
        about = AboutDialog(theme=theme)
        qtbot.addWidget(about)
        assert about.github_btn.text().strip().endswith("@alexgomb")
        assert about.linkedin_btn.text().strip().endswith("Alejandro Gombau")

    dlg = SettingsDialog(
        thresholds=MainWindow(cache=cache)._thresholds,
        default_sectors=5,
        default_window_pct=15,
        cache=cache,
    )
    qtbot.addWidget(dlg)
    dlg.spin_sectors.setValue(6)
    dlg.spin_window.setValue(20)
    cfg, sec, win_pct = dlg.get_values()
    assert sec == 6
    assert win_pct == 20
    assert cfg.min_median_um <= cfg.max_median_um
