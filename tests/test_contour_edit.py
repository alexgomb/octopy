"""Tests for pure-NumPy ILM/BM manual editing (smooth brush, PCHIP spline, Undo/Redo, Restore HEYEX)."""

from __future__ import annotations

import numpy as np

from octopy.core.contour_edit import (
    ContourEditCommand,
    ContourUndoStack,
    apply_smooth_brush,
    evaluate_pchip_spline,
    sample_control_points,
)
from octopy.core.models import ContourSet


def test_smooth_brush_refines_existing_contour_and_handles_unsegmented_nan_slice() -> None:
    w, h = 200, 150
    base = np.full(w, 60.0, dtype=np.float32)

    # Paint a raised bump in columns [80..120] to y=40
    xs = [80.0, 100.0, 120.0]
    ys = [40.0, 40.0, 40.0]
    edited = apply_smooth_brush(base, xs, ys, w, h, smooth_sigma=2.0, feather_px=10)
    assert edited.shape == (w,)
    # Untouched ends stay identical
    assert float(edited[10]) == 60.0
    assert float(edited[180]) == 60.0
    # Center of stroke moved to ~40
    assert abs(float(edited[100]) - 40.0) < 1.0
    # Feathered boundary smoothly transitions between 60 and 40 (no cliff)
    assert 40.0 < float(edited[83]) < 60.0

    # Also works starting from an all-NaN (unsegmented) slice
    nan_base = np.full(w, np.nan, dtype=np.float32)
    drawn = apply_smooth_brush(nan_base, [20.0, 100.0], [50.0, 70.0], w, h)
    assert np.isnan(drawn[5])
    assert np.isfinite(drawn[60])
    assert abs(float(drawn[60]) - 60.0) < 1.5


def test_pchip_spline_interpolates_knots_without_runge_overshoot() -> None:
    w, h = 200, 150
    # Step-like lesion profile that causes wild ringing in unconstrained cubic splines
    knots = [(0.0, 60.0), (50.0, 60.0), (80.0, 60.0), (95.0, 110.0), (130.0, 110.0), (199.0, 110.0)]
    curve = evaluate_pchip_spline(knots, w, h)
    assert curve.shape == (w,)
    # Exact match at every knot
    for kx, ky in knots:
        assert abs(float(curve[int(kx)]) - ky) < 1e-3
    # Zero overshoot outside [60, 110]
    assert float(np.min(curve)) >= 60.0 - 1e-4
    assert float(np.max(curve)) <= 110.0 + 1e-4


def test_sample_control_points_handles_valid_and_empty_contours() -> None:
    pts_valid = sample_control_points(np.linspace(40.0, 80.0, 200, dtype=np.float32), 200, 150, num_knots=9)
    assert len(pts_valid) == 9
    assert abs(pts_valid[0][1] - 40.0) < 0.5
    assert abs(pts_valid[-1][1] - 80.0) < 0.5

    pts_empty = sample_control_points(None, 200, 150, num_knots=7, default_y_frac=0.4)
    assert len(pts_empty) == 7
    assert all(abs(y - 60.0) < 1e-3 for _, y in pts_empty)


def test_contour_set_provenance_and_restore_heyex_and_undo_stack() -> None:
    ilm_orig = [np.full(100, 50.0, dtype=np.float32), np.full(100, 52.0, dtype=np.float32)]
    bm_orig = [np.full(100, 100.0, dtype=np.float32), np.full(100, 102.0, dtype=np.float32)]
    cset = ContourSet(ilm=ilm_orig, bm=bm_orig, source="heyex")
    cset.snapshot_originals(2)

    assert cset.source == "heyex"
    assert not cset.is_modified
    assert cset.slice_provenance(0) == "heyex"

    # Edit slice 0 ILM
    new_ilm = np.full(100, 42.0, dtype=np.float32)
    cset.set_slice_contour(0, "ilm", new_ilm, operator_id="AG")
    assert cset.is_modified is True
    assert cset.source == "manual_corrected"
    assert cset.modified_slices == {0}
    assert cset.slice_provenance(0) == "manual_corrected"
    assert cset.slice_provenance(1) == "heyex"
    assert cset.operator_id == "AG"

    # Original HEYEX snapshot remained immutable
    assert float(cset.original_ilm[0][0]) == 50.0

    # Restore slice 0 -> returns cleanly to HEYEX original
    assert cset.restore_slice(0) is True
    assert float(cset.ilm[0][0]) == 50.0
    assert cset.modified_slices == set()
    assert cset.is_modified is False
    assert cset.source == "heyex"

    # Verify ContourUndoStack push / undo / redo
    stack = ContourUndoStack(max_depth=5)
    assert not stack.can_undo and not stack.can_redo
    cmd = ContourEditCommand(0, "ilm", ilm_orig[0], new_ilm, False)
    stack.push(cmd)
    assert stack.can_undo and not stack.can_redo
    popped = stack.pop_undo()
    assert popped is cmd
    assert not stack.can_undo and stack.can_redo
    redone = stack.pop_redo()
    assert redone is cmd
    assert stack.can_undo and not stack.can_redo
