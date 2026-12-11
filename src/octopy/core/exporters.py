"""Image (PNG/TIFF/Fundus), clean tabular CSV, formatted Excel (.xlsx), and Batch exporters."""

from __future__ import annotations

import csv
import math
import os
import re
from collections.abc import Callable, Iterable
from pathlib import Path

import cv2
import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from PIL import Image

from octopy.core.analysis import analyze_volume
from octopy.core.e2e_reader import load_e2e_file
from octopy.core.models import (
    LongitudinalPoint,
    OCTSeriesData,
    PatientMetadata,
    QualityThresholds,
    VolumeAnalysis,
)
from octopy.core.nas_index import (
    list_patient_series,
    load_series_from_summary,
    scan_patients_directory,
)
from octopy.core.safety import ReadOnlySafetyError, validate_output_path_outside_sources

__all__ = [
    "ReadOnlySafetyError",
    "validate_output_path_outside_sources",
    "sanitize_filename",
    "normalize_slice_uint8",
    "apply_scale",
    "draw_scale_bar",
    "draw_contours_on_slice",
    "export_volume_images",
    "build_summary_table",
    "build_slices_sectors_table",
    "build_custom_rois_table",
    "build_custom_rois_by_slice_table",
    "build_selected_measurement_table",
    "export_measurements_csv",
    "export_measurements_xlsx",
    "export_longitudinal_csv",
    "process_batch",
]


def _collect_protected_roots_from_series(
    series: OCTSeriesData, extra: Iterable[str | Path | None] = ()
) -> list[Path]:
    roots: list[Path] = [Path(r) for r in extra if r is not None and str(r).strip()]
    if series.source_file_path is not None:
        roots.append(series.source_file_path)
    if series.summary.sdb_path is not None:
        roots.append(series.summary.sdb_path)
    if series.summary.edb_path is not None:
        roots.append(series.summary.edb_path)
    if series.patient.source_path:
        roots.append(Path(series.patient.source_path))
    return roots


def _collect_protected_roots_from_analyses(
    analyses: Iterable[VolumeAnalysis], extra: Iterable[str | Path | None] = ()
) -> list[Path]:
    roots: list[Path] = [Path(r) for r in extra if r is not None and str(r).strip()]
    for a in analyses:
        if a.summary.sdb_path is not None:
            roots.append(a.summary.sdb_path)
        if a.summary.edb_path is not None:
            roots.append(a.summary.edb_path)
        if a.patient.source_path:
            roots.append(Path(a.patient.source_path))
    return roots


