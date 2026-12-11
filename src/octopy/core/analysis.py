"""Pure NumPy retinal thickness analysis engine (axial µm, N sectors, sliding windows, ROIs, quality flags)."""

from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np

from octopy.core.heyex_binary import EDBStudyData, build_contour_set_from_dict
from octopy.core.models import (
    CustomROI,
    LongitudinalPoint,
    MeasurementVerification,
    OCTSeriesData,
    QualityThresholds,
    RegionStats,
    SelectedMeasurement,
    SeriesSummary,
    SliceAnalysis,
    VolumeAnalysis,
)


def compute_thickness_profile(
    ilm: np.ndarray | None,
    bm: np.ndarray | None,
    width_px: int,
    scaley_um_px: float,
) -> tuple[np.ndarray, int]:
    """Compute axial retinal thickness in µm across [0, width_px).

    Returns:
        (thickness_um, inverted_count) where `thickness_um` has length `width_px` with
        NaN for missing or inverted columns, and `inverted_count` counts columns where BM < ILM.
    """
    profile = np.full(width_px, np.nan, dtype=np.float64)
    if ilm is None or bm is None or width_px <= 0 or scaley_um_px <= 0:
        return profile, 0

    n = min(width_px, len(ilm), len(bm))
    if n <= 0:
        return profile, 0

    c0 = np.asarray(ilm[:n], dtype=np.float64)
    c1 = np.asarray(bm[:n], dtype=np.float64)
    valid = (~np.isnan(c0)) & (~np.isnan(c1))
    if not np.any(valid):
        return profile, 0

    diff_px = c1[valid] - c0[valid]
    inverted_mask = diff_px < 0.0
    inverted_count = int(np.sum(inverted_mask))

    # Keep only physically non-negative thicknesses in the measurement profile
    valid_indices = np.flatnonzero(valid)
    positive_mask = ~inverted_mask
    if np.any(positive_mask):
        profile[valid_indices[positive_mask]] = diff_px[positive_mask] * scaley_um_px

    return profile, inverted_count


def compute_region_stats(
    thickness_um: np.ndarray,
    x_start_px: int,
    x_end_px: int,
    label: str = "Region",
) -> RegionStats:
    """Calculate mean, SD, median, min, max, and valid coverage over [x_start_px, x_end_px)."""
    width = len(thickness_um)
    if width <= 0:
        return RegionStats(
            label=label,
            x_start_px=0,
            x_end_px=0,
            x_start_pct=0.0,
            x_end_pct=0.0,
            mean_um=float("nan"),
            sd_um=float("nan"),
            median_um=float("nan"),
            min_um=float("nan"),
            max_um=float("nan"),
            valid_cols=0,
            total_cols=0,
            valid_pct=0.0,
        )

    xs = max(0, min(width - 1, int(x_start_px)))
    xe = max(xs + 1, min(width, int(x_end_px)))
    sub = thickness_um[xs:xe]
    total_cols = len(sub)
    valid_vals = sub[~np.isnan(sub)]
    valid_cols = len(valid_vals)
    valid_pct = (100.0 * valid_cols / total_cols) if total_cols > 0 else 0.0

    if valid_cols > 0:
        mean_um = float(np.mean(valid_vals))
        sd_um = float(np.std(valid_vals, ddof=0))
        median_um = float(np.median(valid_vals))
        q25, q75 = np.percentile(valid_vals, [25.0, 75.0])
        iqr_um = float(q75 - q25)
        min_um = float(np.min(valid_vals))
        max_um = float(np.max(valid_vals))
    else:
        mean_um = sd_um = median_um = iqr_um = min_um = max_um = float("nan")

    return RegionStats(
        label=label,
        x_start_px=xs,
        x_end_px=xe,
        x_start_pct=round(100.0 * xs / width, 2),
        x_end_pct=round(100.0 * xe / width, 2),
        mean_um=mean_um,
        sd_um=sd_um,
        median_um=median_um,
        min_um=min_um,
        max_um=max_um,
        valid_cols=valid_cols,
        total_cols=total_cols,
        valid_pct=valid_pct,
        iqr_um=iqr_um,
    )


