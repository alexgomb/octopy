"""Geometry helpers mapping Heidelberg Spectralis B-scan coordinates onto Fundus (SLO) pixels.

Coordinate convention (verified against real Spectralis .e2e and .sdb/.edb volumes):
- HEYEX chunk 10004 stores B-scan endpoints ``(posX1, posY1, posX2, posY2)`` in angular
  degrees centered at ``(0, 0)`` on the SLO localizer (standard 30° lens, or 55° widefield
  lens when any coordinate exceeds 16°).
- Positive ``+X`` runs left-to-right and positive ``+Y`` runs top-to-bottom (matching
  image row-major pixel coordinates and Heidelberg's bottom-to-top volume scan ordering,
  where slice 0 begins near ``+posY`` at the bottom of the scan box).
"""

from __future__ import annotations

import math

Point2D = tuple[float, float]
Segment2D = tuple[Point2D, Point2D]


def infer_slo_fov_deg(
    positions: list[tuple[float, float, float, float] | None],
) -> float:
    """Infer the Heidelberg Spectralis SLO field of view in degrees (30° standard or 55° widefield)."""
    max_abs = 0.0
    for pos in positions:
        if pos is None:
            continue
        for v in pos:
            if math.isfinite(v):
                max_abs = max(max_abs, abs(float(v)))
    if max_abs > 16.0:
        return 55.0
    return 30.0


def bscan_pos_to_slo_segment(
    pos: tuple[float, float, float, float] | None,
    fundus_shape: tuple[int, ...],
    *,
    fov_deg: float = 30.0,
) -> Segment2D | None:
    """Convert one B-scan angular position ``(posX1, posY1, posX2, posY2)`` into SLO pixel coords.

    Returns ``((x1_px, y1_px), (x2_px, y2_px))`` or ``None`` if invalid / degenerate.
    """
    if pos is None or len(pos) != 4 or len(fundus_shape) < 2:
        return None
    height, width = int(fundus_shape[0]), int(fundus_shape[1])
    if height <= 0 or width <= 0 or fov_deg <= 0:
        return None

    x1_deg, y1_deg, x2_deg, y2_deg = (float(v) for v in pos)
    if not all(math.isfinite(v) for v in (x1_deg, y1_deg, x2_deg, y2_deg)):
        return None

    x1_px = (0.5 + x1_deg / fov_deg) * width
    y1_px = (0.5 + y1_deg / fov_deg) * height
    x2_px = (0.5 + x2_deg / fov_deg) * width
    y2_px = (0.5 + y2_deg / fov_deg) * height

    # Reject zero-length / degenerate point metadata
    if math.hypot(x2_px - x1_px, y2_px - y1_px) < 1.0:
        return None

    return ((x1_px, y1_px), (x2_px, y2_px))


def compute_volume_slo_segments(
    positions: list[tuple[float, float, float, float] | None],
    fundus_shape: tuple[int, ...],
    *,
    fov_deg: float | None = None,
) -> list[Segment2D | None]:
    """Map every slice's B-scan position in a volume to SLO pixel segments."""
    if not positions or len(fundus_shape) < 2:
        return []
    eff_fov = float(fov_deg) if (fov_deg is not None and fov_deg > 0) else infer_slo_fov_deg(positions)
    return [bscan_pos_to_slo_segment(pos, fundus_shape, fov_deg=eff_fov) for pos in positions]


def project_interval_on_segment(
    segment: Segment2D,
    x_start_px: int,
    x_end_px: int,
    bscan_width_px: int,
) -> Segment2D:
    """Project a horizontal B-scan X interval ``[x_start_px, x_end_px]`` onto its SLO scan line."""
    (x1, y1), (x2, y2) = segment
    denom = max(1.0, float(bscan_width_px - 1))
    lo = min(x_start_px, x_end_px)
    hi = max(x_start_px, x_end_px)
    t0 = max(0.0, min(1.0, float(lo) / denom))
    t1 = max(0.0, min(1.0, float(hi) / denom))

    px0 = x1 + t0 * (x2 - x1)
    py0 = y1 + t0 * (y2 - y1)
    px1 = x1 + t1 * (x2 - x1)
    py1 = y1 + t1 * (y2 - y1)
    return ((px0, py0), (px1, py1))


def point_to_segment_distance(px: float, py: float, segment: Segment2D) -> float:
    """Compute exact Euclidean distance from point ``(px, py)`` to finite segment ``(p1, p2)``."""
    (x1, y1), (x2, y2) = segment
    dx = x2 - x1
    dy = y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / seg_len_sq
    t = max(0.0, min(1.0, t))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def find_nearest_slice_on_slo(
    click_x: float,
    click_y: float,
    segments: list[Segment2D | None],
    *,
    max_distance_px: float = 16.0,
) -> int | None:
    """Return the index of the closest B-scan line to ``(click_x, click_y)`` within tolerance."""
    best_idx: int | None = None
    best_dist = float(max_distance_px)
    for idx, seg in enumerate(segments):
        if seg is None:
            continue
        dist = point_to_segment_distance(click_x, click_y, seg)
        if dist <= best_dist:
            best_dist = dist
            best_idx = idx
    return best_idx
