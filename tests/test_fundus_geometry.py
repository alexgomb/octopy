"""Tests for Fundus (SLO) B-scan coordinate mapping, ROI/window projection & click hit-testing."""

from __future__ import annotations

from octopy.core.fundus_geometry import (
    bscan_pos_to_slo_segment,
    compute_volume_slo_segments,
    find_nearest_slice_on_slo,
    infer_slo_fov_deg,
    project_interval_on_segment,
)


def test_infer_slo_fov_and_segment_mapping_standard_30deg_and_widefield_55deg() -> None:
    pos_30 = [(-15.0, 12.5, 15.0, 12.5), (-15.0, 0.0, 15.0, 0.0), (-15.0, -12.5, 15.0, -12.5)]
    assert infer_slo_fov_deg(pos_30) == 30.0

    segs = compute_volume_slo_segments(pos_30, (768, 768))
    assert len(segs) == 3
    # Center line (-15, 0) -> (+15, 0) maps to (0, 384) -> (768, 384)
    (x1, y1), (x2, y2) = segs[1]
    assert abs(x1 - 0.0) < 1e-4 and abs(y1 - 384.0) < 1e-4
    assert abs(x2 - 768.0) < 1e-4 and abs(y2 - 384.0) < 1e-4
    # Slice 0 (+12.5 deg) sits near bottom (y > 384), slice 2 (-12.5 deg) near top (y < 384)
    assert segs[0][0][1] > 384.0
    assert segs[2][0][1] < 384.0

    # Widefield 55 deg scan automatically switches FOV
    pos_55 = [(-25.0, 0.0, 25.0, 0.0)]
    assert infer_slo_fov_deg(pos_55) == 55.0

    # Zero-length / degenerate point position returns None safely
    assert bscan_pos_to_slo_segment((7.8, -4.8, 7.8, -4.8), (768, 768)) is None


def test_project_interval_on_horizontal_and_diagonal_segments() -> None:
    # Horizontal segment from (100, 200) to (500, 200), B-scan width 401 px (indices 0..400)
    seg = ((100.0, 200.0), (500.0, 200.0))
    (px0, py0), (px1, py1) = project_interval_on_segment(seg, 100, 300, 401)
    assert abs(px0 - 200.0) < 1e-4 and abs(py0 - 200.0) < 1e-4
    assert abs(px1 - 400.0) < 1e-4 and abs(py1 - 200.0) < 1e-4

    # Diagonal radial scan line
    diag = ((100.0, 100.0), (300.0, 500.0))
    (dx0, dy0), (dx1, dy1) = project_interval_on_segment(diag, 0, 50, 101)
    assert abs(dx0 - 100.0) < 1e-4 and abs(dy0 - 100.0) < 1e-4
    assert abs(dx1 - 200.0) < 1e-4 and abs(dy1 - 300.0) < 1e-4


def test_find_nearest_slice_on_slo_hit_testing() -> None:
    segs = [
        ((100.0, 100.0), (600.0, 100.0)),
        ((100.0, 200.0), (600.0, 200.0)),
        ((100.0, 300.0), (600.0, 300.0)),
    ]
    assert find_nearest_slice_on_slo(350.0, 196.0, segs, max_distance_px=15.0) == 1
    assert find_nearest_slice_on_slo(350.0, 308.0, segs, max_distance_px=15.0) == 2
    # Too far from any line -> None
    assert find_nearest_slice_on_slo(350.0, 500.0, segs, max_distance_px=15.0) is None