def compute_sectors(thickness_um: np.ndarray, num_sectors: int) -> list[RegionStats]:
    """Divide [0, width) evenly into `num_sectors` (2..10) contiguous horizontal sectors."""
    n_sec = max(1, min(20, int(num_sectors)))
    width = len(thickness_um)
    edges = np.linspace(0, width, n_sec + 1)
    sectors: list[RegionStats] = []
    for i in range(n_sec):
        xs = int(round(edges[i]))
        xe = int(round(edges[i + 1]))
        if xe <= xs and width > 0:
            xe = min(width, xs + 1)
        sectors.append(compute_region_stats(thickness_um, xs, xe, label=f"Sector {i + 1}"))
    return sectors


def evaluate_slice_quality(
    global_stats: RegionStats,
    inverted_count: int,
    thresholds: QualityThresholds,
) -> tuple[str, str]:
    """Classify a B-scan's segmentation quality to detect HEYEX failures automatically."""
    if global_stats.valid_cols == 0 and inverted_count == 0:
        return "UNSEGMENTED", "No valid ILM/BM contour overlap"

    if global_stats.total_cols > 0 and inverted_count > max(5, int(0.05 * global_stats.total_cols)):
        return "INVERTED", f"BM lies above ILM in {inverted_count} columns"

    if global_stats.valid_pct < thresholds.min_valid_pct:
        return (
            "LOW_COVERAGE",
            f"Valid coverage {global_stats.valid_pct:.1f}% < {thresholds.min_valid_pct:.0f}%",
        )

    med = global_stats.median_um
    if np.isnan(med):
        return "UNSEGMENTED", "No finite thickness values"

    if med < thresholds.min_median_um or med > thresholds.max_median_um:
        return (
            "OUT_OF_RANGE",
            f"Median {med:.1f} µm outside [{thresholds.min_median_um:.0f}, {thresholds.max_median_um:.0f}] µm",
        )

    return "OK", "Valid retinal segmentation"


