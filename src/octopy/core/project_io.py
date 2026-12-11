"""Open, FAIR external project & annotation format (.octopy.json) + read-only .e2e copy export.

Safety invariant:
    - Original .e2e / .sdb / .edb / .pdb files and HEYEX NAS folders are NEVER modified.
    - Every save/export target is strictly validated by ``validate_output_path_outside_sources``
      so annotations and backups are ALWAYS written outside the HEYEX NAS and source patient folder.
    - Stores source SHA-256 fingerprint + volume_key + provenance metadata (original HEYEX vs
      manual_corrected, modified_slices, UTC timestamp, optional operator_id) + volumetric ROIs
      + quality thresholds in a human-readable, self-contained JSON format.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from octopy import __version__
from octopy.core.analysis import resolve_selected_measurement, verify_selected_measurement
from octopy.core.models import (
    CustomROI,
    MeasurementVerification,
    OCTSeriesData,
    QualityThresholds,
    SelectedMeasurement,
    VolumeAnalysis,
)
from octopy.core.safety import validate_output_path_outside_sources

PROJECT_SCHEMA_VERSION = "3.1"
PROJECT_FILE_SUFFIX = ".octopy.json"


@dataclass
class OCTProjectData:
    """Deserialized representation of an open ``.octopy.json`` annotation/project file."""

    schema_version: str
    octopy_version: str
    saved_at_utc: str
    source_fingerprint: dict
    provenance: dict
    num_sectors: int = 5
    window_width_pct: int = 15
    thresholds: QualityThresholds = field(default_factory=QualityThresholds)
    custom_rois: list[CustomROI] = field(default_factory=list)
    edited_contours: dict[int, dict[str, np.ndarray | None]] = field(default_factory=dict)
    project_path: Path | None = None
    subject_metadata: dict = field(default_factory=dict)
    selected_measurement: SelectedMeasurement | None = None


def compute_file_sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute SHA-256 hex digest of a file strictly in binary read-only mode ('rb')."""
    p = Path(path)
    if not p.is_file():
        return ""
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def resolve_series_source_file(series: OCTSeriesData) -> Path | None:
    """Return the primary read-only source file (.e2e or .sdb) associated with *series*."""
    if series.source_file_path is not None and series.source_file_path.is_file():
        return series.source_file_path
    if series.summary.sdb_path is not None and series.summary.sdb_path.is_file():
        return series.summary.sdb_path
    if series.patient.source_path:
        cand = Path(series.patient.source_path)
        if cand.is_file():
            return cand
    return None


def build_source_fingerprint(series: OCTSeriesData) -> dict:
    """Build a traceable read-only source fingerprint for relinking an external .octopy.json."""
    src_file = resolve_series_source_file(series)
    sha = series.source_sha256
    if not sha and src_file is not None:
        try:
            sha = compute_file_sha256(src_file)
            series.source_sha256 = sha
        except OSError:
            sha = ""

    edb_sha = ""
    if series.summary.edb_path is not None and series.summary.edb_path.is_file():
        try:
            edb_sha = compute_file_sha256(series.summary.edb_path)
        except OSError:
            edb_sha = ""

    return {
        "volume_key": series.summary.volume_key,
        "source_type": series.patient.source_type,
        "source_filename": src_file.name if src_file is not None else series.summary.source_label,
        "source_path_hint": str(src_file) if src_file is not None else series.patient.source_path,
        "pat_folder": series.patient.pat_folder,
        "edb_filename": series.summary.edb_path.name if series.summary.edb_path else "",
        "edb_sha256": edb_sha,
        "laterality": series.summary.laterality,
        "num_slices": series.num_slices,
        "width": int(series.summary.width or (series.slices[0].shape[1] if series.slices else 0)),
        "height": int(series.summary.height or (series.slices[0].shape[0] if series.slices else 0)),
        "scaley_mm": float(series.scaley_mm),
        "acquisition_date": series.summary.acquisition_date_str,
        "sha256": sha,
    }


