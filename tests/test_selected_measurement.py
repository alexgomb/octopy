"""Tests for OCToPy v3.1 Selected Measurement provenance, verification, .octopy.json v3.1 & CSV/Excel exports."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from octopy.core.analysis import (
    analyze_volume,
    resolve_selected_measurement,
    verify_selected_measurement,
)
from octopy.core.e2e_reader import load_e2e_file
from octopy.core.exporters import export_measurements_csv, export_measurements_xlsx
from octopy.core.models import (
    ContourSet,
    CustomROI,
    OCTSeriesData,
    PatientMetadata,
    QualityThresholds,
    SelectedMeasurement,
    SeriesSummary,
)
from octopy.core.project_io import (
    apply_project_to_series,
    compute_file_sha256,
    load_project_json,
    reconstruct_and_verify_selected_measurement,
    save_project_json,
)
from octopy.core.safety import ReadOnlySafetyError

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_E2E_PATH = REPO_ROOT / "sample_data" / "C_T001.E2E"


def _synthetic_heterogeneous_series() -> OCTSeriesData:
    """5-slice series with distinct per-slice and per-sector thicknesses (scaley=4 um/px)."""
    w, h = 200, 180
    slices = [np.full((h, w), 0.5, dtype=np.float32) for _ in range(5)]
    ilm: list[np.ndarray | None] = []
    bm: list[np.ndarray | None] = []
    # Slice 0: 160 um, Slice 1: 180 um, Slice 2: 200 um (left 150 um, right 250 um), Slice 3: 220 um, Slice 4: 240 um
    for idx in range(5):
        c0 = np.full(w, 40.0, dtype=np.float32)
        if idx == 2:
            c1 = np.empty(w, dtype=np.float32)
            c1[:100] = 40.0 + 37.5  # 150 um
            c1[100:] = 40.0 + 62.5  # 250 um
        else:
            thick_px = 40.0 + idx * 5.0  # 160, 180, ..., 220, 240 um
            c1 = np.full(w, 40.0 + thick_px, dtype=np.float32)
        ilm.append(c0)
        bm.append(c1)

    return OCTSeriesData(
        patient=PatientMetadata(
            patient_db_id=42,
            pat_folder="00000042.pat",
            surname="Mouse_1",
            patient_id="M01",
            sex="F",
            source_type="e2e",
            source_path="/readonly/study/mouse1.e2e",
        ),
        summary=SeriesSummary(
            volume_key="42_1_1",
            laterality="R",
            num_slices=5,
            width=w,
            height=h,
            scaley_mm=0.004,
            has_oct=True,
            has_fundus=False,
            has_contours=True,
            source_label="mouse1.e2e",
        ),
        slices=slices,
        pixel_spacing=[0.01, 0.004, 0.05],
        contours=ContourSet(ilm=ilm, bm=bm, source="heyex"),
    )


def test_resolve_all_four_sources_and_mean_vs_median() -> None:
    series = _synthetic_heterogeneous_series()
    roi_slice = CustomROI(
        roi_id="roi_left",
        slice_idx=2,
        name="Nasal_No_ONH",
        x_start_px=10,
        x_end_px=90,
        scope="slice",
    )
    roi_range = CustomROI(
        roi_id="roi_rng",
        slice_idx=1,
        name="Band_2_4",
        x_start_px=0,
        x_end_px=100,
        scope="range",
        slice_start=1,
        slice_end=3,
    )
    analysis = analyze_volume(series, num_sectors=4, custom_rois=[roi_slice, roi_range])

    # 1. Volume Summary
    sel_vol = resolve_selected_measurement(
        analysis,
        SelectedMeasurement(source_type="volume_summary", primary_metric="mean", timepoint_label="D+6"),
    )
    assert sel_vol is not None
    assert sel_vol.primary_value_um == pytest.approx(200.0, abs=1e-3)
    assert sel_vol.n_slices_used == 5
    assert sel_vol.slice_indices == [0, 1, 2, 3, 4]
    assert sel_vol.slice_indices_1based_str == "1–5"
    assert sel_vol.segmentation_source == "heyex"
    assert sel_vol.timepoint_label == "D+6"

    # 2. Single B-Scan (slice 1 -> 180 um)
    sel_sl = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="single_slice", slice_idx=1, primary_metric="mean")
    )
    assert sel_sl is not None
    assert sel_sl.primary_value_um == pytest.approx(180.0, abs=1e-3)
    assert sel_sl.slice_indices == [1]
    assert sel_sl.source_label == "B-Scan #2"

    # 3. Sector (slice 2, sector 0 -> left half 150 um; sector 3 -> right half 250 um)
    sel_sec0 = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="sector", slice_idx=2, sector_idx=0)
    )
    sel_sec3 = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="sector", slice_idx=2, sector_idx=3)
    )
    assert sel_sec0 is not None and sel_sec0.primary_value_um == pytest.approx(150.0, abs=1e-3)
    assert sel_sec3 is not None and sel_sec3.primary_value_um == pytest.approx(250.0, abs=1e-3)

    # 4. Custom ROI (single slice -> 150 um) and Range ROI (slices 1,2,3 left half: 180, 150, 220 -> mean 183.33, median 180)
    sel_roi = resolve_selected_measurement(
        analysis,
        SelectedMeasurement(
            source_type="custom_roi",
            roi_id="roi_left",
            reason_tag="Excluded optic nerve head (ONH)",
            note="Left retina clean",
        ),
    )
    assert sel_roi is not None
    assert sel_roi.primary_value_um == pytest.approx(150.0, abs=1e-3)
    assert sel_roi.x_start_px == 10 and sel_roi.x_end_px == 90

    sel_rng_mean = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="custom_roi", roi_id="roi_rng", primary_metric="mean")
    )
    sel_rng_med = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="custom_roi", roi_id="roi_rng", primary_metric="median")
    )
    assert sel_rng_mean is not None and sel_rng_med is not None
    assert sel_rng_mean.primary_value_um == pytest.approx((180.0 + 150.0 + 220.0) / 3.0, abs=1e-2)
    assert sel_rng_med.primary_value_um == pytest.approx(180.0, abs=1e-2)
    assert sel_rng_med.slice_indices == [1, 2, 3]
    assert sel_rng_med.slice_indices_1based_str == "2–4"

    # Missing target returns None cleanly
    assert resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="custom_roi", roi_id="does_not_exist")
    ) is None
    assert resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="sector", slice_idx=2, sector_idx=99)
    ) is None


def test_subset_segmentation_provenance_distinguishes_edited_vs_untouched_slices() -> None:
    series = _synthetic_heterogeneous_series()
    # Edit ONLY slice 0 manually; leave slice 2 untouched (original HEYEX)
    series.contours.set_slice_contour(0, "bm", np.full(200, 90.0, dtype=np.float32), operator_id="AG")
    analysis = analyze_volume(series, num_sectors=4)
    assert analysis.modified_slices == [0]

    sel_untouched = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="single_slice", slice_idx=2)
    )
    sel_edited = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="single_slice", slice_idx=0)
    )
    sel_vol = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="volume_summary")
    )
    assert sel_untouched is not None
    assert sel_untouched.segmentation_source == "heyex"
    assert sel_untouched.modified_slices_used == []

    assert sel_edited is not None
    assert sel_edited.segmentation_source == "manual_corrected"
    assert sel_edited.modified_slices_used == [0]

    assert sel_vol is not None
    assert sel_vol.segmentation_source == "manual_corrected"
    assert sel_vol.modified_slices_used == [0]


def test_verification_verified_mismatch_and_missing_source() -> None:
    series = _synthetic_heterogeneous_series()
    analysis = analyze_volume(series, num_sectors=4)
    saved = resolve_selected_measurement(
        analysis, SelectedMeasurement(source_type="single_slice", slice_idx=1)
    )
    assert saved is not None

    # Exact match -> verified
    v_ok = verify_selected_measurement(saved, saved)
    assert v_ok.status == "verified"
    assert v_ok.delta_um == 0.0

    # Alter contour on slice 1 -> recomputed shifts -> mismatch
    series.contours.set_slice_contour(1, "bm", np.full(200, 100.0, dtype=np.float32))
    altered_analysis = analyze_volume(series, num_sectors=4)
    recomputed_altered = resolve_selected_measurement(altered_analysis, saved)
    v_bad = verify_selected_measurement(saved, recomputed_altered)
    assert v_bad.status == "mismatch"
    assert v_bad.delta_um > 10.0

    # Missing target -> missing_source
    v_miss = verify_selected_measurement(saved, None)
    assert v_miss.status == "missing_source"


def test_project_json_v31_selected_measurement_round_trip_and_readonly_invariance(tmp_path: Path) -> None:
    src_dir = tmp_path / "readonly_source"
    ext_dir = tmp_path / "external_projects"
    src_dir.mkdir()
    ext_dir.mkdir()

    e2e_copy = src_dir / "mouse1_d6.e2e"
    shutil.copy2(TEST_E2E_PATH, e2e_copy)
    orig_sha = compute_file_sha256(e2e_copy)

    series = load_e2e_file(e2e_copy)[0]
    w = series.slices[0].shape[1]

    # Edit slice 0 and pin a Custom ROI avoiding center
    series.contours.set_slice_contour(0, "ilm", np.full(w, 80.0, dtype=np.float32), operator_id="AG")
    series.contours.set_slice_contour(0, "bm", np.full(w, 120.0, dtype=np.float32), operator_id="AG")
    roi = CustomROI(
        roi_id="roi_no_onh",
        slice_idx=0,
        name="Temporal_No_ONH",
        x_start_px=20,
        x_end_px=120,
        scope="slice",
    )
    sel_req = SelectedMeasurement(
        source_type="custom_roi",
        roi_id="roi_no_onh",
        primary_metric="mean",
        timepoint_label="D+6",
        reason_tag="Excluded optic nerve head (ONH)",
        note="Manual ILM/BM fix on slice 1; excluded ONH",
        operator_id="AG",
    )
    analysis = analyze_volume(
        series,
        num_sectors=5,
        thresholds=QualityThresholds(),
        custom_rois=[roi],
        selected_measurement=sel_req,
    )
    assert analysis.selected_measurement is not None
    expected_val = analysis.selected_measurement.primary_value_um

    # Safety guard still blocks writing inside source folder
    with pytest.raises(ReadOnlySafetyError):
        save_project_json(src_dir / "blocked.octopy.json", series, analysis)

    saved_path = save_project_json(
        ext_dir / "Mouse1_D+6",
        series,
        analysis,
        window_width_pct=15,
        operator_id="AG",
    )
    assert saved_path.is_file()
    assert compute_file_sha256(e2e_copy) == orig_sha

    raw = json.loads(saved_path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "3.1"
    assert raw["subject_metadata"]["display_name"]
    assert raw["selected_measurement"]["timepoint_label"] == "D+6"
    assert raw["selected_measurement"]["roi_id"] == "roi_no_onh"
    assert raw["selected_measurement"]["snapshot"]["primary_value_um"] == pytest.approx(expected_val, abs=1e-2)

    # Colleague B reloads project onto a fresh read-only load of the .e2e
    proj = load_project_json(saved_path)
    fresh = load_e2e_file(e2e_copy)[0]
    restored_rois, warnings = apply_project_to_series(proj, fresh)
    assert warnings == []
    rebuilt_analysis = analyze_volume(
        fresh,
        num_sectors=proj.num_sectors,
        thresholds=proj.thresholds,
        custom_rois=restored_rois,
    )
    recomputed, verif = reconstruct_and_verify_selected_measurement(proj, rebuilt_analysis)
    assert recomputed is not None
    assert verif.status == "verified"
    assert verif.delta_um <= 0.01
    assert recomputed.timepoint_label == "D+6"
    assert recomputed.reason_tag == "Excluded optic nerve head (ONH)"
    assert recomputed.note == "Manual ILM/BM fix on slice 1; excluded ONH"
    assert recomputed.modified_slices_used == [0]


def test_backward_compatibility_with_v30_project_json(tmp_path: Path) -> None:
    """Loading a legacy v3.0 .octopy.json (no subject_metadata / no selected_measurement) works cleanly."""
    v30_payload = {
        "schema_version": "3.0",
        "octopy_version": "3.0.0",
        "saved_at_utc": "2026-12-02T10:00:00Z",
        "source_fingerprint": {
            "volume_key": "42_1_1",
            "source_type": "e2e",
            "source_filename": "legacy.e2e",
            "source_path_hint": "/nonexistent/legacy.e2e",
            "num_slices": 5,
            "width": 200,
            "height": 180,
            "scaley_mm": 0.004,
            "sha256": "",
        },
        "provenance": {
            "segmentation_source": "heyex",
            "original_source": "heyex",
            "is_modified": False,
            "modified_slices": [],
            "operator_id": "",
        },
        "analysis_config": {
            "num_sectors": 4,
            "window_width_pct": 15,
            "quality_thresholds": {
                "min_valid_pct": 50.0,
                "min_median_um": 30.0,
                "max_median_um": 400.0,
                "exclude_flagged_from_summary": True,
            },
        },
        "custom_rois": [],
        "edited_contours": {},
    }
    p = tmp_path / "legacy_v30.octopy.json"
    p.write_text(json.dumps(v30_payload), encoding="utf-8")

    proj = load_project_json(p)
    assert proj.schema_version == "3.0"
    assert proj.subject_metadata == {}
    assert proj.selected_measurement is None

    series = _synthetic_heterogeneous_series()
    rois, warnings = apply_project_to_series(proj, series)
    assert rois == []
    assert warnings == []
    analysis = analyze_volume(series, num_sectors=proj.num_sectors, thresholds=proj.thresholds)
    recomputed, verif = reconstruct_and_verify_selected_measurement(proj, analysis)
    assert recomputed is None
    assert verif.status == "none"


def test_csv_and_excel_include_selected_measurement_when_present(tmp_path: Path) -> None:
    series = _synthetic_heterogeneous_series()
    roi = CustomROI(
        roi_id="roi_1",
        slice_idx=2,
        name="Nasal_Safe",
        x_start_px=0,
        x_end_px=100,
        scope="slice",
    )
    sel = SelectedMeasurement(
        source_type="custom_roi",
        roi_id="roi_1",
        primary_metric="mean",
        timepoint_label="D+6",
        reason_tag="Excluded optic nerve head (ONH)",
        note="Clean nasal retina",
        operator_id="AG",
    )
    analysis = analyze_volume(series, num_sectors=4, custom_rois=[roi], selected_measurement=sel)

    csv_paths = export_measurements_csv(analysis, tmp_path, "mouse1_d6")
    names = [p.name for p in csv_paths]
    assert "mouse1_d6_selected_measurement.csv" in names
    assert len(csv_paths) == 5

    # Summary CSV contains selected_* columns
    summary_csv = tmp_path / "mouse1_d6_summary.csv"
    with open(summary_csv, encoding="utf-8-sig", newline="") as f:
        s_rows = list(csv.DictReader(f))
    assert s_rows[0]["selected_timepoint"] == "D+6"
    assert s_rows[0]["selected_source_type"] == "custom_roi"
    assert float(s_rows[0]["selected_value_um"]) == pytest.approx(150.0, abs=1e-2)
    assert s_rows[0]["selected_reason_tag"] == "Excluded optic nerve head (ONH)"

    # Dedicated selected_measurement CSV contains full audit row
    sel_csv = tmp_path / "mouse1_d6_selected_measurement.csv"
    with open(sel_csv, encoding="utf-8-sig", newline="") as f:
        sel_rows = list(csv.DictReader(f))
    assert len(sel_rows) == 1
    assert sel_rows[0]["timepoint_label"] == "D+6"
    assert float(sel_rows[0]["primary_value_um"]) == pytest.approx(150.0, abs=1e-2)
    assert sel_rows[0]["slice_indices_1based"] == "3"
    assert sel_rows[0]["note"] == "Clean nasal retina"

    # Excel workbook adds Selected_Measurement tab when selected_measurement is set
    xlsx_path = export_measurements_xlsx(analysis, tmp_path / "mouse1_d6.xlsx")
    wb = load_workbook(xlsx_path)
    assert "Selected_Measurement" in wb.sheetnames
    assert wb["Selected_Measurement"].max_row == 2