def _evaluate_custom_roi(
    roi: CustomROI,
    slice_results: list[SliceAnalysis],
) -> CustomROI | None:
    """Evaluate a single-slice, slice-range, or full-volume CustomROI across covered slices."""
    num_slices = len(slice_results)
    if num_slices == 0:
        return None
    s0, s1 = roi.effective_slice_range(num_slices)
    if s1 < s0:
        return None

    slice_stats_map: dict[int, RegionStats] = {}
    included_chunks: list[np.ndarray] = []
    all_valid_chunks: list[np.ndarray] = []
    included_total_cols = 0
    all_total_cols = 0
    n_flagged = 0
    n_included = 0

    clamped_xs = roi.x_start_px
    clamped_xe = roi.x_end_px
    ref_width = slice_results[s0].width_px

    for s_idx in range(s0, s1 + 1):
        sl = slice_results[s_idx]
        st = compute_region_stats(sl.thickness_um, roi.x_start_px, roi.x_end_px, label=roi.name)
        slice_stats_map[s_idx] = st
        clamped_xs = st.x_start_px
        clamped_xe = st.x_end_px
        sub = sl.thickness_um[st.x_start_px : st.x_end_px]
        finite_sub = sub[~np.isnan(sub)]

        if sl.quality_flag != "OK":
            n_flagged += 1

        all_total_cols += st.total_cols
        if finite_sub.size > 0:
            all_valid_chunks.append(finite_sub)

        if sl.included_in_summary:
            included_total_cols += st.total_cols
            if finite_sub.size > 0:
                included_chunks.append(finite_sub)
                n_included += 1

    # Single-slice ROI always reports that slice's exact stats directly
    if roi.scope == "slice" or s0 == s1:
        agg_stats = slice_stats_map[s0]
        n_inc = 1 if (slice_results[s0].included_in_summary and agg_stats.valid_cols > 0) else (
            1 if agg_stats.valid_cols > 0 else 0
        )
        return CustomROI(
            roi_id=roi.roi_id,
            slice_idx=s0,
            name=roi.name,
            x_start_px=agg_stats.x_start_px,
            x_end_px=agg_stats.x_end_px,
            stats=agg_stats,
            scope=roi.scope,
            slice_start=s0,
            slice_end=s1,
            slice_stats=slice_stats_map,
            n_slices_total=1,
            n_slices_included=n_inc,
            n_slices_flagged=n_flagged,
        )

    # Multi-slice (range or volume) ROI: pool all valid columns across included slices
    use_chunks = included_chunks if included_chunks else all_valid_chunks
    use_total_cols = included_total_cols if included_chunks else all_total_cols
    n_used = n_included if included_chunks else sum(1 for st in slice_stats_map.values() if st.valid_cols > 0)

    if use_chunks:
        pooled = np.concatenate(use_chunks)
        mean_um = float(np.mean(pooled))
        sd_um = float(np.std(pooled, ddof=0))
        median_um = float(np.median(pooled))
        q25, q75 = np.percentile(pooled, [25.0, 75.0])
        iqr_um = float(q75 - q25)
        min_um = float(np.min(pooled))
        max_um = float(np.max(pooled))
        valid_cols = int(pooled.size)
        valid_pct = (100.0 * valid_cols / use_total_cols) if use_total_cols > 0 else 0.0
    else:
        mean_um = sd_um = median_um = iqr_um = min_um = max_um = float("nan")
        valid_cols = 0
        valid_pct = 0.0

    agg_stats = RegionStats(
        label=roi.name,
        x_start_px=clamped_xs,
        x_end_px=clamped_xe,
        x_start_pct=round(100.0 * clamped_xs / ref_width, 2) if ref_width > 0 else 0.0,
        x_end_pct=round(100.0 * clamped_xe / ref_width, 2) if ref_width > 0 else 0.0,
        mean_um=mean_um,
        sd_um=sd_um,
        median_um=median_um,
        min_um=min_um,
        max_um=max_um,
        valid_cols=valid_cols,
        total_cols=use_total_cols,
        valid_pct=valid_pct,
        iqr_um=iqr_um,
    )

    return CustomROI(
        roi_id=roi.roi_id,
        slice_idx=s0,
        name=roi.name,
        x_start_px=clamped_xs,
        x_end_px=clamped_xe,
        stats=agg_stats,
        scope=roi.scope,
        slice_start=s0,
        slice_end=s1,
        slice_stats=slice_stats_map,
        n_slices_total=(s1 - s0 + 1),
        n_slices_included=n_used,
        n_slices_flagged=n_flagged,
    )


def _derive_subset_segmentation_source(
    slices: list[SliceAnalysis],
    slice_indices: list[int],
    modified_slices_used: list[int],
) -> str:
    """Derive exact segmentation provenance strictly for the slices used by a measurement."""
    if modified_slices_used:
        for s_idx in modified_slices_used:
            if 0 <= s_idx < len(slices) and slices[s_idx].segmentation_source == "manual_corrected":
                return "manual_corrected"
        return "manual"
    for s_idx in slice_indices:
        if 0 <= s_idx < len(slices):
            src = slices[s_idx].segmentation_source
            if src and src != "none":
                return src
    return "none"


