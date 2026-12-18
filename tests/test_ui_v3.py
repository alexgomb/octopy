"""Headless Qt UI integration tests for OCToPy v3.0 features (volumetric ROIs, ILM/BM editing, interactive SLO & .octopy.json)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QSettings

from octopy.core.models import ContourSet, OCTSeriesData, PatientMetadata, SeriesSummary
from octopy.core.nas_index import NASIndexCache
from octopy.core.project_io import load_project_json, save_project_json
from octopy.ui.main_window import MainWindow


def _synthetic_v3_series() -> OCTSeriesData:
    w, h = 256, 200
    n_slices = 5
    slices = [np.full((h, w), 0.45, dtype=np.float32) for _ in range(n_slices)]
    ilm = [np.full(w, 60.0 + i * 2.0, dtype=np.float32) for i in range(n_slices)]
    bm = [np.full(w, 110.0 + i * 2.0, dtype=np.float32) for i in range(n_slices)]
    positions = [(-12.0, 10.0 - i * 5.0, 12.0, 10.0 - i * 5.0) for i in range(n_slices)]
    return OCTSeriesData(
        patient=PatientMetadata(
            patient_db_id=99,
            pat_folder="00000099.pat",
            surname="V3_Test_Mouse",
            source_type="e2e",
            source_path="/readonly/demo/v3_test.e2e",
        ),
        summary=SeriesSummary(
            volume_key="99_1_1",
            laterality="L",
            num_slices=n_slices,
            width=w,
            height=h,
            scaley_mm=0.004,
            has_oct=True,
            has_fundus=True,
            has_contours=True,
            source_label="v3_test.e2e [Vol 0]",
        ),
        slices=slices,
        pixel_spacing=[0.01, 0.004, 0.05],
        contours=ContourSet(ilm=ilm, bm=bm, source="heyex"),
        fundus_image=np.full((768, 768), 0.5, dtype=np.float32),
        fundus_spacing=[0.01, 0.01],
        bscan_positions=positions,
    )


def test_v3_volumetric_pin_roi_and_fundus_click_navigation(qtbot, tmp_path: Path) -> None:
    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    win = MainWindow(cache=cache, settings=settings)
    qtbot.addWidget(win)

    series = _synthetic_v3_series()
    win.load_series(series)
    assert win.viewer.current_slice_index == 2  # starts at center slice

    # Pin ROI across ALL slices (volume scope)
    vol_idx = win.viewer.combo_pin_scope.findData("volume")
    win.viewer.combo_pin_scope.setCurrentIndex(vol_idx)
    win.viewer.pin_current_window_as_roi()

    assert len(win._custom_rois) == 1
    roi = win._custom_rois[0]
    assert roi.scope == "volume"
    assert roi.n_slices_total == 5
    assert roi.n_slices_included == 5
    assert win.metrics_panel.tbl_rois.rowCount() == 1
    assert win.metrics_panel.tbl_rois.item(0, 0).text() == "All (1–5)"

    # Pin ROI across custom range [2..4] (1-based -> 0-based [1..3])
    rng_idx = win.viewer.combo_pin_scope.findData("range")
    win.viewer.combo_pin_scope.setCurrentIndex(rng_idx)
    win.viewer.spin_roi_start.setValue(2)
    win.viewer.spin_roi_end.setValue(4)
    win.viewer.pin_current_window_as_roi()
    assert len(win._custom_rois) == 2
    assert win._custom_rois[1].scope == "range"
    assert (win._custom_rois[1].slice_start, win._custom_rois[1].slice_end) == (1, 3)

    # Interactive Fundus (SLO) click-to-navigate: slice 0 is at y_deg = +10 -> y_px = (0.5 + 10/30)*768 = 640
    target_slice = win.viewer.click_fundus_at(384.0, 640.0)
    assert target_slice == 0
    assert win.viewer.current_slice_index == 0

    # Click slice 4 (y_deg = -10 -> y_px = (0.5 - 10/30)*768 = 128)
    target_slice_4 = win.viewer.click_fundus_at(384.0, 128.0)
    assert target_slice_4 == 4
    assert win.viewer.current_slice_index == 4

    win.close()


def test_v3_manual_contour_edit_undo_redo_restore_and_project_save(qtbot, tmp_path: Path) -> None:
    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    win = MainWindow(cache=cache, settings=settings)
    qtbot.addWidget(win)

    series = _synthetic_v3_series()
    win.load_series(series)
    assert not win.viewer.is_edit_mode  # OFF by default

    # Enable Edit Mode and paint a brush edit on ILM of active slice (slice 2: orig ILM=64, BM=114 -> 200 um)
    win.viewer.set_edit_mode(True)
    assert win.viewer.is_edit_mode
    win.viewer.set_edit_layer("ilm")
    win.viewer.set_edit_tool("brush")

    orig_mean = win._analysis.slices[2].global_stats.mean_um
    assert abs(orig_mean - 200.0) < 1e-3

    # Simulate dragging brush across columns [50..200] at y=44 (moving ILM up by 20 px -> thicker retina!)
    win.viewer._on_edit_mouse_pressed(50.0, 44.0, 1)
    win.viewer._on_edit_mouse_moved(125.0, 44.0)
    win.viewer._on_edit_mouse_released(200.0, 44.0)

    assert 2 in series.contours.modified_slices
    assert series.contours.source == "manual_corrected"
    edited_mean = win._analysis.slices[2].global_stats.mean_um
    assert edited_mean > orig_mean + 20.0

    # Save to external .octopy.json
    proj_path = save_project_json(
        tmp_path / "manual_edit.octopy.json",
        series,
        win._analysis,
        operator_id="TEST-OP",
    )
    loaded_proj = load_project_json(proj_path)
    assert loaded_proj.provenance["modified_slices"] == [2]
    assert loaded_proj.provenance["operator_id"] == "TEST-OP"

    # Undo restores thickness back to 200 um
    assert win.viewer.undo_contour_edit() is True
    assert abs(win._analysis.slices[2].global_stats.mean_um - 200.0) < 1e-3

    # Redo reapplies the manual edit
    assert win.viewer.redo_contour_edit() is True
    assert win._analysis.slices[2].global_stats.mean_um > orig_mean + 20.0

    # Restore HEYEX button resets slice 2 cleanly back to original baseline
    assert win.viewer.restore_current_slice_heyex() is True
    assert series.contours.modified_slices == set()
    assert series.contours.source == "heyex"
    assert abs(win._analysis.slices[2].global_stats.mean_um - 200.0) < 1e-3

    win._has_unsaved_edits = False
    win.close()


def test_v31_selected_measurement_ui_workflow_and_live_reconstruction(qtbot, tmp_path: Path) -> None:
    import shutil

    from octopy.core.e2e_reader import load_e2e_file
    from octopy.ui.dialogs import MeasurementAuditDialog

    repo_root = Path(__file__).resolve().parents[1]
    src_dir = tmp_path / "src_readonly"
    proj_dir = tmp_path / "projects"
    src_dir.mkdir()
    proj_dir.mkdir()
    e2e_path = src_dir / "sample_mouse.e2e"
    shutil.copy2(repo_root / "sample_data" / "C_T001.E2E", e2e_path)

    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    win = MainWindow(cache=cache, settings=settings)
    qtbot.addWidget(win)

    series = load_e2e_file(e2e_path)[0]
    win.load_series(series)
    assert win._selected_measurement is None
    assert not win.metrics_panel.sel_active_box.isVisible()

    # 1. Select Volume Summary via KPI card button
    win.metrics_panel.kpi_volume.btn_select.click()
    assert win._selected_measurement is not None
    assert win._selected_measurement.source_type == "volume_summary"
    assert win.metrics_panel.kpi_volume.property("selected") is True

    # 2. Select Active B-Scan via KPI card button
    win.metrics_panel.kpi_slice.btn_select.click()
    assert win._selected_measurement.source_type == "single_slice"
    assert win._selected_measurement.slice_idx == win.viewer.current_slice_index

    # 3. Select Sector 0 from Sectors table
    win.select_final_sector(0)
    assert win._selected_measurement.source_type == "sector"
    assert win._selected_measurement.sector_idx == 0

    # 4. Select Sliding Window via KPI card button -> auto-pins ROI with active scope & selects it!
    win.viewer.set_slice(0)
    slice_scope_idx = win.viewer.combo_pin_scope.findData("slice")
    win.viewer.combo_pin_scope.setCurrentIndex(slice_scope_idx)
    win.metrics_panel.kpi_window.btn_select.click()
    assert len(win._custom_rois) == 1
    assert win._selected_measurement.source_type == "custom_roi"
    assert win._selected_measurement.roi_id == win._custom_rois[0].roi_id

    # 5. Set experimental Timepoint, Reason, Note & switch primary metric to Median via UI controls
    win.metrics_panel.edit_sel_timepoint.setText("D+6")
    win.metrics_panel._on_selection_meta_edited()
    win.metrics_panel.combo_sel_reason.setCurrentText("Excluded optic nerve head (ONH)")
    win.metrics_panel.edit_sel_note.setText("Clean temporal span")
    win.metrics_panel._on_selection_meta_edited()
    med_idx = win.metrics_panel.combo_sel_metric.findData("median")
    win.metrics_panel.combo_sel_metric.setCurrentIndex(med_idx)

    assert win._selected_measurement.primary_metric == "median"
    assert win._selected_measurement.timepoint_label == "D+6"
    assert "D+6" in win._default_export_prefix()

    # Save v3.1 project strictly outside source folder
    saved_path = save_project_json(
        proj_dir / "Mouse1_D+6.octopy.json",
        win._series,
        win._analysis,
        custom_rois=win._custom_rois,
        thresholds=win._thresholds,
        num_sectors=win.sidebar.spin_sectors.value(),
        window_width_pct=win.sidebar.spin_window_pct.value(),
        operator_id="AG",
        selected_measurement=win._selected_measurement,
    )
    win._has_unsaved_edits = False
    win.close()

    # 6. Colleague B opens the .octopy.json in a fresh MainWindow -> auto-relinks, jumps, highlights & verifies!
    win2 = MainWindow(cache=cache, settings=settings)
    qtbot.addWidget(win2)
    assert win2.open_project_file(saved_path) is True
    assert win2._selected_measurement is not None
    assert win2._selected_measurement.source_type == "custom_roi"
    assert win2._selected_measurement.primary_metric == "median"
    assert win2._selected_measurement.timepoint_label == "D+6"
    assert win2._measurement_verification.status == "verified"
    assert "Verified" in win2.metrics_panel.lbl_sel_verif_pill.text()
    assert win2.viewer.current_slice_index == 0
    assert win2.viewer._selected_measurement is not None

    # 7. Offline Read-Only Audit Dialog renders cleanly without raw OCT linked
    loaded_proj = load_project_json(saved_path)
    audit_dlg = MeasurementAuditDialog(project=loaded_proj, offline_mode=True, theme="dark")
    qtbot.addWidget(audit_dlg)
    summary_txt = audit_dlg.build_audit_summary_text()
    assert "D+6" in summary_txt
    assert "Excluded optic nerve head (ONH)" in summary_txt
    assert "Offline Read-Only Audit" in summary_txt

    win2._has_unsaved_edits = False
    win2.close()