def build_subject_metadata(series: OCTSeriesData) -> dict:
    """Capture human-readable subject/exam metadata for offline Read-Only Audit inspection."""
    p = series.patient
    s = series.summary
    return {
        "display_name": p.display_name,
        "patient_id": p.patient_id,
        "pat_folder": p.pat_folder,
        "sex": p.sex,
        "dob": p.dob_str,
        "laterality": s.laterality,
        "acquisition_date": s.acquisition_date_str,
    }


def _safe_json_float(val: float | None, decimals: int = 3) -> float | None:
    if val is None:
        return None
    f = float(val)
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, decimals)


def _decode_json_float(raw: object) -> float:
    if raw is None:
        return float("nan")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float("nan")


def _encode_selected_measurement(sel: SelectedMeasurement | None) -> dict | None:
    if sel is None:
        return None
    return {
        "source_type": sel.source_type,
        "primary_metric": sel.primary_metric,
        "slice_idx": None if sel.slice_idx is None else int(sel.slice_idx),
        "sector_idx": None if sel.sector_idx is None else int(sel.sector_idx),
        "roi_id": str(sel.roi_id or ""),
        "source_label": str(sel.source_label or ""),
        "timepoint_label": str(sel.timepoint_label or ""),
        "reason_tag": str(sel.reason_tag or ""),
        "note": str(sel.note or ""),
        "snapshot": {
            "primary_value_um": _safe_json_float(sel.primary_value_um, 3),
            "mean_um": _safe_json_float(sel.mean_um, 3),
            "sd_um": _safe_json_float(sel.sd_um, 3),
            "median_um": _safe_json_float(sel.median_um, 3),
            "iqr_um": _safe_json_float(sel.iqr_um, 3),
            "min_um": _safe_json_float(sel.min_um, 3),
            "max_um": _safe_json_float(sel.max_um, 3),
            "valid_cols": int(sel.valid_cols),
            "total_cols": int(sel.total_cols),
            "valid_pct": _safe_json_float(sel.valid_pct, 2) or 0.0,
            "x_start_px": None if sel.x_start_px is None else int(sel.x_start_px),
            "x_end_px": None if sel.x_end_px is None else int(sel.x_end_px),
            "x_start_pct": _safe_json_float(sel.x_start_pct, 2),
            "x_end_pct": _safe_json_float(sel.x_end_pct, 2),
            "slice_indices": [int(s) for s in sel.slice_indices],
            "n_slices_used": int(sel.n_slices_used),
            "scaley_um_px": _safe_json_float(sel.scaley_um_px, 4) or 0.0,
        },
        "provenance": {
            "segmentation_source": str(sel.segmentation_source or "heyex"),
            "modified_slices_used": [int(s) for s in sel.modified_slices_used],
            "operator_id": str(sel.operator_id or ""),
            "selected_at_utc": str(sel.selected_at_utc or ""),
        },
    }