def resolve_selected_measurement(
    analysis: VolumeAnalysis,
    selection: SelectedMeasurement,
) -> SelectedMeasurement | None:
    """Resolve and recompute a SelectedMeasurement against a live VolumeAnalysis.

    Returns a fresh SelectedMeasurement with up-to-date numerical snapshot and provenance,
    or None if the referenced slice, sector, or custom ROI no longer exists.
    """
    n_slices = len(analysis.slices)
    if n_slices == 0:
        return None

    mod_set = set(analysis.modified_slices)
    primary_metric = selection.primary_metric if selection.primary_metric in ("mean", "median") else "mean"
    operator_id = selection.operator_id.strip() or analysis.operator_id.strip()
    selected_at_utc = selection.selected_at_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    src_type = selection.source_type
    slice_idx: int | None = None
    sector_idx: int | None = None
    roi_id = ""
    source_label = ""
    slice_indices: list[int] = []
    n_slices_used = 0
    x_start_px: int | None = None
    x_end_px: int | None = None
    x_start_pct: float | None = None
    x_end_pct: float | None = None
    mean_um = sd_um = median_um = iqr_um = min_um = max_um = float("nan")
    valid_cols = 0
    total_cols = 0
    valid_pct = 0.0

    if src_type == "volume_summary":
        included = [
            s for s in analysis.slices if s.included_in_summary and s.global_stats.valid_cols > 0
        ]
        slice_indices = [s.slice_idx for s in included]
        n_slices_used = len(included)
        width_px = analysis.slices[0].width_px if analysis.slices else analysis.summary.width
        x_start_px = 0
        x_end_px = width_px
        x_start_pct = 0.0
        x_end_pct = 100.0 if width_px > 0 else 0.0
        source_label = f"Volume Summary ({n_slices_used}/{n_slices} slices)"
        mean_um = analysis.mean_um
        sd_um = analysis.sd_um
        median_um = analysis.median_um
        min_um = analysis.min_um
        max_um = analysis.max_um
        total_cols = sum(s.global_stats.total_cols for s in included)
        if included:
            all_valid = np.concatenate([s.thickness_um[~np.isnan(s.thickness_um)] for s in included])
            valid_cols = int(all_valid.size)
            valid_pct = (100.0 * valid_cols / total_cols) if total_cols > 0 else 0.0
            if valid_cols > 0:
                q25, q75 = np.percentile(all_valid, [25.0, 75.0])
                iqr_um = float(q75 - q25)

    elif src_type == "single_slice":
        if selection.slice_idx is None or not (0 <= selection.slice_idx < n_slices):
            return None
        slice_idx = int(selection.slice_idx)
        sl = analysis.slices[slice_idx]
        g = sl.global_stats
        slice_indices = [slice_idx]
        n_slices_used = 1 if g.valid_cols > 0 else 0
        x_start_px = g.x_start_px
        x_end_px = g.x_end_px
        x_start_pct = g.x_start_pct
        x_end_pct = g.x_end_pct
        source_label = f"B-Scan #{slice_idx + 1}"
        mean_um = g.mean_um
        sd_um = g.sd_um
        median_um = g.median_um
        iqr_um = g.iqr_um
        min_um = g.min_um
        max_um = g.max_um
        valid_cols = g.valid_cols
        total_cols = g.total_cols
        valid_pct = g.valid_pct

    elif src_type == "sector":
        if selection.slice_idx is None or selection.sector_idx is None:
            return None
        slice_idx = int(selection.slice_idx)
        sector_idx = int(selection.sector_idx)
        if not (0 <= slice_idx < n_slices):
            return None
        sl = analysis.slices[slice_idx]
        if not (0 <= sector_idx < len(sl.sectors)):
            return None
        sec = sl.sectors[sector_idx]
        slice_indices = [slice_idx]
        n_slices_used = 1 if sec.valid_cols > 0 else 0
        x_start_px = sec.x_start_px
        x_end_px = sec.x_end_px
        x_start_pct = sec.x_start_pct
        x_end_pct = sec.x_end_pct
        source_label = f"Sector {sector_idx + 1}/{analysis.num_sectors} (Slice {slice_idx + 1})"
        mean_um = sec.mean_um
        sd_um = sec.sd_um
        median_um = sec.median_um
        iqr_um = sec.iqr_um
        min_um = sec.min_um
        max_um = sec.max_um
        valid_cols = sec.valid_cols
        total_cols = sec.total_cols
        valid_pct = sec.valid_pct

    elif src_type == "custom_roi":
        roi_id = str(selection.roi_id or "")
        matched_roi = next((r for r in analysis.custom_rois if r.roi_id == roi_id), None)
        if matched_roi is None or matched_roi.stats is None:
            return None
        st = matched_roi.stats
        s0, s1 = matched_roi.effective_slice_range(n_slices)
        slice_idx = s0
        if matched_roi.scope == "slice" or s0 == s1:
            slice_indices = [s0]
        else:
            inc_idx = [
                s
                for s in range(s0, s1 + 1)
                if analysis.slices[s].included_in_summary
                and s in matched_roi.slice_stats
                and matched_roi.slice_stats[s].valid_cols > 0
            ]
            if inc_idx:
                slice_indices = inc_idx
            else:
                slice_indices = [
                    s
                    for s in range(s0, s1 + 1)
                    if s in matched_roi.slice_stats and matched_roi.slice_stats[s].valid_cols > 0
                ]
        n_slices_used = matched_roi.n_slices_included
        x_start_px = st.x_start_px
        x_end_px = st.x_end_px
        x_start_pct = st.x_start_pct
        x_end_pct = st.x_end_pct
        source_label = f'ROI "{matched_roi.name}" ({matched_roi.slice_range_label(n_slices)})'
        mean_um = st.mean_um
        sd_um = st.sd_um
        median_um = st.median_um
        iqr_um = st.iqr_um
        min_um = st.min_um
        max_um = st.max_um
        valid_cols = st.valid_cols
        total_cols = st.total_cols
        valid_pct = st.valid_pct
    else:
        return None

    modified_slices_used = sorted(s for s in slice_indices if s in mod_set)
    seg_source = _derive_subset_segmentation_source(
        analysis.slices, slice_indices, modified_slices_used
    )
    primary_value_um = median_um if primary_metric == "median" else mean_um

    return SelectedMeasurement(
        source_type=src_type,
        primary_metric=primary_metric,
        slice_idx=slice_idx,
        sector_idx=sector_idx,
        roi_id=roi_id,
        source_label=source_label,
        timepoint_label=selection.timepoint_label.strip(),
        reason_tag=selection.reason_tag.strip(),
        note=selection.note.strip(),
        primary_value_um=primary_value_um,
        mean_um=mean_um,
        sd_um=sd_um,
        median_um=median_um,
        iqr_um=iqr_um,
        min_um=min_um,
        max_um=max_um,
        valid_cols=valid_cols,
        total_cols=total_cols,
        valid_pct=round(valid_pct, 2),
        x_start_px=x_start_px,
        x_end_px=x_end_px,
        x_start_pct=x_start_pct,
        x_end_pct=x_end_pct,
        slice_indices=slice_indices,
        n_slices_used=n_slices_used,
        scaley_um_px=analysis.scaley_um_px,
        segmentation_source=seg_source,
        modified_slices_used=modified_slices_used,
        operator_id=operator_id,
        selected_at_utc=selected_at_utc,
    )


