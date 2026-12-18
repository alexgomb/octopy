"""Tests for CSV, multi-sheet Excel (.xlsx), PNG/TIFF/Fundus, and Batch exporters."""

from __future__ import annotations

import csv
import shutil
from pathlib import Path

import numpy as np
from openpyxl import load_workbook

from octopy.core.analysis import analyze_volume
from octopy.core.exporters import (
    export_measurements_csv,
    export_measurements_xlsx,
    export_volume_images,
    process_batch,
    sanitize_filename,
)
from octopy.core.models import (
    ContourSet,
    CustomROI,
    OCTSeriesData,
    PatientMetadata,
    SeriesSummary,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_E2E_PATH = REPO_ROOT / "sample_data" / "C_T001.E2E"


def _sample_series_and_analysis():
    w, h = 256, 200
    slices = [np.full((h, w), 0.5, dtype=np.float32) for _ in range(3)]
    ilm = [np.full(w, 60.0, dtype=np.float32) for _ in range(3)]
    bm = [np.full(w, 110.0, dtype=np.float32) for _ in range(3)]
    series = OCTSeriesData(
        patient=PatientMetadata(
            patient_db_id=7,
            pat_folder="00000007.pat",
            first_name="P45",
            surname="rd10_Mouse_02",
            patient_id="M02",
            sex="F",
            source_type="heyex_nas",
            source_path="/nas/patients/00000007.pat",
        ),
        summary=SeriesSummary(
            volume_key="7_11_28",
            laterality="R",
            num_slices=3,
            width=w,
            height=h,
            scaley_mm=0.004,
            has_oct=True,
            has_fundus=True,
            has_contours=True,
            source_label="00000028.sdb",
        ),
        slices=slices,
        pixel_spacing=[0.01, 0.004, 0.05],
        contours=ContourSet(ilm=ilm, bm=bm, source="heyex"),
        fundus_image=np.full((128, 128), 0.4, dtype=np.float32),
        fundus_spacing=[0.01, 0.01],
    )
    rois = [CustomROI(roi_id="roi1", slice_idx=1, name="Lesion_Center", x_start_px=80, x_end_px=140)]
    analysis = analyze_volume(series, num_sectors=4, custom_rois=rois)
    return series, analysis


def test_sanitize_filename_cross_platform() -> None:
    assert sanitize_filename('Mouse:01 / "OD" <test>*?.csv') == "Mouse_01_OD_test_.csv"
    assert sanitize_filename("   ") == "oct_export"


def test_csv_and_excel_round_trip(tmp_path: Path) -> None:
    _series, analysis = _sample_series_and_analysis()
    csv_paths = export_measurements_csv(analysis, tmp_path, "rd10_test")
    assert len(csv_paths) == 4  # summary + slices_sectors + custom_rois + custom_rois_by_slice

    summary_csv, slices_csv, rois_csv, rois_by_slice_csv = csv_paths
    with open(summary_csv, encoding="utf-8-sig", newline="") as f:
        s_rows = list(csv.DictReader(f))
    assert len(s_rows) == 1
    assert s_rows[0]["patient_name"] == "rd10_Mouse_02, P45"
    assert s_rows[0]["pat_folder"] == "00000007.pat"
    assert s_rows[0]["laterality"] == "R"
    assert s_rows[0]["segmentation_source"] == "heyex"
    assert float(s_rows[0]["volume_mean_um"]) == 200.0
    assert "sector_4_mean_um" in s_rows[0]

    with open(slices_csv, encoding="utf-8-sig", newline="") as f:
        sl_rows = list(csv.DictReader(f))
    assert len(sl_rows) == 3
    assert sl_rows[0]["quality_flag"] == "OK"
    assert sl_rows[0]["slice_segmentation_source"] == "heyex"
    assert float(sl_rows[0]["sector_1_mean_um"]) == 200.0

    with open(rois_csv, encoding="utf-8-sig", newline="") as f:
        r_rows = list(csv.DictReader(f))
    assert len(r_rows) == 2  # 1 ROI row + 1 TOTAL summary row
    assert r_rows[0]["row_type"] == "ROI"
    assert r_rows[0]["roi_name"] == "Lesion_Center"
    assert float(r_rows[0]["mean_um"]) == 200.0
    assert r_rows[1]["row_type"] == "TOTAL"
    assert float(r_rows[1]["mean_um"]) == 200.0

    with open(rois_by_slice_csv, encoding="utf-8-sig", newline="") as f:
        rsl_rows = list(csv.DictReader(f))
    assert len(rsl_rows) == 1
    assert rsl_rows[0]["roi_name"] == "Lesion_Center"

    # Excel workbook with 4 formatted sheets
    xlsx_path = export_measurements_xlsx(analysis, tmp_path / "report.xlsx")
    assert xlsx_path.is_file()
    wb = load_workbook(xlsx_path)
    assert wb.sheetnames == [
        "Volume_Summary",
        "Slices_and_Sectors",
        "Custom_ROIs",
        "Custom_ROIs_By_Slice",
    ]
    assert wb["Volume_Summary"].max_row == 2
    assert wb["Slices_and_Sectors"].max_row == 4
    assert wb["Custom_ROIs"].max_row == 3  # header + 1 ROI + TOTAL
    assert wb["Custom_ROIs_By_Slice"].max_row == 2


def test_csv_omits_custom_rois_file_when_none_pinned(tmp_path: Path) -> None:
    series, _ = _sample_series_and_analysis()
    analysis_no_rois = analyze_volume(series, num_sectors=3, custom_rois=[])
    csv_paths = export_measurements_csv(analysis_no_rois, tmp_path, "no_rois")
    assert len(csv_paths) == 2
    assert all("custom_rois" not in p.name for p in csv_paths)


def test_image_and_batch_exports(tmp_path: Path) -> None:
    series, _ = _sample_series_and_analysis()
    imgs = export_volume_images(
        series,
        tmp_path / "imgs",
        "sample",
        formats=["png", "tiff", "fundus"],
        draw_contours=True,
    )
    # 3 PNG slices + 1 TIFF + 1 Fundus PNG
    assert len(imgs) == 5
    assert (tmp_path / "imgs" / "sample.tiff").is_file()
    assert (tmp_path / "imgs" / "sample_fundus.png").is_file()

    # Batch export on a directory with sample C_T001.E2E
    batch_in = tmp_path / "batch_in"
    batch_out = tmp_path / "batch_out"
    batch_in.mkdir()
    shutil.copy2(TEST_E2E_PATH, batch_in / "C_T001.E2E")

    logs: list[str] = []
    analyses = process_batch(
        batch_in,
        batch_out,
        formats=["csv", "xlsx", "fundus"],
        num_sectors=3,
        log_callback=logs.append,
    )
    assert len(analyses) == 1
    assert (batch_out / "batch_thickness_report.xlsx").is_file()
    assert (batch_out / "batch_all_volumes_summary.csv").is_file()
    assert any("Batch processing finished." in line for line in logs)


def test_export_longitudinal_csv_round_trip(tmp_path: Path) -> None:
    from datetime import datetime

    from octopy.core.exporters import export_longitudinal_csv
    from octopy.core.models import LongitudinalPoint

    patient = PatientMetadata(
        first_name="CohortA",
        surname="RD10_Mouse_07",
        pat_folder="00000007.pat",
    )
    points = [
        LongitudinalPoint(
            volume_key="7_1_1",
            source_label="00000001.sdb",
            laterality="L",
            exam_date=datetime(2026, 3, 1, 9, 0),
            day_offset=0.0,
            mean_um=212.5,
            sd_um=8.2,
            median_um=213.0,
            valid_slices=19,
            total_slices=19,
            has_contours=True,
        ),
        LongitudinalPoint(
            volume_key="7_2_1",
            source_label="00000002.sdb",
            laterality="L",
            exam_date=datetime(2026, 3, 15, 9, 0),
            day_offset=14.0,
            mean_um=float("nan"),
            sd_um=float("nan"),
            median_um=float("nan"),
            valid_slices=0,
            total_slices=19,
            has_contours=False,
        ),
    ]
    out = export_longitudinal_csv(patient, points, tmp_path / "timeline.csv")
    assert out.is_file()
    with open(out, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert rows[0]["patient_name"] == "RD10_Mouse_07, CohortA"
    assert rows[0]["exam_date"] == "2026-03-01 09:00"
    assert float(rows[0]["mean_um"]) == 212.5
    assert rows[0]["segmented"] == "Yes"
    assert rows[1]["day_offset"] == "14.0"
    assert rows[1]["mean_um"] == ""
    assert rows[1]["segmented"] == "No"