def _decode_selected_measurement(raw: object) -> SelectedMeasurement | None:
    if not isinstance(raw, dict):
        return None
    snap = raw.get("snapshot") or {}
    prov = raw.get("provenance") or {}
    raw_slice = raw.get("slice_idx")
    raw_sector = raw.get("sector_idx")
    raw_xs = snap.get("x_start_px")
    raw_xe = snap.get("x_end_px")
    raw_xsp = snap.get("x_start_pct")
    raw_xep = snap.get("x_end_pct")
    return SelectedMeasurement(
        source_type=str(raw.get("source_type", "volume_summary")),
        primary_metric=str(raw.get("primary_metric", "mean")),
        slice_idx=None if raw_slice is None else int(raw_slice),
        sector_idx=None if raw_sector is None else int(raw_sector),
        roi_id=str(raw.get("roi_id", "") or ""),
        source_label=str(raw.get("source_label", "") or ""),
        timepoint_label=str(raw.get("timepoint_label", "") or ""),
        reason_tag=str(raw.get("reason_tag", "") or ""),
        note=str(raw.get("note", "") or ""),
        primary_value_um=_decode_json_float(snap.get("primary_value_um")),
        mean_um=_decode_json_float(snap.get("mean_um")),
        sd_um=_decode_json_float(snap.get("sd_um")),
        median_um=_decode_json_float(snap.get("median_um")),
        iqr_um=_decode_json_float(snap.get("iqr_um")),
        min_um=_decode_json_float(snap.get("min_um")),
        max_um=_decode_json_float(snap.get("max_um")),
        valid_cols=int(snap.get("valid_cols", 0) or 0),
        total_cols=int(snap.get("total_cols", 0) or 0),
        valid_pct=float(snap.get("valid_pct", 0.0) or 0.0),
        x_start_px=None if raw_xs is None else int(raw_xs),
        x_end_px=None if raw_xe is None else int(raw_xe),
        x_start_pct=None if raw_xsp is None else float(raw_xsp),
        x_end_pct=None if raw_xep is None else float(raw_xep),
        slice_indices=[int(s) for s in (snap.get("slice_indices") or [])],
        n_slices_used=int(snap.get("n_slices_used", 0) or 0),
        scaley_um_px=float(snap.get("scaley_um_px", 0.0) or 0.0),
        segmentation_source=str(prov.get("segmentation_source", "heyex") or "heyex"),
        modified_slices_used=[int(s) for s in (prov.get("modified_slices_used") or [])],
        operator_id=str(prov.get("operator_id", "") or ""),
        selected_at_utc=str(prov.get("selected_at_utc", "") or ""),
    )


def _encode_contour_list(arr: np.ndarray | None) -> list[float | None] | None:
    if arr is None:
        return None
    out: list[float | None] = []
    for val in np.asarray(arr, dtype=np.float64):
        if np.isfinite(val):
            out.append(round(float(val), 3))
        else:
            out.append(None)
    return out


def _decode_contour_list(raw: list | None) -> np.ndarray | None:
    if raw is None:
        return None
    vals = [np.nan if (v is None) else float(v) for v in raw]
    return np.asarray(vals, dtype=np.float32)


def _series_forbidden_roots(
    series: OCTSeriesData, extra_roots: Iterable[str | Path | None] = ()
) -> list[Path]:
    roots: list[Path] = []
    for r in extra_roots:
        if r is not None and str(r).strip():
            roots.append(Path(r))
    src_file = resolve_series_source_file(series)
    if src_file is not None:
        roots.append(src_file)
    if series.summary.sdb_path is not None:
        roots.append(series.summary.sdb_path)
    if series.summary.edb_path is not None:
        roots.append(series.summary.edb_path)
    if series.patient.source_path:
        roots.append(Path(series.patient.source_path))
    return roots