def verify_selected_measurement(
    saved: SelectedMeasurement | None,
    recomputed: SelectedMeasurement | None,
    *,
    tolerance_um: float = 0.05,
) -> MeasurementVerification:
    """Compare a saved SelectedMeasurement snapshot against a live recomputed measurement."""
    if saved is None:
        return MeasurementVerification(status="none", message="")

    if recomputed is None:
        return MeasurementVerification(
            status="missing_source",
            saved_value_um=saved.primary_value_um,
            recomputed_value_um=float("nan"),
            delta_um=float("nan"),
            message=(
                f"Saved measurement target ({saved.source_label or saved.source_type}) "
                "could not be reconstructed from the loaded series."
            ),
        )

    s_val = saved.primary_value_um
    r_val = recomputed.primary_value_um
    s_nan = s_val is None or math.isnan(s_val)
    r_nan = r_val is None or math.isnan(r_val)

    if s_nan and r_nan:
        return MeasurementVerification(
            status="verified",
            saved_value_um=float("nan"),
            recomputed_value_um=float("nan"),
            delta_um=0.0,
            message="Verified: both saved and recomputed measurements have no finite thickness values.",
        )

    if s_nan or r_nan:
        return MeasurementVerification(
            status="mismatch",
            saved_value_um=float("nan") if s_nan else float(s_val),
            recomputed_value_um=float("nan") if r_nan else float(r_val),
            delta_um=float("nan"),
            message="Mismatch: one of saved or recomputed measurement values is missing/NaN.",
        )

    delta = abs(float(r_val) - float(s_val))
    if delta <= tolerance_um:
        return MeasurementVerification(
            status="verified",
            saved_value_um=float(s_val),
            recomputed_value_um=float(r_val),
            delta_um=round(delta, 4),
            message=f"Verified: {r_val:.1f} µm matches saved decision (Δ {delta:.2f} µm).",
        )

    return MeasurementVerification(
        status="mismatch",
        saved_value_um=float(s_val),
        recomputed_value_um=float(r_val),
        delta_um=round(delta, 4),
        message=(
            f"Mismatch: saved {s_val:.1f} µm vs live {r_val:.1f} µm "
            f"(Δ {delta:.2f} µm > {tolerance_um:.2f} µm)."
        ),
    )


