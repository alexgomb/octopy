"""Tests for volumetric & slice-range Custom ROIs, flagged-slice exclusion, CSV/Excel exports & TOTAL row."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
from openpyxl import load_workbook

from octopy.core.analysis import analyze_volume
from octopy.core.exporters import export_measurements_csv, export_measurements_xlsx
from octopy.core.models import (
    ContourSet,
    CustomROI,
    OCTSeriesData,
    PatientMetadata,
    QualityThresholds,
    SeriesSummary,
)


def _make_five_slice_series() -> OCTSeriesData:
    """Create a 5-slice synthetic volume with known per-slice thicknesses (100, 200, 300, 500[flagged], 200 um)."""
    w, h = 200, 160
    scaley_mm = 0.004  # 4 um/px
    # Thicknesses in px: 25, 50, 75, 125 (500 um -> OUT_OF_RANGE > 400 um), 50
    diffs_px = [25.0, 50.0, 75.0, 125.0, 50.0]
    slices = [np.full((h, w), 0.5, dtype=np.float32) for _ in range(5)]
    ilm = [np.full(w, 20.0, dtype=np.float32) for _ in range(5)]
    bm = [np.full(w, 20.0 + d, dtype=np.float32) for d in diffs_px]

    return OCTSeriesData(
        patient=PatientMetadata(
            patient_db_id=10,
            pat_folder="00000010.pat",
            surname="Demo_Mouse_01",
            source_type="heyex_nas",
            source_path="/nas/patients/00000010.pat",
        ),
        summary=SeriesSummary(
            volume_key="10_1_1",
            laterality="L",
            num_slices=5,
            width=w,
            height=h,
            scaley_mm=scaley_mm,
            has_oct=True,
            has_contours=True,
            source_label="00000001.sdb",
        ),
        slices=slices,
        pixel_spacing=[0.01, scaley_mm, 0.05],
        contours=ContourSet(ilm=ilm, bm=bm, source="heyex"),
    )


def test_volumetric_and_range_rois_respect_exclude_flagged() -> None:
    series = _make_five_slice_series()
    rois = [
        CustomROI(roi_id="r_vol", slice_idx=0, name="Full_Band", x_start_px=50, x_end_px=150, scope="volume"),
        CustomROI(
            roi_id="r_rng",
            slice_idx=1,
            name="Mid_Lesion",
            x_start_px=60,
            x_end_px=120,
            scope="range",
            slice_start=1,
            slice_end=2,
        ),
        CustomROI(roi_id="r_sl", slice_idx=0, name="Slice1_Only", x_start_px=40, x_end_px=80, scope="slice"),
    ]

    # Exclude flagged slice #3 (500 um): valid slices are [100, 200, 300, 200] -> mean = 200.0 um
    an_excl = analyze_volume(
        series,
        num_sectors=4,
        thresholds=QualityThresholds(exclude_flagged_from_summary=True),
        custom_rois=rois,
    )
    r_vol, r_rng, r_sl = an_excl.custom_rois
    assert r_vol.scope == "volume"
    assert r_vol.n_slices_total == 5
    assert r_vol.n_slices_flagged == 1
    assert r_vol.n_slices_included == 4
    assert abs(r_vol.stats.mean_um - 200.0) < 1e-4
    assert len(r_vol.slice_stats) == 5
    assert abs(r_vol.slice_stats[3].mean_um - 500.0) < 1e-4

    # Range [1, 2] covers slices with 200 and 300 um -> mean = 250.0 um
    assert r_rng.scope == "range"
    assert r_rng.n_slices_total == 2
    assert r_rng.n_slices_included == 2
    assert abs(r_rng.stats.mean_um - 250.0) < 1e-4

    # Single slice 0 -> 100.0 um
    assert r_sl.scope == "slice"
    assert abs(r_sl.stats.mean_um - 100.0) < 1e-4

    # When exclude_flagged_from_summary=False: [100, 200, 300, 500, 200] -> mean = 260.0 um
    an_incl = analyze_volume(
        series,
        num_sectors=4,
        thresholds=QualityThresholds(exclude_flagged_from_summary=False),
        custom_rois=rois,
    )
    assert an_incl.custom_rois[0].n_slices_included == 5
    assert abs(an_incl.custom_rois[0].stats.mean_um - 260.0) < 1e-4


def test_volumetric_roi_csv_and_excel_exports_with_total_row_and_by_slice(tmp_path: Path) -> None:
    series = _make_five_slice_series()
    rois = [
        CustomROI(roi_id="r1", slice_idx=0, name="Band_A", x_start_px=50, x_end_px=150, scope="volume"),
        CustomROI(
            roi_id="r2",
            slice_idx=1,
            name="Band_B",
            x_start_px=60,
            x_end_px=120,
            scope="range",
            slice_start=1,
            slice_end=2,
        ),
    ]
    analysis = analyze_volume(series, num_sectors=4, custom_rois=rois)

    csv_paths = export_measurements_csv(analysis, tmp_path, "vol_roi_test")
    names = [p.name for p in csv_paths]
    assert names == [
        "vol_roi_test_summary.csv",
        "vol_roi_test_slices_sectors.csv",
        "vol_roi_test_custom_rois.csv",
        "vol_roi_test_custom_rois_by_slice.csv",
    ]

    # Verify Custom_ROIs CSV contains 2 ROI rows + 1 TOTAL summary row
    with open(tmp_path / "vol_roi_test_custom_rois.csv", encoding="utf-8-sig", newline="") as f:
        roi_rows = list(csv.DictReader(f))
    assert len(roi_rows) == 3
    assert roi_rows[0]["row_type"] == "ROI"
    assert roi_rows[0]["roi_scope"] == "volume"
    assert roi_rows[0]["slice_range"] == "All (1–5)"
    assert float(roi_rows[0]["mean_um"]) == 200.0
    assert roi_rows[1]["row_type"] == "ROI"
    assert roi_rows[1]["roi_scope"] == "range"
    assert roi_rows[1]["slice_range"] == "Slices 2–3"
    assert float(roi_rows[1]["mean_um"]) == 250.0

    # TOTAL row aggregates both ROIs: mean([200, 250]) = 225.0, min=100, max=300
    tot = roi_rows[2]
    assert tot["row_type"] == "TOTAL"
    assert tot["roi_id"] == "TOTAL"
    assert float(tot["mean_um"]) == 225.0
    assert float(tot["min_um"]) == 100.0
    assert float(tot["max_um"]) == 300.0
    assert int(tot["valid_cols"]) == int(roi_rows[0]["valid_cols"]) + int(roi_rows[1]["valid_cols"])

    # Verify Custom_ROIs_By_Slice CSV has 5 rows (Band_A) + 2 rows (Band_B) = 7 rows
    with open(
        tmp_path / "vol_roi_test_custom_rois_by_slice.csv", encoding="utf-8-sig", newline=""
    ) as f:
        sl_rows = list(csv.DictReader(f))
    assert len(sl_rows) == 7
    assert sl_rows[3]["quality_flag"] == "OUT_OF_RANGE"
    assert sl_rows[3]["included_in_roi_summary"] == "No"

    # Verify formatted Excel workbook contains all 4 sheets and bold TOTAL row
    xlsx = export_measurements_xlsx(analysis, tmp_path / "vol_roi_report.xlsx")
    wb = load_workbook(xlsx)
    assert wb.sheetnames == [
        "Volume_Summary",
        "Slices_and_Sectors",
        "Custom_ROIs",
        "Custom_ROIs_By_Slice",
    ]
    ws_rois = wb["Custom_ROIs"]
    assert ws_rois.max_row == 4  # header + 2 ROIs + TOTAL
    assert ws_rois.cell(row=4, column=1).font.bold is True
    assert wb["Custom_ROIs_By_Slice"].max_row == 8  # header + 7 slice rows