def save_project_json(
    dest_path: str | Path,
    series: OCTSeriesData,
    analysis: VolumeAnalysis | None = None,
    *,
    custom_rois: list[CustomROI] | None = None,
    thresholds: QualityThresholds | None = None,
    num_sectors: int = 5,
    window_width_pct: int = 15,
    operator_id: str = "",
    selected_measurement: SelectedMeasurement | None = None,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> Path:
    """Save an open, self-contained ``.octopy.json`` session strictly outside the NAS/patient folder.

    Raises:
        ReadOnlySafetyError: If *dest_path* is inside the NAS, any ``*.pat`` folder, or the
            source file's containing directory.
    """
    target = Path(dest_path)
    if not target.name.lower().endswith(PROJECT_FILE_SUFFIX):
        target = target.with_name(target.name + PROJECT_FILE_SUFFIX)

    protected = _series_forbidden_roots(series, forbidden_roots)
    safe_target = validate_output_path_outside_sources(target, forbidden_roots=protected)
    safe_target.parent.mkdir(parents=True, exist_ok=True)

    cset = series.contours
    mod_slices = sorted(int(s) for s in cset.modified_slices)
    eff_operator = operator_id.strip() or cset.operator_id.strip()
    eff_thresholds = (
        thresholds
        if thresholds is not None
        else (analysis.thresholds if analysis is not None else QualityThresholds())
    )
    eff_rois = (
        custom_rois
        if custom_rois is not None
        else (analysis.custom_rois if analysis is not None else [])
    )
    eff_sectors = analysis.num_sectors if analysis is not None else int(num_sectors)

    eff_selected = (
        selected_measurement
        if selected_measurement is not None
        else (analysis.selected_measurement if analysis is not None else None)
    )
    if eff_selected is not None and analysis is not None:
        resolved = resolve_selected_measurement(analysis, eff_selected)
        if resolved is not None:
            eff_selected = resolved

    edited_contours_payload: dict[str, dict[str, list[float | None] | None]] = {}
    for s_idx in mod_slices:
        ilm_arr = cset.ilm[s_idx] if 0 <= s_idx < len(cset.ilm) else None
        bm_arr = cset.bm[s_idx] if 0 <= s_idx < len(cset.bm) else None
        edited_contours_payload[str(s_idx)] = {
            "ilm": _encode_contour_list(ilm_arr),
            "bm": _encode_contour_list(bm_arr),
        }

    rois_payload = []
    for roi in eff_rois:
        s0, s1 = roi.effective_slice_range(series.num_slices)
        rois_payload.append(
            {
                "roi_id": roi.roi_id,
                "name": roi.name,
                "scope": roi.scope,
                "slice_idx": int(s0),
                "slice_start": int(s0),
                "slice_end": int(s1),
                "x_start_px": int(roi.x_start_px),
                "x_end_px": int(roi.x_end_px),
            }
        )

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if eff_selected is not None and not eff_selected.selected_at_utc:
        eff_selected.selected_at_utc = now_utc
    if eff_selected is not None and not eff_selected.operator_id and eff_operator:
        eff_selected.operator_id = eff_operator

    payload = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "octopy_version": __version__,
        "saved_at_utc": now_utc,
        "subject_metadata": build_subject_metadata(series),
        "source_fingerprint": build_source_fingerprint(series),
        "provenance": {
            "segmentation_source": cset.source,
            "original_source": cset.original_source or "heyex",
            "is_modified": bool(mod_slices),
            "modified_slices": mod_slices,
            "modified_slices_count": len(mod_slices),
            "operator_id": eff_operator,
            "last_modified_utc": cset.last_modified_utc or now_utc,
        },
        "analysis_config": {
            "num_sectors": int(eff_sectors),
            "window_width_pct": int(window_width_pct),
            "quality_thresholds": {
                "min_valid_pct": float(eff_thresholds.min_valid_pct),
                "min_median_um": float(eff_thresholds.min_median_um),
                "max_median_um": float(eff_thresholds.max_median_um),
                "exclude_flagged_from_summary": bool(eff_thresholds.exclude_flagged_from_summary),
            },
        },
        "custom_rois": rois_payload,
        "edited_contours": edited_contours_payload,
        "selected_measurement": _encode_selected_measurement(eff_selected),
    }

    # Atomic write via temporary file in the verified safe destination directory
    fd, tmp_name = tempfile.mkstemp(prefix=".octopy_tmp_", suffix=".json", dir=str(safe_target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_name, safe_target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    return safe_target


def load_project_json(path: str | Path) -> OCTProjectData:
    """Load and validate an external ``.octopy.json`` annotation/project file (v3.0 or v3.1)."""
    p = Path(path)
    with open(p, encoding="utf-8") as fh:
        raw = json.load(fh)

    if not isinstance(raw, dict) or "source_fingerprint" not in raw:
        raise ValueError(f"Not a valid OCToPy project file: {p.name}")

    acfg = raw.get("analysis_config") or {}
    qraw = acfg.get("quality_thresholds") or {}
    thresholds = QualityThresholds(
        min_valid_pct=float(qraw.get("min_valid_pct", 50.0)),
        min_median_um=float(qraw.get("min_median_um", 30.0)),
        max_median_um=float(qraw.get("max_median_um", 400.0)),
        exclude_flagged_from_summary=bool(qraw.get("exclude_flagged_from_summary", True)),
    )

    rois: list[CustomROI] = []
    for item in raw.get("custom_rois") or []:
        scope = str(item.get("scope", "slice"))
        s_start = int(item.get("slice_start", item.get("slice_idx", 0)))
        s_end = int(item.get("slice_end", s_start))
        rois.append(
            CustomROI(
                roi_id=str(item.get("roi_id", f"roi_{len(rois) + 1}")),
                slice_idx=s_start,
                name=str(item.get("name", f"ROI {len(rois) + 1}")),
                x_start_px=int(item.get("x_start_px", 0)),
                x_end_px=int(item.get("x_end_px", 0)),
                scope=scope,
                slice_start=s_start,
                slice_end=s_end,
            )
        )

    edited_contours: dict[int, dict[str, np.ndarray | None]] = {}
    for k_str, entry in (raw.get("edited_contours") or {}).items():
        try:
            s_idx = int(k_str)
        except ValueError:
            continue
        if isinstance(entry, dict):
            edited_contours[s_idx] = {
                "ilm": _decode_contour_list(entry.get("ilm")),
                "bm": _decode_contour_list(entry.get("bm")),
            }

    return OCTProjectData(
        schema_version=str(raw.get("schema_version", "3.0")),
        octopy_version=str(raw.get("octopy_version", "")),
        saved_at_utc=str(raw.get("saved_at_utc", "")),
        source_fingerprint=dict(raw.get("source_fingerprint") or {}),
        provenance=dict(raw.get("provenance") or {}),
        num_sectors=int(acfg.get("num_sectors", 5)),
        window_width_pct=int(acfg.get("window_width_pct", 15)),
        thresholds=thresholds,
        custom_rois=rois,
        edited_contours=edited_contours,
        project_path=p,
        subject_metadata=dict(raw.get("subject_metadata") or {}),
        selected_measurement=_decode_selected_measurement(raw.get("selected_measurement")),
    )


def reconstruct_and_verify_selected_measurement(
    project: OCTProjectData,
    analysis: VolumeAnalysis,
    *,
    tolerance_um: float = 0.05,
) -> tuple[SelectedMeasurement | None, MeasurementVerification]:
    """Recompute the project's SelectedMeasurement on *analysis* and verify reproducibility."""
    saved = project.selected_measurement
    if saved is None:
        return None, MeasurementVerification(status="none", message="")
    recomputed = resolve_selected_measurement(analysis, saved)
    verif = verify_selected_measurement(saved, recomputed, tolerance_um=tolerance_um)
    return recomputed, verif


def apply_project_to_series(
    project: OCTProjectData,
    series: OCTSeriesData,
) -> tuple[list[CustomROI], list[str]]:
    """Apply loaded ``.octopy.json`` edits and ROIs onto a read-only *series*.

    Validates slice count and B-scan width strictly (raising ``ValueError`` on geometry
    mismatch) and verifies ``volume_key`` + SHA-256 fingerprint (returning human-readable
    warnings if non-fatal metadata differs, e.g. if the file was moved).

    Returns:
        ``(restored_custom_rois, warnings)``
    """
    fp = project.source_fingerprint
    exp_slices = int(fp.get("num_slices", 0))
    exp_width = int(fp.get("width", 0))
    act_width = int(series.slices[0].shape[1]) if series.slices else 0

    if exp_slices > 0 and exp_slices != series.num_slices:
        raise ValueError(
            f"Slice count mismatch: project expects {exp_slices} slice(s), "
            f"but loaded series has {series.num_slices}."
        )
    if exp_width > 0 and act_width > 0 and exp_width != act_width:
        raise ValueError(
            f"B-scan width mismatch: project expects {exp_width} px, "
            f"but loaded series has {act_width} px."
        )

    warnings: list[str] = []
    exp_vkey = str(fp.get("volume_key", "") or "")
    if exp_vkey and series.summary.volume_key and exp_vkey != series.summary.volume_key:
        warnings.append(
            f"Volume key differs (project: {exp_vkey}, loaded: {series.summary.volume_key})."
        )

    exp_sha = str(fp.get("sha256", "") or "")
    if exp_sha:
        src_file = resolve_series_source_file(series)
        actual_sha = series.source_sha256 or (compute_file_sha256(src_file) if src_file else "")
        if actual_sha:
            series.source_sha256 = actual_sha
            if actual_sha != exp_sha:
                warnings.append(
                    "Source file SHA-256 hash differs from the fingerprint stored in the project."
                )

    # Restore clean baseline HEYEX contours first, then replay edited slices
    series.contours.snapshot_originals(num_slices=series.num_slices)
    series.contours.restore_all()

    operator_id = str(project.provenance.get("operator_id", "") or "")
    last_mod_utc = str(project.provenance.get("last_modified_utc", "") or project.saved_at_utc)
    if operator_id:
        series.contours.operator_id = operator_id

    for s_idx, layers in sorted(project.edited_contours.items()):
        if not (0 <= s_idx < series.num_slices):
            continue
        if "ilm" in layers:
            series.contours.set_slice_contour(
                s_idx,
                "ilm",
                layers["ilm"],
                operator_id=operator_id,
                timestamp_utc=last_mod_utc,
            )
        if "bm" in layers:
            series.contours.set_slice_contour(
                s_idx,
                "bm",
                layers["bm"],
                operator_id=operator_id,
                timestamp_utc=last_mod_utc,
            )

    series.summary.has_contours = series.contours.has_valid_retinal_bounds()

    # Clamp restored ROIs cleanly to loaded volume bounds
    restored_rois: list[CustomROI] = []
    for roi in project.custom_rois:
        s0, s1 = roi.effective_slice_range(series.num_slices)
        x0 = max(0, min(max(0, act_width - 1), roi.x_start_px))
        x1 = max(x0, min(max(0, act_width - 1), roi.x_end_px))
        restored_rois.append(
            CustomROI(
                roi_id=roi.roi_id,
                slice_idx=s0,
                name=roi.name,
                x_start_px=x0,
                x_end_px=x1,
                scope=roi.scope,
                slice_start=s0,
                slice_end=s1,
            )
        )

    return restored_rois, warnings


def export_readonly_e2e_copy(
    source_e2e: str | Path,
    dest_path: str | Path,
    *,
    forbidden_roots: Iterable[str | Path | None] = (),
) -> tuple[Path, str]:
    """Create an unmodified byte-for-byte copy of an ``.e2e`` file strictly outside the NAS/source.

    Never opens the original ``.e2e`` for writing and verifies SHA-256 identity after copying.

    Returns:
        ``(copied_path, sha256_hex)``
    """
    src = Path(source_e2e)
    if not src.is_file():
        raise FileNotFoundError(f"Source .e2e file not found: {src}")

    protected = [src, *list(forbidden_roots)]
    safe_target = validate_output_path_outside_sources(dest_path, forbidden_roots=protected)
    safe_target.parent.mkdir(parents=True, exist_ok=True)

    src_sha = compute_file_sha256(src)
    # Stream strictly read-only from source -> new external file
    with open(src, "rb") as fin, open(safe_target, "wb") as fout:
        shutil.copyfileobj(fin, fout, length=1024 * 1024)

    dst_sha = compute_file_sha256(safe_target)
    if src_sha != dst_sha:
        try:
            safe_target.unlink()
        except OSError:
            pass
        raise IOError("SHA-256 verification failed after copying .e2e file.")

    return safe_target, dst_sha