def analyze_volume(
    series: OCTSeriesData,
    num_sectors: int = 5,
    thresholds: QualityThresholds | None = None,
    custom_rois: list[CustomROI] | None = None,
    selected_measurement: SelectedMeasurement | None = None,
) -> VolumeAnalysis:
    """Run complete slice-by-slice, sector, custom-ROI, and volume-level thickness analysis."""
    cfg = thresholds or QualityThresholds()
    scaley_um = series.scaley_um
    slice_results: list[SliceAnalysis] = []

    for s_idx, img in enumerate(series.slices):
        height, width = img.shape[:2]
        ilm = series.contours.ilm[s_idx] if s_idx < len(series.contours.ilm) else None
        bm = series.contours.bm[s_idx] if s_idx < len(series.contours.bm) else None

        profile, inv_count = compute_thickness_profile(ilm, bm, width, scaley_um)
        global_stats = compute_region_stats(profile, 0, width, label="Full B-Scan")
        sectors = compute_sectors(profile, num_sectors)
        qflag, qreason = evaluate_slice_quality(global_stats, inv_count, cfg)

        if qflag == "OK":
            included = True
        elif qflag == "UNSEGMENTED":
            included = False
        else:
            included = not cfg.exclude_flagged_from_summary

        slice_results.append(
            SliceAnalysis(
                slice_idx=s_idx,
                width_px=width,
                height_px=height,
                thickness_um=profile,
                global_stats=global_stats,
                sectors=sectors,
                quality_flag=qflag,
                quality_reason=qreason,
                included_in_summary=included,
                segmentation_source=series.contours.slice_provenance(s_idx),
            )
        )

    # Recompute stats for all user-pinned custom ROIs (single-slice, range, or full volume)
    evaluated_rois: list[CustomROI] = []
    for roi in custom_rois or []:
        ev = _evaluate_custom_roi(roi, slice_results)
        if ev is not None:
            evaluated_rois.append(ev)

    # Volume-level aggregates across included slices
    included_slices = [s for s in slice_results if s.included_in_summary and s.global_stats.valid_cols > 0]
    valid_slices = sum(1 for s in slice_results if s.quality_flag == "OK")
    flagged_slices = sum(1 for s in slice_results if s.quality_flag != "OK")

    if included_slices:
        slice_means = np.array([s.global_stats.mean_um for s in included_slices], dtype=np.float64)
        all_valid_cols = np.concatenate(
            [s.thickness_um[~np.isnan(s.thickness_um)] for s in included_slices]
        )
        vol_mean = float(np.nanmean(slice_means))
        vol_sd = float(np.nanstd(slice_means, ddof=0))
        vol_median = float(np.median(all_valid_cols))
        vol_min = float(np.min(all_valid_cols))
        vol_max = float(np.max(all_valid_cols))
    else:
        vol_mean = vol_sd = vol_median = vol_min = vol_max = float("nan")

    sector_means: list[float] = []
    sector_sds: list[float] = []
    for sec_idx in range(num_sectors):
        vals = [
            s.sectors[sec_idx].mean_um
            for s in included_slices
            if sec_idx < len(s.sectors) and not np.isnan(s.sectors[sec_idx].mean_um)
        ]
        if vals:
            sector_means.append(float(np.mean(vals)))
            sector_sds.append(float(np.std(vals, ddof=0)))
        else:
            sector_means.append(float("nan"))
            sector_sds.append(float("nan"))

    result = VolumeAnalysis(
        patient=series.patient,
        summary=series.summary,
        scaley_um_px=scaley_um,
        num_sectors=num_sectors,
        thresholds=cfg,
        slices=slice_results,
        custom_rois=evaluated_rois,
        mean_um=vol_mean,
        sd_um=vol_sd,
        median_um=vol_median,
        min_um=vol_min,
        max_um=vol_max,
        valid_slices=valid_slices,
        flagged_slices=flagged_slices,
        included_slices=len(included_slices),
        sector_means_um=sector_means,
        sector_sds_um=sector_sds,
        segmentation_source=series.contours.source,
        modified_slices=sorted(int(s) for s in series.contours.modified_slices),
        operator_id=series.contours.operator_id,
    )
    if selected_measurement is not None:
        result.selected_measurement = resolve_selected_measurement(result, selected_measurement)
    return result


