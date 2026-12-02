"""Pure-NumPy interactive ILM/BM retinal contour editing engine and Undo/Redo stack.

Provides:
- Smooth freehand brush redraw with Gaussian smoothing and cosine boundary feathering.
- Monotone cubic Hermite spline (Fritsch-Carlson PCHIP) for draggable control points
  with zero Runge overshoot near steep anatomical transitions (e.g. optic nerve head or lesions).
- Lightweight per-slice Undo/Redo stack (`Ctrl+Z` / `Ctrl+Y`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _gaussian_kernel_1d(sigma: float) -> np.ndarray:
    """Build a normalized 1D Gaussian convolution kernel in pure NumPy."""
    if sigma <= 0.2:
        return np.array([1.0], dtype=np.float64)
    radius = max(1, int(round(3.0 * sigma)))
    xs = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (xs / sigma) ** 2)
    kernel /= kernel.sum()
    return kernel


def apply_smooth_brush(
    curve: np.ndarray | None,
    x_points: list[float] | np.ndarray,
    y_points: list[float] | np.ndarray,
    width_px: int,
    height_px: int,
    *,
    smooth_sigma: float = 2.0,
    feather_px: int = 12,
) -> np.ndarray:
    """Apply a freehand smooth brush stroke onto a 1D retinal contour array.

    Supports both refining an existing HEYEX contour and drawing on a previously
    unsegmented (all-NaN or None) slice.

    Args:
        curve: Existing 1D contour array (length *width_px*) or None.
        x_points: Mouse stroke X coordinates in pixels.
        y_points: Mouse stroke Y coordinates in pixels.
        width_px: B-scan horizontal width in pixels.
        height_px: B-scan vertical height in pixels.
        smooth_sigma: Gaussian smoothing sigma (in columns) applied to the painted stroke.
        feather_px: Cosine blend half-width at both ends of the stroke when joining an
            existing finite contour.

    Returns:
        New float32 array of shape ``(width_px,)`` with the smoothed stroke applied.
    """
    if width_px <= 0 or height_px <= 0:
        return np.empty(0, dtype=np.float32)

    if curve is None or len(curve) != width_px:
        base = np.full(width_px, np.nan, dtype=np.float64)
    else:
        base = np.asarray(curve, dtype=np.float64).copy()

    xs = np.asarray(x_points, dtype=np.float64)
    ys = np.asarray(y_points, dtype=np.float64)
    valid_pts = np.isfinite(xs) & np.isfinite(ys)
    xs = xs[valid_pts]
    ys = ys[valid_pts]
    if xs.size == 0:
        return base.astype(np.float32)

    xs = np.clip(xs, 0.0, float(width_px - 1))
    ys = np.clip(ys, 0.0, float(height_px - 1))

    # Deduplicate/aggregate X coordinates monotonically (last drawn Y wins at identical X)
    # Sort while preserving last point at duplicate rounded columns
    col_map: dict[int, float] = {}
    for xv, yv in zip(xs, ys, strict=False):
        col_map[int(round(float(xv)))] = float(yv)

    sorted_cols = np.array(sorted(col_map.keys()), dtype=np.float64)
    sorted_vals = np.array([col_map[int(c)] for c in sorted_cols], dtype=np.float64)

    x_min = max(0, int(sorted_cols[0]))
    x_max = min(width_px - 1, int(sorted_cols[-1]))
    span_cols = np.arange(x_min, x_max + 1, dtype=np.float64)

    if sorted_cols.size == 1:
        painted = np.full(span_cols.shape, sorted_vals[0], dtype=np.float64)
    else:
        painted = np.interp(span_cols, sorted_cols, sorted_vals)

    # Smooth the painted segment with edge-replicated Gaussian convolution
    if painted.size >= 3 and smooth_sigma > 0.2:
        kernel = _gaussian_kernel_1d(smooth_sigma)
        pad = kernel.size // 2
        padded = np.pad(painted, pad_width=pad, mode="edge")
        painted = np.convolve(padded, kernel, mode="valid")

    out = base.copy()
    out[x_min : x_max + 1] = painted

    # Cosine feathering at left and right joins if adjacent existing contour is finite
    if feather_px > 0 and painted.size >= 4:
        left_anchor_valid = x_min > 0 and np.isfinite(base[x_min - 1])
        right_anchor_valid = x_max < width_px - 1 and np.isfinite(base[x_max + 1])

        if left_anchor_valid:
            blend_len = min(feather_px, painted.size // 2)
            if blend_len > 0:
                t = np.linspace(0.0, 1.0, blend_len + 2)[1:-1]
                w = 0.5 * (1.0 - np.cos(np.pi * t))  # 0 -> 1 smoothly
                idx_slice = slice(x_min, x_min + blend_len)
                old_seg = base[idx_slice]
                finite_mask = np.isfinite(old_seg)
                if np.any(finite_mask):
                    out[idx_slice] = np.where(
                        finite_mask,
                        (1.0 - w) * old_seg + w * out[idx_slice],
                        out[idx_slice],
                    )

        if right_anchor_valid:
            blend_len = min(feather_px, painted.size // 2)
            if blend_len > 0:
                t = np.linspace(0.0, 1.0, blend_len + 2)[1:-1]
                w = 0.5 * (1.0 + np.cos(np.pi * t))  # 1 -> 0 smoothly
                idx_slice = slice(x_max - blend_len + 1, x_max + 1)
                old_seg = base[idx_slice]
                finite_mask = np.isfinite(old_seg)
                if np.any(finite_mask):
                    out[idx_slice] = np.where(
                        finite_mask,
                        (1.0 - w) * old_seg + w * out[idx_slice],
                        out[idx_slice],
                    )

    valid = np.isfinite(out)
    out[valid] = np.clip(out[valid], 0.0, float(height_px - 1))
    return out.astype(np.float32)


def evaluate_pchip_spline(
    control_points: list[tuple[float, float]] | np.ndarray,
    width_px: int,
    height_px: int,
) -> np.ndarray:
    """Evaluate a pure-NumPy monotone cubic Hermite spline (Fritsch-Carlson PCHIP).

    Guarantees C1 smoothness, exact interpolation through every control point,
    and zero overshoot/ringing across steep retinal boundaries.

    Args:
        control_points: Sequence of ``(x_px, y_px)`` control knots.
        width_px: Output contour length in columns.
        height_px: Maximum valid Y height for clamping.

    Returns:
        float32 array of shape ``(width_px,)``. Columns outside ``[x_first, x_last]``
        are clamped flat to the nearest endpoint if knots span at least 2 columns, or NaN
        if fewer than 2 knots exist.
    """
    if width_px <= 0 or height_px <= 0:
        return np.empty(0, dtype=np.float32)

    pts = np.asarray(control_points, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] == 0 or pts.shape[1] != 2:
        return np.full(width_px, np.nan, dtype=np.float32)

    finite = np.isfinite(pts[:, 0]) & np.isfinite(pts[:, 1])
    pts = pts[finite]
    if pts.shape[0] == 0:
        return np.full(width_px, np.nan, dtype=np.float32)

    # Sort by X and merge nearly-coincident X coordinates
    order = np.argsort(pts[:, 0])
    pts = pts[order]
    dedup_x: list[float] = [float(pts[0, 0])]
    dedup_y: list[float] = [float(pts[0, 1])]
    for xv, yv in pts[1:]:
        if float(xv) - dedup_x[-1] < 1e-3:
            dedup_y[-1] = float(yv)
        else:
            dedup_x.append(float(xv))
            dedup_y.append(float(yv))

    xk = np.clip(np.array(dedup_x, dtype=np.float64), 0.0, float(width_px - 1))
    yk = np.clip(np.array(dedup_y, dtype=np.float64), 0.0, float(height_px - 1))
    n = xk.size
    x_eval = np.arange(width_px, dtype=np.float64)

    if n == 1:
        return np.full(width_px, float(yk[0]), dtype=np.float32)
    if n == 2:
        y_lin = np.interp(x_eval, xk, yk)
        return np.clip(y_lin, 0.0, float(height_px - 1)).astype(np.float32)

    # Step sizes & secant slopes
    h = np.diff(xk)
    delta = np.diff(yk) / h

    # Fritsch-Carlson / weighted harmonic mean interior derivatives
    d = np.zeros(n, dtype=np.float64)
    for i in range(1, n - 1):
        if delta[i - 1] * delta[i] > 0.0:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            d[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
        else:
            d[i] = 0.0

    # Non-centered three-point shape-preserving endpoint slopes
    def _endpoint_slope(h0: float, h1: float, del0: float, del1: float) -> float:
        slope = ((2.0 * h0 + h1) * del0 - h0 * del1) / (h0 + h1)
        if np.sign(slope) != np.sign(del0):
            return 0.0
        if np.sign(del0) != np.sign(del1) and abs(slope) > abs(3.0 * del0):
            return 3.0 * del0
        return slope

    d[0] = _endpoint_slope(h[0], h[1], delta[0], delta[1])
    d[-1] = _endpoint_slope(h[-1], h[-2], delta[-1], delta[-2])

    # Evaluate piecewise cubic Hermite polynomials across x_eval
    y_out = np.empty(width_px, dtype=np.float64)
    x_clamped = np.clip(x_eval, xk[0], xk[-1])
    seg_idx = np.clip(np.searchsorted(xk, x_clamped, side="right") - 1, 0, n - 2)

    x0 = xk[seg_idx]
    h_seg = h[seg_idx]
    t = (x_clamped - x0) / h_seg
    t2 = t * t
    t3 = t2 * t

    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2

    y_out = (
        h00 * yk[seg_idx]
        + h10 * h_seg * d[seg_idx]
        + h01 * yk[seg_idx + 1]
        + h11 * h_seg * d[seg_idx + 1]
    )
    return np.clip(y_out, 0.0, float(height_px - 1)).astype(np.float32)


def sample_control_points(
    curve: np.ndarray | None,
    width_px: int,
    height_px: int,
    *,
    num_knots: int = 9,
    default_y_frac: float = 0.45,
) -> list[tuple[float, float]]:
    """Sample evenly spaced draggable control points along an existing contour.

    If the slice has no finite contour values yet, initializes a clean horizontal guide
    at ``default_y_frac * height_px`` so the user can segment from scratch.
    """
    if width_px <= 1 or height_px <= 1:
        return []

    k = max(3, min(num_knots, width_px))
    if curve is not None and len(curve) == width_px:
        arr = np.asarray(curve, dtype=np.float64)
        valid_cols = np.where(np.isfinite(arr))[0]
        if valid_cols.size >= 2:
            x_positions = np.linspace(float(valid_cols[0]), float(valid_cols[-1]), k)
            y_positions = np.interp(x_positions, valid_cols.astype(np.float64), arr[valid_cols])
            return [
                (float(x), float(np.clip(y, 0.0, height_px - 1)))
                for x, y in zip(x_positions, y_positions, strict=False)
            ]

    y_guide = float(np.clip(default_y_frac * height_px, 0.0, height_px - 1))
    x_positions = np.linspace(0.0, float(width_px - 1), k)
    return [(float(x), y_guide) for x in x_positions]


@dataclass
class ContourEditCommand:
    """Single reversible edit delta for one contour layer on one B-scan slice."""

    slice_idx: int
    layer: str  # "ilm" or "bm"
    before: np.ndarray | None
    after: np.ndarray | None
    was_modified_before: bool = False


class ContourUndoStack:
    """Bounded Undo/Redo stack (`Ctrl+Z` / `Ctrl+Y`) for manual contour editing."""

    def __init__(self, max_depth: int = 100) -> None:
        self._max_depth = max(1, int(max_depth))
        self._undo: list[ContourEditCommand] = []
        self._redo: list[ContourEditCommand] = []

    @property
    def can_undo(self) -> bool:
        return len(self._undo) > 0

    @property
    def can_redo(self) -> bool:
        return len(self._redo) > 0

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def push(self, cmd: ContourEditCommand) -> None:
        self._undo.append(cmd)
        if len(self._undo) > self._max_depth:
            self._undo.pop(0)
        self._redo.clear()

    def pop_undo(self) -> ContourEditCommand | None:
        if not self._undo:
            return None
        cmd = self._undo.pop()
        self._redo.append(cmd)
        return cmd

    def pop_redo(self) -> ContourEditCommand | None:
        if not self._redo:
            return None
        cmd = self._redo.pop()
        self._undo.append(cmd)
        return cmd
