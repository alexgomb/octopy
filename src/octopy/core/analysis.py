"""Pure NumPy retinal thickness analysis engine (axial µm, N sectors, sliding windows, ROIs, quality flags)."""

from __future__ import annotations

import numpy as np

from octopy.core.heyex_binary import EDBStudyData, build_contour_set_from_dict
from octopy.core.models import (
    CustomROI,
    LongitudinalPoint,
    OCTSeriesData,
    QualityThresholds,
    RegionStats,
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


def analyze_volume(
    series: OCTSeriesData,
    num_sectors: int = 5,
    thresholds: QualityThresholds | None = None,
    custom_rois: list[CustomROI] | None = None,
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

    return VolumeAnalysis(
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