def compute_series_quick_thickness(
    edb_data: EDBStudyData | None,
    summary: SeriesSummary,
    thresholds: QualityThresholds | None = None,
) -> tuple[float, float, float, int]:
    """Compute volume (mean_um, sd_um, median_um, valid_slices) straight from .edb contours.

    Runs in milliseconds without loading .sdb B-scan pixel arrays, matching `analyze_volume` 1:1.
    """
    cfg = thresholds or QualityThresholds()
    n_slices = summary.num_slices
    if edb_data is None or n_slices <= 0:
        return float("nan"), float("nan"), float("nan"), 0

    contour_map = edb_data.contours.get(summary.volume_key)
    if not contour_map:
        return float("nan"), float("nan"), float("nan"), 0

    cset = build_contour_set_from_dict(contour_map, n_slices)
    if not cset.has_valid_retinal_bounds():
        return float("nan"), float("nan"), float("nan"), 0

    scaley_um = (summary.scaley_mm or 0.0038716697599738836) * 1000.0
    slice_means: list[float] = []
    valid_col_chunks: list[np.ndarray] = []
    valid_slices = 0

    for s_idx in range(n_slices):
        ilm = cset.ilm[s_idx]
        bm = cset.bm[s_idx]
        width_px = summary.width
        if width_px <= 0:
            if ilm is not None:
                width_px = len(ilm)
            elif bm is not None:
                width_px = len(bm)
        if width_px <= 0:
            continue

        profile, inv_count = compute_thickness_profile(ilm, bm, width_px, scaley_um)
        gstats = compute_region_stats(profile, 0, width_px, label="Full B-Scan")
        qflag, _ = evaluate_slice_quality(gstats, inv_count, cfg)

        if qflag == "OK":
            valid_slices += 1
            included = True
        elif qflag == "UNSEGMENTED":
            included = False
        else:
            included = not cfg.exclude_flagged_from_summary

        if included and gstats.valid_cols > 0:
            slice_means.append(gstats.mean_um)
            valid_col_chunks.append(profile[~np.isnan(profile)])

    if not slice_means:
        return float("nan"), float("nan"), float("nan"), valid_slices

    means_arr = np.asarray(slice_means, dtype=np.float64)
    all_cols = np.concatenate(valid_col_chunks)
    return (
        float(np.nanmean(means_arr)),
        float(np.nanstd(means_arr, ddof=0)),
        float(np.median(all_cols)),
        valid_slices,
    )