def sanitize_filename(name: str) -> str:
    """Return a cross-platform safe filename stem (Windows, macOS, Linux)."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    cleaned = re.sub(r"[\s_]+", "_", cleaned).strip("._")
    return cleaned or "oct_export"


def _fmt_num(val: float, decimals: int = 2) -> str:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return ""
    return f"{val:.{decimals}f}"


def _excel_num(val: float) -> float | None:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return None
    return round(float(val), 2)


# ---------------------------------------------------------------------------
# Image rendering & scaling (preserved & enhanced from OCToPy v1)
# ---------------------------------------------------------------------------


def normalize_slice_uint8(img_data: np.ndarray) -> np.ndarray:
    """Normalize a raw OCT B-scan or Fundus slice to uint8 [0, 255]."""
    arr = np.asarray(img_data)
    if arr.size == 0:
        return arr.astype(np.uint8)
    max_val = float(np.nanmax(arr))
    if max_val <= 0:
        return np.zeros(arr.shape, dtype=np.uint8)
    if max_val <= 1.0:
        return np.clip(arr * 255.0, 0, 255).astype(np.uint8)
    if max_val > 255.0:
        return np.clip(arr / max_val * 255.0, 0, 255).astype(np.uint8)
    return np.clip(arr, 0, 255).astype(np.uint8)


def apply_scale(img_data: np.ndarray, pixel_spacing: list[float] | None) -> np.ndarray:
    """Stretch image width by `spacing_x / spacing_z` for true anatomical aspect ratio."""
    if pixel_spacing is None or len(pixel_spacing) < 2:
        return img_data
    spacing_x, spacing_z = float(pixel_spacing[0]), float(pixel_spacing[1])
    if spacing_x <= 0 or spacing_z <= 0:
        return img_data
    scale_width = spacing_x / spacing_z
    if abs(scale_width - 1.0) < 0.01:
        return img_data
    height, width = img_data.shape[:2]
    new_width = max(1, int(round(width * scale_width)))
    return cv2.resize(img_data, (new_width, height), interpolation=cv2.INTER_LINEAR)


def draw_scale_bar(img_data: np.ndarray, pixel_spacing: list[float] | None) -> np.ndarray:
    """Draw a calibrated physical scale bar (1 mm / 500 µm / 200 µm / 100 µm) in bottom-left."""
    if pixel_spacing is None or len(pixel_spacing) < 2:
        return img_data
    spacing_z = float(pixel_spacing[1])
    if spacing_z <= 0:
        return img_data

    h, w = img_data.shape[:2]
    img_physical_width_mm = w * spacing_z
    if img_physical_width_mm > 5.0:
        bar_length_mm, text = 1.0, "1 mm"
    elif img_physical_width_mm > 2.0:
        bar_length_mm, text = 0.5, "500 um"
    elif img_physical_width_mm > 0.5:
        bar_length_mm, text = 0.2, "200 um"
    else:
        bar_length_mm, text = 0.1, "100 um"

    bar_pixels = int(round(bar_length_mm / spacing_z))
    if bar_pixels <= 0:
        return img_data

    if len(img_data.shape) == 2:
        img_color = cv2.cvtColor(img_data, cv2.COLOR_GRAY2RGB)
    else:
        img_color = img_data.copy()

    margin_x = max(10, int(w * 0.02))
    margin_y = max(10, int(h * 0.05))
    start_point = (margin_x, h - margin_y)
    end_point = (margin_x + bar_pixels, h - margin_y)
    color = (255, 255, 255)
    thickness = max(2, int(h * 0.005))

    cv2.line(img_color, start_point, end_point, color, thickness)
    cv2.line(
        img_color,
        (start_point[0], start_point[1] - thickness * 2),
        (start_point[0], start_point[1] + thickness * 2),
        color,
        thickness,
    )
    cv2.line(
        img_color,
        (end_point[0], end_point[1] - thickness * 2),
        (end_point[0], end_point[1] + thickness * 2),
        color,
        thickness,
    )

    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = max(0.4, h * 0.001)
    text_thickness = max(1, int(h * 0.002))
    text_size, _ = cv2.getTextSize(text, font, font_scale, text_thickness)
    text_x = start_point[0] + max(0, (bar_pixels - text_size[0]) // 2)
    text_y = start_point[1] - thickness * 3 - 2

    cv2.putText(img_color, text, (text_x + 1, text_y + 1), font, font_scale, (0, 0, 0), text_thickness)
    cv2.putText(img_color, text, (text_x, text_y), font, font_scale, color, text_thickness)
    return img_color


def draw_contours_on_slice(
    img_rgb: np.ndarray,
    ilm: np.ndarray | None,
    bm: np.ndarray | None,
    orig_width: int,
) -> np.ndarray:
    """Draw ILM (emerald) and BM (coral-red) curves on an RGB image (supports scaled widths)."""
    out = img_rgb.copy()
    h, w = out.shape[:2]
    scale_x = (w / orig_width) if orig_width > 0 else 1.0

    for arr, color in ((ilm, (16, 220, 120)), (bm, (240, 68, 68))):
        if arr is None:
            continue
        pts: list[tuple[int, int]] = []
        for x_orig, y_val in enumerate(arr):
            if np.isnan(y_val):
                if len(pts) >= 2:
                    cv2.polylines(out, [np.array(pts, dtype=np.int32)], False, color, 2, cv2.LINE_AA)
                pts = []
            else:
                px = int(round(x_orig * scale_x))
                py = int(round(float(y_val)))
                if 0 <= px < w and 0 <= py < h:
                    pts.append((px, py))
        if len(pts) >= 2:
            cv2.polylines(out, [np.array(pts, dtype=np.int32)], False, color, 2, cv2.LINE_AA)
    return out


def export_volume_images(
    series: OCTSeriesData,
    output_dir: str | Path,
    file_prefix: str,
    formats: list[str] | set[str],
    draw_contours: bool = False,
    apply_anatomical_scale: bool = True,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> list[Path]:
    """Export B-scans (PNG slices and/or multi-page TIFF) and optional Fundus PNG."""
    protected = _collect_protected_roots_from_series(series, forbidden_roots)
    out_dir = validate_output_path_outside_sources(
        output_dir, forbidden_roots=protected, target_is_dir=True
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_prefix = sanitize_filename(file_prefix)
    created: list[Path] = []
    fmts = {f.lower() for f in formats}

    def _prepare_slice(i: int, slice_data: np.ndarray) -> np.ndarray:
        orig_w = slice_data.shape[1]
        norm = normalize_slice_uint8(slice_data)
        if apply_anatomical_scale:
            norm = apply_scale(norm, series.pixel_spacing)
            norm = draw_scale_bar(norm, series.pixel_spacing)
        if draw_contours:
            rgb = cv2.cvtColor(norm, cv2.COLOR_GRAY2RGB) if norm.ndim == 2 else norm
            ilm = series.contours.ilm[i] if i < len(series.contours.ilm) else None
            bm = series.contours.bm[i] if i < len(series.contours.bm) else None
            norm = draw_contours_on_slice(rgb, ilm, bm, orig_width=orig_w)
        return norm

    if "png" in fmts:
        png_dir = out_dir / f"{safe_prefix}_png"
        png_dir.mkdir(parents=True, exist_ok=True)
        for i, slice_data in enumerate(series.slices):
            rendered = _prepare_slice(i, slice_data)
            target = png_dir / f"{safe_prefix}_slice_{i:03d}.png"
            Image.fromarray(rendered).save(target)
            created.append(target)

    if "tiff" in fmts:
        images = [Image.fromarray(_prepare_slice(i, s)) for i, s in enumerate(series.slices)]
        if images:
            tiff_path = out_dir / f"{safe_prefix}.tiff"
            images[0].save(
                tiff_path,
                save_all=True,
                append_images=images[1:],
                compression="tiff_deflate",
            )
            created.append(tiff_path)

    if "fundus" in fmts and series.fundus_image is not None:
        fundus_norm = normalize_slice_uint8(series.fundus_image)
        if series.fundus_spacing:
            fundus_norm = draw_scale_bar(fundus_norm, series.fundus_spacing)
        fundus_path = out_dir / f"{safe_prefix}_fundus.png"
        Image.fromarray(fundus_norm).save(fundus_path)
        created.append(fundus_path)

    return created


# ---------------------------------------------------------------------------
# Tabular CSV & Formatted Multi-Sheet Excel (.xlsx) Exporters
# ---------------------------------------------------------------------------


def _metadata_prefix_headers() -> list[str]:
    return [
        "patient_name",
        "patient_id",
        "pat_folder",
        "sex",
        "dob",
        "source_type",
        "source_file",
        "volume_id",
        "laterality",
        "acquisition_date",
        "scaley_um_px",
    ]


def _metadata_prefix_values(analysis: VolumeAnalysis) -> list:
    p = analysis.patient
    s = analysis.summary
    return [
        p.display_name,
        p.patient_id,
        p.pat_folder,
        p.sex,
        p.dob_str,
        p.source_type,
        s.source_label or Path(p.source_path).name,
        s.volume_key,
        s.laterality,
        s.acquisition_date_str,
        round(analysis.scaley_um_px, 4),
    ]


def build_summary_table(analyses: list[VolumeAnalysis]) -> tuple[list[str], list[list]]:
    max_sectors = max((a.num_sectors for a in analyses), default=5)
    headers = _metadata_prefix_headers() + [
        "num_slices",
        "width_px",
        "height_px",
        "valid_slices",
        "flagged_slices",
        "included_slices",
        "exclude_flagged",
        "segmentation_source",
        "modified_slices_count",
        "modified_slices",
        "operator_id",
        "volume_mean_um",
        "volume_sd_um",
        "volume_median_um",
        "volume_min_um",
        "volume_max_um",
    ]
    for k in range(1, max_sectors + 1):
        headers.extend([f"sector_{k}_mean_um", f"sector_{k}_sd_um"])
    headers.extend(
        [
            "selected_timepoint",
            "selected_source_type",
            "selected_source_label",
            "selected_primary_metric",
            "selected_value_um",
            "selected_sd_um",
            "selected_median_um",
            "selected_iqr_um",
            "selected_segmentation_source",
            "selected_reason_tag",
            "selected_note",
        ]
    )

    rows: list[list] = []
    for a in analyses:
        mod_str = ",".join(str(s + 1) for s in sorted(a.modified_slices))
        row = _metadata_prefix_values(a) + [
            len(a.slices),
            a.summary.width,
            a.summary.height,
            a.valid_slices,
            a.flagged_slices,
            a.included_slices,
            "Yes" if a.thresholds.exclude_flagged_from_summary else "No",
            a.segmentation_source,
            len(a.modified_slices),
            mod_str,
            a.operator_id,
            _excel_num(a.mean_um),
            _excel_num(a.sd_um),
            _excel_num(a.median_um),
            _excel_num(a.min_um),
            _excel_num(a.max_um),
        ]
        for k in range(max_sectors):
            if k < len(a.sector_means_um):
                row.extend([_excel_num(a.sector_means_um[k]), _excel_num(a.sector_sds_um[k])])
            else:
                row.extend([None, None])
        sel = a.selected_measurement
        if sel is not None:
            row.extend(
                [
                    sel.timepoint_label,
                    sel.source_type,
                    sel.source_label,
                    sel.primary_metric,
                    _excel_num(sel.primary_value_um),
                    _excel_num(sel.sd_um),
                    _excel_num(sel.median_um),
                    _excel_num(sel.iqr_um),
                    sel.segmentation_source,
                    sel.reason_tag,
                    sel.note,
                ]
            )
        else:
            row.extend(["", "", "", "", None, None, None, None, "", "", ""])
        rows.append(row)
    return headers, rows


def build_slices_sectors_table(analyses: list[VolumeAnalysis]) -> tuple[list[str], list[list]]:
    max_sectors = max((a.num_sectors for a in analyses), default=5)
    headers = _metadata_prefix_headers() + [
        "slice_idx",
        "width_px",
        "height_px",
        "mean_um",
        "sd_um",
        "median_um",
        "min_um",
        "max_um",
        "valid_cols",
        "valid_pct",
        "quality_flag",
        "quality_reason",
        "included_in_summary",
        "slice_segmentation_source",
    ]
    for k in range(1, max_sectors + 1):
        headers.extend(
            [f"sector_{k}_mean_um", f"sector_{k}_sd_um", f"sector_{k}_median_um"]
        )

    rows: list[list] = []
    for a in analyses:
        prefix = _metadata_prefix_values(a)
        for sl in a.slices:
            g = sl.global_stats
            row = prefix + [
                sl.slice_idx,
                sl.width_px,
                sl.height_px,
                _excel_num(g.mean_um),
                _excel_num(g.sd_um),
                _excel_num(g.median_um),
                _excel_num(g.min_um),
                _excel_num(g.max_um),
                g.valid_cols,
                round(g.valid_pct, 2),
                sl.quality_flag,
                sl.quality_reason,
                "Yes" if sl.included_in_summary else "No",
                sl.segmentation_source,
            ]
            for k in range(max_sectors):
                if k < len(sl.sectors):
                    sec = sl.sectors[k]
                    row.extend(
                        [
                            _excel_num(sec.mean_um),
                            _excel_num(sec.sd_um),
                            _excel_num(sec.median_um),
                        ]
                    )
                else:
                    row.extend([None, None, None])
            rows.append(row)
    return headers, rows


def build_custom_rois_table(analyses: list[VolumeAnalysis]) -> tuple[list[str], list[list]]:
    """Build logical Custom ROIs summary table plus a final TOTAL aggregate row across all ROIs."""
    headers = _metadata_prefix_headers() + [
        "row_type",
        "roi_id",
        "roi_name",
        "roi_scope",
        "slice_idx",
        "slice_range",
        "n_slices_total",
        "n_slices_included",
        "n_slices_flagged",
        "x_start_px",
        "x_end_px",
        "x_start_pct",
        "x_end_pct",
        "mean_um",
        "sd_um",
        "median_um",
        "iqr_um",
        "min_um",
        "max_um",
        "valid_cols",
        "valid_pct",
        "segmentation_source",
        "operator_id",
    ]
    rows: list[list] = []
    collected_means: list[float] = []
    collected_sds: list[float] = []
    collected_medians: list[float] = []
    collected_iqrs: list[float] = []
    collected_mins: list[float] = []
    collected_maxes: list[float] = []
    total_valid_cols = 0
    total_all_cols = 0
    total_slices_all = 0
    total_slices_inc = 0
    total_slices_flg = 0
    last_analysis: VolumeAnalysis | None = None

    for a in analyses:
        prefix = _metadata_prefix_values(a)
        n_vol = len(a.slices)
        for roi in a.custom_rois:
            st = roi.stats
            if st is None:
                continue
            last_analysis = a
            rows.append(
                prefix
                + [
                    "ROI",
                    roi.roi_id,
                    roi.name,
                    roi.scope,
                    roi.slice_idx,
                    roi.slice_range_label(n_vol),
                    roi.n_slices_total,
                    roi.n_slices_included,
                    roi.n_slices_flagged,
                    st.x_start_px,
                    st.x_end_px,
                    st.x_start_pct,
                    st.x_end_pct,
                    _excel_num(st.mean_um),
                    _excel_num(st.sd_um),
                    _excel_num(st.median_um),
                    _excel_num(st.iqr_um),
                    _excel_num(st.min_um),
                    _excel_num(st.max_um),
                    st.valid_cols,
                    round(st.valid_pct, 2),
                    a.segmentation_source,
                    a.operator_id,
                ]
            )
            total_slices_all += roi.n_slices_total
            total_slices_inc += roi.n_slices_included
            total_slices_flg += roi.n_slices_flagged
            total_valid_cols += st.valid_cols
            total_all_cols += st.total_cols
            if not math.isnan(st.mean_um):
                collected_means.append(st.mean_um)
            if not math.isnan(st.sd_um):
                collected_sds.append(st.sd_um)
            if not math.isnan(st.median_um):
                collected_medians.append(st.median_um)
            if not math.isnan(st.iqr_um):
                collected_iqrs.append(st.iqr_um)
            if not math.isnan(st.min_um):
                collected_mins.append(st.min_um)
            if not math.isnan(st.max_um):
                collected_maxes.append(st.max_um)

    # Append pooled TOTAL summary row across all exported ROIs
    if rows:
        n_rois = len(rows)
        tot_mean = float(np.mean(collected_means)) if collected_means else float("nan")
        if len(collected_means) >= 2:
            tot_sd = float(np.std(collected_means, ddof=0))
        elif collected_sds:
            tot_sd = float(collected_sds[0])
        else:
            tot_sd = float("nan")
        tot_median = float(np.median(collected_medians)) if collected_medians else float("nan")
        tot_iqr = float(np.mean(collected_iqrs)) if collected_iqrs else float("nan")
        tot_min = float(np.min(collected_mins)) if collected_mins else float("nan")
        tot_max = float(np.max(collected_maxes)) if collected_maxes else float("nan")
        tot_cov = (100.0 * total_valid_cols / total_all_cols) if total_all_cols > 0 else 0.0

        meta_prefix = (
            _metadata_prefix_values(last_analysis)
            if (len(analyses) == 1 and last_analysis is not None)
            else ["TOTAL"] + [""] * (len(_metadata_prefix_headers()) - 1)
        )
        rows.append(
            meta_prefix
            + [
                "TOTAL",
                "TOTAL",
                f"TOTAL ({n_rois} ROI{'s' if n_rois != 1 else ''})",
                "all_rois",
                None,
                f"{n_rois} ROI(s)",
                total_slices_all,
                total_slices_inc,
                total_slices_flg,
                None,
                None,
                None,
                None,
                _excel_num(tot_mean),
                _excel_num(tot_sd),
                _excel_num(tot_median),
                _excel_num(tot_iqr),
                _excel_num(tot_min),
                _excel_num(tot_max),
                total_valid_cols,
                round(tot_cov, 2),
                last_analysis.segmentation_source if (len(analyses) == 1 and last_analysis) else "",
                last_analysis.operator_id if (len(analyses) == 1 and last_analysis) else "",
            ]
        )

    return headers, rows


def build_custom_rois_by_slice_table(analyses: list[VolumeAnalysis]) -> tuple[list[str], list[list]]:
    """Build slice-by-slice breakdown table for every pinned ROI (single, range, or volumetric)."""
    headers = _metadata_prefix_headers() + [
        "roi_id",
        "roi_name",
        "roi_scope",
        "slice_idx",
        "quality_flag",
        "included_in_roi_summary",
        "x_start_px",
        "x_end_px",
        "x_start_pct",
        "x_end_pct",
        "mean_um",
        "sd_um",
        "median_um",
        "iqr_um",
        "min_um",
        "max_um",
        "valid_cols",
        "valid_pct",
        "slice_segmentation_source",
    ]
    rows: list[list] = []
    for a in analyses:
        prefix = _metadata_prefix_values(a)
        for roi in a.custom_rois:
            if not roi.slice_stats:
                continue
            for s_idx in sorted(roi.slice_stats.keys()):
                st = roi.slice_stats[s_idx]
                sl = a.slices[s_idx] if 0 <= s_idx < len(a.slices) else None
                qflag = sl.quality_flag if sl is not None else ""
                inc = "Yes" if (sl is not None and sl.included_in_summary) else "No"
                seg_src = sl.segmentation_source if sl is not None else a.segmentation_source
                rows.append(
                    prefix
                    + [
                        roi.roi_id,
                        roi.name,
                        roi.scope,
                        s_idx,
                        qflag,
                        inc,
                        st.x_start_px,
                        st.x_end_px,
                        st.x_start_pct,
                        st.x_end_pct,
                        _excel_num(st.mean_um),
                        _excel_num(st.sd_um),
                        _excel_num(st.median_um),
                        _excel_num(st.iqr_um),
                        _excel_num(st.min_um),
                        _excel_num(st.max_um),
                        st.valid_cols,
                        round(st.valid_pct, 2),
                        seg_src,
                    ]
                )
    return headers, rows


def build_selected_measurement_table(
    analyses: list[VolumeAnalysis],
) -> tuple[list[str], list[list]]:
    """Build dedicated auditable table for official SelectedMeasurement records."""
    headers = _metadata_prefix_headers() + [
        "timepoint_label",
        "source_type",
        "source_label",
        "primary_metric",
        "primary_value_um",
        "mean_um",
        "sd_um",
        "median_um",
        "iqr_um",
        "min_um",
        "max_um",
        "n_slices_used",
        "slice_indices_1based",
        "x_start_px",
        "x_end_px",
        "x_start_pct",
        "x_end_pct",
        "valid_cols",
        "valid_pct",
        "segmentation_source",
        "modified_slices_used_1based",
        "reason_tag",
        "note",
        "operator_id",
        "selected_at_utc",
    ]
    rows: list[list] = []
    for a in analyses:
        sel = a.selected_measurement
        if sel is None:
            continue
        rows.append(
            _metadata_prefix_values(a)
            + [
                sel.timepoint_label,
                sel.source_type,
                sel.source_label,
                sel.primary_metric,
                _excel_num(sel.primary_value_um),
                _excel_num(sel.mean_um),
                _excel_num(sel.sd_um),
                _excel_num(sel.median_um),
                _excel_num(sel.iqr_um),
                _excel_num(sel.min_um),
                _excel_num(sel.max_um),
                sel.n_slices_used,
                sel.slice_indices_1based_str,
                sel.x_start_px,
                sel.x_end_px,
                sel.x_start_pct,
                sel.x_end_pct,
                sel.valid_cols,
                round(sel.valid_pct, 2),
                sel.segmentation_source,
                sel.modified_slices_1based_str,
                sel.reason_tag,
                sel.note,
                sel.operator_id,
                sel.selected_at_utc,
            ]
        )
    return headers, rows


def _write_csv(path: Path, headers: list[str], rows: list[list]) -> Path:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])
    return path


def export_measurements_csv(
    analyses: VolumeAnalysis | list[VolumeAnalysis],
    output_dir: str | Path,
    file_prefix: str,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> list[Path]:
    """Export clean rectangular UTF-8-BOM CSV files (_summary, _slices_sectors, optional _custom_rois, _custom_rois_by_slice, and _selected_measurement)."""
    items = [analyses] if isinstance(analyses, VolumeAnalysis) else list(analyses)
    protected = _collect_protected_roots_from_analyses(items, forbidden_roots)
    out_dir = validate_output_path_outside_sources(
        output_dir, forbidden_roots=protected, target_is_dir=True
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = sanitize_filename(file_prefix)
    created: list[Path] = []

    sum_headers, sum_rows = build_summary_table(items)
    created.append(_write_csv(out_dir / f"{safe}_summary.csv", sum_headers, sum_rows))

    sl_headers, sl_rows = build_slices_sectors_table(items)
    created.append(_write_csv(out_dir / f"{safe}_slices_sectors.csv", sl_headers, sl_rows))

    roi_headers, roi_rows = build_custom_rois_table(items)
    if roi_rows:
        created.append(_write_csv(out_dir / f"{safe}_custom_rois.csv", roi_headers, roi_rows))

    roi_sl_headers, roi_sl_rows = build_custom_rois_by_slice_table(items)
    if roi_sl_rows:
        created.append(
            _write_csv(out_dir / f"{safe}_custom_rois_by_slice.csv", roi_sl_headers, roi_sl_rows)
        )

    sel_headers, sel_rows = build_selected_measurement_table(items)
    if sel_rows:
        created.append(
            _write_csv(out_dir / f"{safe}_selected_measurement.csv", sel_headers, sel_rows)
        )

    return created


def _populate_worksheet(ws, headers: list[str], rows: list[list]) -> None:
    header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=10)
    zebra_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    total_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    total_font = Font(bold=True, color="0F172A", size=10)
    total_border = Border(top=Side(style="medium", color="1E3A5F"))

    row_type_col = headers.index("row_type") if "row_type" in headers else -1

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, row in enumerate(rows, start=2):
        ws.append(row)
        is_total = row_type_col >= 0 and row_type_col < len(row) and row[row_type_col] == "TOTAL"
        if is_total:
            for c_idx in range(1, len(headers) + 1):
                c = ws.cell(row=r_idx, column=c_idx)
                c.fill = total_fill
                c.font = total_font
                c.border = total_border
        elif r_idx % 2 == 1:
            for c_idx in range(1, len(headers) + 1):
                ws.cell(row=r_idx, column=c_idx).fill = zebra_fill

    ws.freeze_panes = "A2"
    for col_idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for r_idx in range(2, min(len(rows) + 2, 200)):
            val = ws.cell(row=r_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 10), 34)


def export_measurements_xlsx(
    analyses: VolumeAnalysis | list[VolumeAnalysis],
    output_path: str | Path,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> Path:
    """Export a formatted multi-sheet Excel (.xlsx) workbook with Volume, Slice/Sector, ROI, and Selected Measurement tabs."""
    items = [analyses] if isinstance(analyses, VolumeAnalysis) else list(analyses)
    protected = _collect_protected_roots_from_analyses(items, forbidden_roots)
    target = validate_output_path_outside_sources(output_path, forbidden_roots=protected)
    target.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Volume_Summary"
    sum_h, sum_r = build_summary_table(items)
    _populate_worksheet(ws_sum, sum_h, sum_r)

    ws_sl = wb.create_sheet(title="Slices_and_Sectors")
    sl_h, sl_r = build_slices_sectors_table(items)
    _populate_worksheet(ws_sl, sl_h, sl_r)

    ws_roi = wb.create_sheet(title="Custom_ROIs")
    roi_h, roi_r = build_custom_rois_table(items)
    _populate_worksheet(ws_roi, roi_h, roi_r)

    roi_sl_h, roi_sl_r = build_custom_rois_by_slice_table(items)
    if roi_sl_r:
        ws_roi_sl = wb.create_sheet(title="Custom_ROIs_By_Slice")
        _populate_worksheet(ws_roi_sl, roi_sl_h, roi_sl_r)

    sel_h, sel_r = build_selected_measurement_table(items)
    if sel_r:
        ws_sel = wb.create_sheet(title="Selected_Measurement")
        _populate_worksheet(ws_sel, sel_h, sel_r)

    wb.save(target)
    return target


def export_longitudinal_csv(
    patient: PatientMetadata,
    points: list[LongitudinalPoint],
    output_path: str | Path,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> Path:
    """Export an animal's longitudinal multi-day thickness progression to a UTF-8-BOM CSV."""
    protected: list[Path] = [Path(r) for r in forbidden_roots if r is not None and str(r).strip()]
    if patient.source_path:
        protected.append(Path(patient.source_path))
    target = validate_output_path_outside_sources(output_path, forbidden_roots=protected)
    target.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        "patient_name",
        "patient_id",
        "pat_folder",
        "sex",
        "dob",
        "volume_id",
        "source_file",
        "laterality",
        "exam_date",
        "day_offset",
        "mean_um",
        "sd_um",
        "median_um",
        "valid_slices",
        "total_slices",
        "segmented",
    ]
    rows: list[list] = []
    for pt in points:
        rows.append(
            [
                patient.display_name,
                patient.patient_id,
                patient.pat_folder,
                patient.sex,
                patient.dob_str,
                pt.volume_key,
                pt.source_label,
                pt.laterality,
                pt.exam_date.strftime("%Y-%m-%d %H:%M"),
                round(pt.day_offset, 2),
                _excel_num(pt.mean_um),
                _excel_num(pt.sd_um),
                _excel_num(pt.median_um),
                pt.valid_slices,
                pt.total_slices,
                "Yes" if pt.has_contours else "No",
            ]
        )
    return _write_csv(target, headers, rows)


