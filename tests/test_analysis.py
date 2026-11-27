"""Unit tests for the retinal thickness analysis engine (sectors, ROIs, anomaly flags, summaries)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from octopy.core.analysis import (
    analyze_volume,
    compute_region_stats,
    compute_sectors,
    compute_thickness_profile,
    evaluate_slice_quality,
)
from octopy.core.models import (
    ContourSet,
    CustomROI,
    OCTSeriesData,
    PatientMetadata,
    QualityThresholds,
    SeriesSummary,
)


def _make_series(
    ilm_list: list[np.ndarray | None],
    bm_list: list[np.ndarray | None],
    width: int = 512,
    height: int = 496,
    scaley_mm: float = 0.004,  # 4.0 um/px for crisp hand-verifiable numbers
) -> OCTSeriesData:
    n = len(ilm_list)
    slices = [np.zeros((height, width), dtype=np.float32) for _ in range(n)]
    return OCTSeriesData(
        patient=PatientMetadata(first_name="Control", surname="Mouse_01", pat_folder="00000001.pat"),
        summary=SeriesSummary(
            volume_key="1_1_1",
            laterality="L",
            num_slices=n,
            width=width,
            height=height,
            scaley_mm=scaley_mm,
            has_oct=True,
            has_contours=True,
        ),
        slices=slices,
        pixel_spacing=[0.01, scaley_mm, 0.05],
        contours=ContourSet(ilm=ilm_list, bm=bm_list, source="heyex"),
    )


def test_thickness_profile_and_inverted_handling() -> None:
    ilm = np.array([100.0, 100.0, np.nan, 150.0, 100.0], dtype=np.float32)
    bm = np.array([150.0, 160.0, 160.0, 140.0, 150.0], dtype=np.float32)
    profile, inv = compute_thickness_profile(ilm, bm, width_px=5, scaley_um_px=4.0)

    assert inv == 1  # index 3 has bm < ilm
    assert pytest.approx(profile[0]) == 200.0
    assert pytest.approx(profile[1]) == 240.0
    assert math.isnan(profile[2])
    assert math.isnan(profile[3])
    assert pytest.approx(profile[4]) == 200.0


@pytest.mark.parametrize("width", [384, 512, 768, 1536])
@pytest.mark.parametrize("num_sectors", [2, 3, 5, 7, 10])
def test_sectors_cover_entire_bscan_without_gaps(width: int, num_sectors: int) -> None:
    prof = np.linspace(100.0, 200.0, width)
    sectors = compute_sectors(prof, num_sectors)
    assert len(sectors) == num_sectors
    assert sectors[0].x_start_px == 0
    assert sectors[-1].x_end_px == width
    for a, b in zip(sectors, sectors[1:]):
        assert a.x_end_px == b.x_start_px
    # Monotonically increasing profile -> monotonically increasing sector means
    means = [s.mean_um for s in sectors]
    assert means == sorted(means)


def test_quality_flagging_catches_all_heyex_failure_modes() -> None:
    cfg = QualityThresholds(min_valid_pct=50.0, min_median_um=30.0, max_median_um=400.0)

    # Unsegmented
    empty = compute_region_stats(np.full(100, np.nan), 0, 100)
    assert evaluate_slice_quality(empty, 0, cfg)[0] == "UNSEGMENTED"

    # Inverted
    ok_like = compute_region_stats(np.full(100, 200.0), 0, 100)
    assert evaluate_slice_quality(ok_like, 20, cfg)[0] == "INVERTED"

    # Low coverage (<50% valid)
    sparse = np.full(100, np.nan)
    sparse[:30] = 200.0
    assert evaluate_slice_quality(compute_region_stats(sparse, 0, 100), 0, cfg)[0] == "LOW_COVERAGE"

    # Out of range (e.g. a failed HEYEX contour dropping into noise at ~926 um)
    huge = np.full(100, 926.0)
    assert evaluate_slice_quality(compute_region_stats(huge, 0, 100), 0, cfg)[0] == "OUT_OF_RANGE"

    # Normal rodent retina
    normal = np.full(100, 215.0)
    assert evaluate_slice_quality(compute_region_stats(normal, 0, 100), 0, cfg)[0] == "OK"


def test_analyze_volume_excludes_flagged_and_computes_custom_rois() -> None:
    w = 500
    # Slice 0: OK, 200 um (50 px * 4 um)
    ilm0, bm0 = np.full(w, 100.0), np.full(w, 150.0)
    # Slice 1: OK, left half 120 um (30 px), right half 240 um (60 px)
    ilm1 = np.full(w, 100.0)
    bm1 = np.concatenate([np.full(250, 130.0), np.full(250, 160.0)])
    # Slice 2: Anomalous HEYEX failure (900 um -> OUT_OF_RANGE)
    ilm2, bm2 = np.full(w, 50.0), np.full(w, 275.0)

    series = _make_series([ilm0, ilm1, ilm2], [bm0, bm1, bm2], width=w, scaley_mm=0.004)
    rois = [
        CustomROI(roi_id="r1", slice_idx=1, name="Laser_Lesion", x_start_px=50, x_end_px=150),
        CustomROI(roi_id="r2", slice_idx=1, name="Control_Zone", x_start_px=300, x_end_px=400),
    ]

    # Exclude flagged slices -> volume mean is average of Slice 0 (200) and Slice 1 (180) = 190 um
    an_excl = analyze_volume(
        series,
        num_sectors=2,
        thresholds=QualityThresholds(exclude_flagged_from_summary=True),
        custom_rois=rois,
    )
    assert an_excl.valid_slices == 2
    assert an_excl.flagged_slices == 1
    assert an_excl.included_slices == 2
    assert pytest.approx(an_excl.mean_um, rel=1e-4) == 190.0
    assert an_excl.slices[2].quality_flag == "OUT_OF_RANGE"
    assert an_excl.slices[2].included_in_summary is False

    # Custom ROIs accurately isolate lesion vs healthy retina
    assert len(an_excl.custom_rois) == 2
    assert pytest.approx(an_excl.custom_rois[0].stats.mean_um) == 120.0
    assert pytest.approx(an_excl.custom_rois[1].stats.mean_um) == 240.0

    # Include flagged slices -> volume mean jumps up due to 900 um outlier
    an_incl = analyze_volume(
        series,
        num_sectors=2,
        thresholds=QualityThresholds(exclude_flagged_from_summary=False),
        custom_rois=rois,
    )
    assert an_incl.included_slices == 3
    assert an_incl.mean_um > 400.0


def test_quick_thickness_matches_analyze_volume_and_longitudinal_timeline() -> None:
    from datetime import datetime
    from pathlib import Path

    from octopy.core.analysis import (
        build_longitudinal_timeline,
        build_longitudinal_timeline_from_series,
        compute_series_quick_thickness,
        has_multiple_days,
    )
    from octopy.core.heyex_binary import EDBStudyData

    w = 200
    ilm0, bm0 = np.full(w, 80.0, dtype=np.float32), np.full(w, 130.0, dtype=np.float32)  # 200 um
    ilm1, bm1 = np.full(w, 80.0, dtype=np.float32), np.full(w, 125.0, dtype=np.float32)  # 180 um
    ilm2, bm2 = np.full(w, 50.0, dtype=np.float32), np.full(w, 275.0, dtype=np.float32)  # 900 um flagged

    edb_path = Path("/fake/00000010.edb")
    edb = EDBStudyData(
        edb_path=edb_path,
        contours={
            "v_day0": {0: {0: ilm0, 1: ilm1, 2: ilm2}, 1: {0: bm0, 1: bm1, 2: bm2}},
            "v_day7": {0: {0: ilm1}, 1: {0: bm1}},
            "v_day14": {0: {0: np.full(w, 80.0, dtype=np.float32)}, 1: {0: np.full(w, 120.0, dtype=np.float32)}},
        },
    )

    sm_day0 = SeriesSummary(
        volume_key="v_day0",
        laterality="L",
        num_slices=3,
        width=w,
        height=300,
        scaley_mm=0.004,
        acquisition_date=datetime(2026, 3, 1, 9, 0),
        has_oct=True,
        has_contours=True,
        edb_path=edb_path,
        source_label="00000001.sdb",
    )
    sm_day7 = SeriesSummary(
        volume_key="v_day7",
        laterality="L",
        num_slices=1,
        width=w,
        height=300,
        scaley_mm=0.004,
        acquisition_date=datetime(2026, 3, 8, 10, 0),
        has_oct=True,
        has_contours=True,
        edb_path=edb_path,
        source_label="00000002.sdb",
    )
    sm_day14_od = SeriesSummary(
        volume_key="v_day14",
        laterality="R",
        num_slices=1,
        width=w,
        height=300,
        scaley_mm=0.004,
        acquisition_date=datetime(2026, 3, 15, 11, 0),
        has_oct=True,
        has_contours=True,
        edb_path=edb_path,
        source_label="00000003.sdb",
    )
    sm_unseg = SeriesSummary(
        volume_key="v_unseg",
        laterality="L",
        num_slices=1,
        width=w,
        height=300,
        scaley_mm=0.004,
        acquisition_date=datetime(2026, 3, 22, 11, 0),
        has_oct=True,
        has_contours=False,
        edb_path=edb_path,
        source_label="00000004.sdb",
    )

    # Parity check: quick thickness (no .sdb load) matches full analyze_volume 1:1
    full_series = _make_series([ilm0, ilm1, ilm2], [bm0, bm1, bm2], width=w, scaley_mm=0.004)
    for excl in (True, False):
        cfg = QualityThresholds(exclude_flagged_from_summary=excl)
        an = analyze_volume(full_series, thresholds=cfg)
        q_mean, q_sd, q_med, q_valid = compute_series_quick_thickness(edb, sm_day0, thresholds=cfg)
        assert pytest.approx(q_mean, rel=1e-5) == an.mean_um
        assert pytest.approx(q_sd, rel=1e-5) == an.sd_um
        assert pytest.approx(q_med, rel=1e-5) == an.median_um
        assert q_valid == an.valid_slices

    # Longitudinal timeline ordering, day offsets, and unsegmented NaN point
    pts = build_longitudinal_timeline(
        [sm_day14_od, sm_unseg, sm_day0, sm_day7],
        {edb_path: edb},
    )
    assert len(pts) == 4
    assert [p.volume_key for p in pts] == ["v_day0", "v_day7", "v_day14", "v_unseg"]
    assert pytest.approx(pts[0].day_offset, abs=0.01) == 0.0
    assert pytest.approx(pts[1].day_offset, abs=0.1) == 7.04
    assert pytest.approx(pts[0].mean_um) == 190.0
    assert pytest.approx(pts[1].mean_um) == 180.0
    assert pytest.approx(pts[2].mean_um) == 160.0
    assert math.isnan(pts[3].mean_um)
    assert has_multiple_days(pts) is True

    # Multiple scans on the SAME calendar day -> has_multiple_days is False
    same_day_2 = SeriesSummary(
        volume_key="v_day0_pm",
        laterality="R",
        num_slices=1,
        width=w,
        height=300,
        scaley_mm=0.004,
        acquisition_date=datetime(2026, 3, 1, 16, 30),
        has_oct=True,
        has_contours=True,
        edb_path=edb_path,
        source_label="00000005.sdb",
    )
    pts_same = build_longitudinal_timeline([sm_day0, same_day_2], {edb_path: edb})
    assert has_multiple_days(pts_same) is False

    # Standalone series helper (for multi-day .e2e volumes)
    s_d0 = _make_series([ilm0], [bm0], width=w, scaley_mm=0.004)
    s_d0.summary.acquisition_date = datetime(2026, 4, 1, 9, 0)
    s_d0.summary.volume_key = "e2e_d0"
    s_d10 = _make_series([ilm1], [bm1], width=w, scaley_mm=0.004)
    s_d10.summary.acquisition_date = datetime(2026, 4, 11, 9, 0)
    s_d10.summary.volume_key = "e2e_d10"
    e2e_pts = build_longitudinal_timeline_from_series([s_d10, s_d0])
    assert [p.volume_key for p in e2e_pts] == ["e2e_d0", "e2e_d10"]
    assert has_multiple_days(e2e_pts) is True
    assert pytest.approx(e2e_pts[0].mean_um) == 200.0
    assert pytest.approx(e2e_pts[1].mean_um) == 180.0