def build_longitudinal_timeline(
    summaries: list[SeriesSummary],
    edb_cache: dict,
    thresholds: QualityThresholds | None = None,
) -> list[LongitudinalPoint]:
    """Build chronological multi-day thickness trajectory for one HEYEX animal from .edb metadata."""
    cfg = thresholds or QualityThresholds()
    oct_with_dates = [s for s in summaries if s.has_oct and s.acquisition_date is not None]
    if not oct_with_dates:
        return []

    oct_with_dates.sort(key=lambda s: (s.acquisition_date, s.laterality, s.series_id or 0))
    first_dt = oct_with_dates[0].acquisition_date

    points: list[LongitudinalPoint] = []
    for sm in oct_with_dates:
        edata = edb_cache.get(sm.edb_path) if (edb_cache and sm.edb_path is not None) else None
        mean_um, sd_um, med_um, valid_sl = compute_series_quick_thickness(edata, sm, cfg)
        assert sm.acquisition_date is not None and first_dt is not None
        day_offset = (sm.acquisition_date - first_dt).total_seconds() / 86400.0
        points.append(
            LongitudinalPoint(
                volume_key=sm.volume_key,
                source_label=sm.source_label,
                laterality=sm.laterality,
                exam_date=sm.acquisition_date,
                day_offset=round(day_offset, 2),
                mean_um=mean_um,
                sd_um=sd_um,
                median_um=med_um,
                valid_slices=valid_sl,
                total_slices=sm.num_slices,
                has_contours=sm.has_contours,
                summary=sm,
            )
        )
    return points


def build_longitudinal_timeline_from_series(
    series_list: list[OCTSeriesData],
    thresholds: QualityThresholds | None = None,
) -> list[LongitudinalPoint]:
    """Build chronological trajectory from loaded standalone .e2e volumes sharing the same animal."""
    cfg = thresholds or QualityThresholds()
    dated = [sd for sd in series_list if sd.summary.acquisition_date is not None]
    if not dated:
        return []

    dated.sort(key=lambda sd: (sd.summary.acquisition_date, sd.summary.laterality, sd.summary.volume_key))
    first_dt = dated[0].summary.acquisition_date

    points: list[LongitudinalPoint] = []
    for sd in dated:
        an = analyze_volume(sd, num_sectors=3, thresholds=cfg)
        sm = sd.summary
        assert sm.acquisition_date is not None and first_dt is not None
        day_offset = (sm.acquisition_date - first_dt).total_seconds() / 86400.0
        points.append(
            LongitudinalPoint(
                volume_key=sm.volume_key,
                source_label=sm.source_label,
                laterality=sm.laterality,
                exam_date=sm.acquisition_date,
                day_offset=round(day_offset, 2),
                mean_um=an.mean_um,
                sd_um=an.sd_um,
                median_um=an.median_um,
                valid_slices=an.valid_slices,
                total_slices=sd.num_slices,
                has_contours=sm.has_contours,
                summary=sm,
            )
        )
    return points


def has_multiple_days(points: list[LongitudinalPoint]) -> bool:
    """Return True when the timeline spans at least two distinct calendar days."""
    return len({p.exam_date.date() for p in points}) >= 2