# ---------------------------------------------------------------------------
# Unified Batch Processor (.e2e folders OR HEYEX patients/ NAS folders)
# ---------------------------------------------------------------------------


def process_batch(
    input_dir: str | Path,
    output_dir: str | Path,
    formats: list[str] | set[str],
    source_mode: str = "auto",  # "auto" | "e2e" | "heyex_nas"
    num_sectors: int = 5,
    thresholds: QualityThresholds | None = None,
    draw_contours_on_images: bool = False,
    progress_callback: Callable[[int, int], None] | None = None,
    log_callback: Callable[[str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> list[VolumeAnalysis]:
    """Batch-process a folder of .e2e files or a read-only HEYEX patients/ folder."""
    src = Path(input_dir)
    protected = [src, *[Path(r) for r in forbidden_roots if r is not None and str(r).strip()]]
    dst = validate_output_path_outside_sources(
        output_dir, forbidden_roots=protected, target_is_dir=True
    )
    dst.mkdir(parents=True, exist_ok=True)
    fmts = {f.lower() for f in formats}
    img_fmts = fmts & {"png", "tiff", "fundus"}
    cfg = thresholds or QualityThresholds()

    def _log(msg: str) -> None:
        if log_callback:
            log_callback(msg)

    # Detect mode automatically when "auto"
    e2e_files = sorted(
        [Path(e.path) for e in os.scandir(src) if e.is_file() and e.name.lower().endswith(".e2e")],
        key=lambda p: p.name.lower(),
    )
    has_pat_dirs = any(
        e.is_dir() and e.name.lower().endswith(".pat") for e in os.scandir(src)
    )
    mode = source_mode
    if mode == "auto":
        mode = "heyex_nas" if (has_pat_dirs and not e2e_files) else "e2e"

    all_analyses: list[VolumeAnalysis] = []

    if mode == "heyex_nas":
        records = scan_patients_directory(src, cache=None)
        total = len(records)
        if total == 0:
            _log("No canonical *.pat folders found in the selected directory.")
            return []
        _log(f"Found {total} HEYEX patient folder(s) (read-only mode)...")

        for i, rec in enumerate(records, start=1):
            if cancel_check and cancel_check():
                _log("Batch processing cancelled by user.")
                break
            _log(f"\n[{i}/{total}] {rec.pat_folder} — {rec.patient.display_name}")
            summaries, edb_cache = list_patient_series(rec.pat_dir, rec.patient)
            oct_summaries = [s for s in summaries if s.has_oct]
            if not oct_summaries:
                _log("  No OCT series found (skipping).")
            for s in oct_summaries:
                if cancel_check and cancel_check():
                    break
                try:
                    series_data = load_series_from_summary(s, rec.patient, edb_cache=edb_cache)
                    if series_data is None:
                        continue
                    analysis = analyze_volume(series_data, num_sectors=num_sectors, thresholds=cfg)
                    all_analyses.append(analysis)
                    prefix = sanitize_filename(f"{rec.pat_folder}_{rec.patient.display_name}_{s.volume_key}")
                    sub_dir = dst / sanitize_filename(f"{rec.pat_folder}_{rec.patient.display_name}")
                    if img_fmts:
                        export_volume_images(
                            series_data,
                            sub_dir,
                            prefix,
                            img_fmts,
                            draw_contours=draw_contours_on_images,
                            forbidden_roots=protected,
                        )
                    if "csv" in fmts:
                        export_measurements_csv(analysis, sub_dir, prefix, forbidden_roots=protected)
                    _log(
                        f"  Series {s.volume_key} ({s.laterality or '-'}, {s.num_slices} slices): "
                        f"mean={_fmt_num(analysis.mean_um)} µm | valid={analysis.valid_slices}/{len(analysis.slices)}"
                    )
                except Exception as exc:
                    _log(f"  [ERROR] Series {s.volume_key}: {exc}")
            if progress_callback:
                progress_callback(i, total)
    else:
        total = len(e2e_files)
        if total == 0:
            _log("No .e2e files found in the source directory.")
            return []
        _log(f"Starting batch processing of {total} .e2e file(s)...")

        for i, fp in enumerate(e2e_files, start=1):
            if cancel_check and cancel_check():
                _log("Batch processing cancelled by user.")
                break
            _log(f"\n[{i}/{total}] {fp.name}")
            try:
                series_list = load_e2e_file(fp)
                if not series_list:
                    _log("  [WARNING] No recognizable OCT volumes found.")
                sub_dir = dst / sanitize_filename(fp.stem)
                for v_idx, series_data in enumerate(series_list):
                    analysis = analyze_volume(series_data, num_sectors=num_sectors, thresholds=cfg)
                    all_analyses.append(analysis)
                    prefix = sanitize_filename(f"{fp.stem}_vol_{v_idx}_{series_data.summary.laterality or 'U'}")
                    if img_fmts:
                        export_volume_images(
                            series_data,
                            sub_dir,
                            prefix,
                            img_fmts,
                            draw_contours=draw_contours_on_images,
                            forbidden_roots=protected,
                        )
                    if "csv" in fmts:
                        export_measurements_csv(analysis, sub_dir, prefix, forbidden_roots=protected)
                    _log(
                        f"  Vol {v_idx} ({series_data.summary.laterality or '-'}, {series_data.num_slices} slices): "
                        f"mean={_fmt_num(analysis.mean_um)} µm | valid={analysis.valid_slices}/{len(analysis.slices)}"
                    )
            except Exception as exc:
                _log(f"  [ERROR] {fp.name}: {exc}")
            if progress_callback:
                progress_callback(i, total)

    # Write consolidated multi-volume CSV and/or Excel workbook at root of destination
    if all_analyses:
        if "csv" in fmts:
            export_measurements_csv(all_analyses, dst, "batch_all_volumes", forbidden_roots=protected)
            _log("\nSaved consolidated batch CSVs (batch_all_volumes_*.csv).")
        if "xlsx" in fmts:
            xlsx_path = export_measurements_xlsx(
                all_analyses, dst / "batch_thickness_report.xlsx", forbidden_roots=protected
            )
            _log(f"Saved consolidated Excel workbook: {xlsx_path.name}")

    _log("\nBatch processing finished.")
    return all_analyses
