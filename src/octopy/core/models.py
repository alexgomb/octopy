"""Typed domain models for OCToPy (decoupled from storage backends and Qt UI)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

DEFAULT_SCALEY_MM = 0.0038716697599738836  # Standard Spectralis axial resolution (~3.872 um/px)
DEFAULT_SCALEX_MM = 0.01
DEFAULT_SLICE_THICKNESS_MM = 0.05


@dataclass
class PatientMetadata:
    """Patient or laboratory animal metadata from .pdb or .e2e files."""

    patient_db_id: int | None = None
    pat_folder: str = ""
    first_name: str = ""
    surname: str = ""
    patient_id: str = ""
    sex: str = ""
    dob: date | str | None = None
    source_type: str = "e2e"  # "heyex_nas" | "e2e"
    source_path: str = ""

    @property
    def display_name(self) -> str:
        """Human-friendly non-duplicated name combining first_name and surname."""
        first = (self.first_name or "").strip()
        last = (self.surname or "").strip()
        if first and last:
            if first.lower() == last.lower():
                return last
            if first.lower() in last.lower():
                return last
            if last.lower() in first.lower():
                return first
            return f"{last}, {first}"
        return last or first or self.patient_id.strip() or self.pat_folder or "Unknown"

    @property
    def dob_str(self) -> str:
        if isinstance(self.dob, date):
            return self.dob.isoformat()
        return str(self.dob or "").strip()


@dataclass
class NASPatientRecord:
    """Lightweight index record for a single *.pat folder inside HEYEX patients/."""

    pat_dir: Path
    pat_folder: str
    pdb_filename: str
    pdb_mtime_ns: int
    pdb_size: int
    patient: PatientMetadata
    edb_count: int = 0
    sdb_count: int = 0
    pat_mtime_ns: int = 0

    @property
    def modified_date_str(self) -> str:
        ts_ns = self.pat_mtime_ns or self.pdb_mtime_ns
        if ts_ns <= 0:
            return ""
        try:
            return datetime.fromtimestamp(ts_ns / 1e9).strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError):
            return ""


@dataclass
class SeriesSummary:
    """Metadata summary of one OCT/Fundus series (before loading full B-scan pixels)."""

    volume_key: str  # e.g. "7_11_28"
    study_id: int | None = None
    series_id: int | None = None
    laterality: str = ""  # "L" | "R" | ""
    num_slices: int = 0
    width: int = 0
    height: int = 0
    scaley_mm: float = DEFAULT_SCALEY_MM
    acquisition_date: datetime | None = None
    has_oct: bool = True
    has_fundus: bool = False
    has_contours: bool = False
    contour_ids: list[int] = field(default_factory=list)
    sdb_path: Path | None = None
    edb_path: Path | None = None
    source_label: str = ""

    @property
    def acquisition_date_str(self) -> str:
        if isinstance(self.acquisition_date, datetime):
            return self.acquisition_date.strftime("%Y-%m-%d %H:%M")
        return ""

    @property
    def status_badge(self) -> str:
        if not self.has_oct:
            return "Fundus only"
        return "Segmented" if self.has_contours else "Unsegmented"


def _copy_contour_array(arr: np.ndarray | None) -> np.ndarray | None:
    if arr is None:
        return None
    return np.asarray(arr, dtype=np.float32).copy()


def _contours_equal(a: np.ndarray | None, b: np.ndarray | None) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    arr_a = np.asarray(a, dtype=np.float32)
    arr_b = np.asarray(b, dtype=np.float32)
    if arr_a.shape != arr_b.shape:
        return False
    return bool(np.allclose(arr_a, arr_b, rtol=0.0, atol=1e-4, equal_nan=True))


@dataclass
class ContourSet:
    """Retinal layer boundaries per slice with immutable original snapshot & edit provenance."""

    ilm: list[np.ndarray | None] = field(default_factory=list)  # contour0 (upper boundary)
    bm: list[np.ndarray | None] = field(default_factory=list)  # contour1 (lower boundary)
    extra_contours: dict[str, list[np.ndarray | None]] = field(default_factory=dict)
    source: str = "heyex"  # "heyex" | "manual_corrected" | "manual" | "none"
    is_modified: bool = False
    original_ilm: list[np.ndarray | None] = field(default_factory=list)
    original_bm: list[np.ndarray | None] = field(default_factory=list)
    original_source: str = ""
    modified_slices: set[int] = field(default_factory=set)
    operator_id: str = ""
    last_modified_utc: str = ""

    def ensure_length(self, num_slices: int) -> None:
        """Ensure ilm/bm/original lists have at least *num_slices* entries."""
        while len(self.ilm) < num_slices:
            self.ilm.append(None)
        while len(self.bm) < num_slices:
            self.bm.append(None)
        if self.original_ilm or self.original_bm:
            while len(self.original_ilm) < num_slices:
                self.original_ilm.append(None)
            while len(self.original_bm) < num_slices:
                self.original_bm.append(None)

    def snapshot_originals(self, num_slices: int | None = None) -> None:
        """Capture an immutable baseline snapshot of original HEYEX contours (idempotent)."""
        n = max(len(self.ilm), len(self.bm), int(num_slices or 0))
        self.ensure_length(n)
        if not self.original_source:
            self.original_source = self.source if self.source in ("heyex", "none") else (
                "heyex" if self.has_valid_retinal_bounds() else "none"
            )
        if not self.original_ilm and not self.original_bm:
            self.original_ilm = [_copy_contour_array(a) for a in self.ilm]
            self.original_bm = [_copy_contour_array(a) for a in self.bm]
        else:
            while len(self.original_ilm) < n:
                self.original_ilm.append(None)
            while len(self.original_bm) < n:
                self.original_bm.append(None)

    def has_valid_retinal_bounds(self) -> bool:
        """Return True if at least one slice has non-NaN ILM and BM curves."""
        for c0, c1 in zip(self.ilm, self.bm):
            if c0 is not None and c1 is not None:
                n = min(len(c0), len(c1))
                if n > 0 and bool(np.any(~np.isnan(c0[:n]) & ~np.isnan(c1[:n]))):
                    return True
        return False

    def is_slice_modified(self, slice_idx: int) -> bool:
        return slice_idx in self.modified_slices

    def slice_provenance(self, slice_idx: int) -> str:
        """Return per-slice provenance label ('heyex' | 'manual_corrected' | 'manual' | 'none')."""
        has_curr = (
            0 <= slice_idx < len(self.ilm)
            and 0 <= slice_idx < len(self.bm)
            and self.ilm[slice_idx] is not None
            and self.bm[slice_idx] is not None
            and bool(np.any(~np.isnan(self.ilm[slice_idx]) & ~np.isnan(self.bm[slice_idx])))
        )
        if slice_idx in self.modified_slices:
            has_orig = (
                0 <= slice_idx < len(self.original_ilm)
                and 0 <= slice_idx < len(self.original_bm)
                and self.original_ilm[slice_idx] is not None
                and self.original_bm[slice_idx] is not None
                and bool(
                    np.any(
                        ~np.isnan(self.original_ilm[slice_idx])
                        & ~np.isnan(self.original_bm[slice_idx])
                    )
                )
            )
            return "manual_corrected" if has_orig else "manual"
        if not has_curr:
            return "none"
        return self.original_source or "heyex"

    def _refresh_provenance_flags(self) -> None:
        if self.modified_slices:
            self.is_modified = True
            self.source = "manual_corrected" if self.original_source == "heyex" else "manual"
        else:
            self.is_modified = False
            if self.has_valid_retinal_bounds():
                self.source = self.original_source if self.original_source in ("heyex", "manual") else "heyex"
            else:
                self.source = "none"

    def set_slice_contour(
        self,
        slice_idx: int,
        layer: str,
        values: np.ndarray | None,
        *,
        operator_id: str = "",
        timestamp_utc: str | None = None,
    ) -> None:
        """Update ILM or BM contour for *slice_idx* and maintain exact provenance metadata."""
        if layer not in ("ilm", "bm"):
            raise ValueError(f"Unsupported contour layer: {layer!r} (expected 'ilm' or 'bm')")
        self.snapshot_originals(num_slices=slice_idx + 1)
        arr = _copy_contour_array(values)
        if layer == "ilm":
            self.ilm[slice_idx] = arr
        else:
            self.bm[slice_idx] = arr

        orig_ilm = self.original_ilm[slice_idx] if slice_idx < len(self.original_ilm) else None
        orig_bm = self.original_bm[slice_idx] if slice_idx < len(self.original_bm) else None
        if _contours_equal(self.ilm[slice_idx], orig_ilm) and _contours_equal(
            self.bm[slice_idx], orig_bm
        ):
            self.modified_slices.discard(slice_idx)
        else:
            self.modified_slices.add(slice_idx)

        if operator_id:
            self.operator_id = operator_id
        self.last_modified_utc = (
            timestamp_utc
            if timestamp_utc is not None
            else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        self._refresh_provenance_flags()

    def restore_slice(self, slice_idx: int) -> bool:
        """Restore *slice_idx* back to its original HEYEX ILM/BM snapshot."""
        if not self.original_ilm and not self.original_bm:
            return False
        if slice_idx < 0 or slice_idx >= max(len(self.ilm), len(self.bm)):
            return False
        orig_ilm = self.original_ilm[slice_idx] if slice_idx < len(self.original_ilm) else None
        orig_bm = self.original_bm[slice_idx] if slice_idx < len(self.original_bm) else None
        self.ilm[slice_idx] = _copy_contour_array(orig_ilm)
        self.bm[slice_idx] = _copy_contour_array(orig_bm)
        self.modified_slices.discard(slice_idx)
        self._refresh_provenance_flags()
        return True

    def restore_all(self) -> None:
        """Restore every slice in the volume back to its original HEYEX snapshot."""
        if not self.original_ilm and not self.original_bm:
            return
        self.ilm = [_copy_contour_array(a) for a in self.original_ilm]
        self.bm = [_copy_contour_array(a) for a in self.original_bm]
        self.modified_slices.clear()
        self._refresh_provenance_flags()


@dataclass
class OCTSeriesData:
    """Fully loaded OCT volume/series ready for interactive viewing, analysis, and export."""

    patient: PatientMetadata
    summary: SeriesSummary
    slices: list[np.ndarray]
    pixel_spacing: list[float] = field(
        default_factory=lambda: [DEFAULT_SCALEX_MM, DEFAULT_SCALEY_MM, DEFAULT_SLICE_THICKNESS_MM]
    )
    contours: ContourSet = field(default_factory=ContourSet)
    fundus_image: np.ndarray | None = None
    fundus_spacing: list[float] | None = None
    bscan_positions: list[tuple[float, float, float, float] | None] = field(default_factory=list)
    source_file_path: Path | None = None
    source_sha256: str = ""

    def __post_init__(self) -> None:
        if self.contours is not None:
            self.contours.snapshot_originals(num_slices=len(self.slices))

    @property
    def num_slices(self) -> int:
        return len(self.slices)

    @property
    def scaley_mm(self) -> float:
        if self.pixel_spacing and len(self.pixel_spacing) >= 2 and self.pixel_spacing[1] > 0:
            return float(self.pixel_spacing[1])
        return self.summary.scaley_mm or DEFAULT_SCALEY_MM

    @property
    def scaley_um(self) -> float:
        return self.scaley_mm * 1000.0


@dataclass
class QualityThresholds:
    """Configurable physiological thresholds for flagging anomalous HEYEX contours."""

    min_valid_pct: float = 50.0
    min_median_um: float = 30.0
    max_median_um: float = 400.0
    exclude_flagged_from_summary: bool = True


@dataclass
class RegionStats:
    """Summary thickness statistics (in micrometers) for a horizontal [x_start, x_end) span."""

    label: str
    x_start_px: int
    x_end_px: int
    x_start_pct: float
    x_end_pct: float
    mean_um: float
    sd_um: float
    median_um: float
    min_um: float
    max_um: float
    valid_cols: int
    total_cols: int
    valid_pct: float
    iqr_um: float = float("nan")


@dataclass
class CustomROI:
    """User-pinned named horizontal ROI covering one slice, a slice range, or the entire volume."""

    roi_id: str
    slice_idx: int
    name: str
    x_start_px: int
    x_end_px: int
    stats: RegionStats | None = None
    scope: str = "slice"  # "slice" | "range" | "volume"
    slice_start: int | None = None
    slice_end: int | None = None
    slice_stats: dict[int, RegionStats] = field(default_factory=dict)
    n_slices_total: int = 1
    n_slices_included: int = 0
    n_slices_flagged: int = 0

    def __post_init__(self) -> None:
        if self.scope not in ("slice", "range", "volume"):
            self.scope = "slice"
        if self.x_end_px < self.x_start_px:
            self.x_start_px, self.x_end_px = self.x_end_px, self.x_start_px
        if self.scope == "slice":
            self.slice_start = int(self.slice_idx)
            self.slice_end = int(self.slice_idx)
        else:
            s0 = int(self.slice_idx if self.slice_start is None else self.slice_start)
            s1 = int(s0 if self.slice_end is None else self.slice_end)
            if s1 < s0:
                s0, s1 = s1, s0
            self.slice_start = s0
            self.slice_end = s1
            self.slice_idx = s0

    def effective_slice_range(self, num_slices: int) -> tuple[int, int]:
        """Return inclusive 0-based ``(start, end)`` slice bounds clamped to ``num_slices``."""
        if num_slices <= 0:
            return (0, -1)
        if self.scope == "volume":
            return (0, num_slices - 1)
        s0 = max(0, min(num_slices - 1, int(self.slice_start if self.slice_start is not None else self.slice_idx)))
        s1 = max(0, min(num_slices - 1, int(self.slice_end if self.slice_end is not None else s0)))
        if s1 < s0:
            s0, s1 = s1, s0
        return (s0, s1)

    def covers_slice(self, slice_idx: int, num_slices: int | None = None) -> bool:
        """Return True if *slice_idx* falls inside this ROI's slice scope."""
        if self.scope == "volume":
            return True if num_slices is None else (0 <= slice_idx < num_slices)
        s0 = int(self.slice_start if self.slice_start is not None else self.slice_idx)
        s1 = int(self.slice_end if self.slice_end is not None else s0)
        return s0 <= slice_idx <= s1

    def slice_range_label(self, num_slices: int | None = None) -> str:
        """Human-friendly 1-based scope label (e.g. 'Slice 16', 'Slices 10–18', 'All (1–31)')."""
        if self.scope == "volume":
            if num_slices is not None and num_slices > 0:
                return f"All (1–{num_slices})"
            if self.slice_end is not None and self.slice_start is not None:
                return f"All ({self.slice_start + 1}–{self.slice_end + 1})"
            return "All Slices"
        s0 = int(self.slice_start if self.slice_start is not None else self.slice_idx)
        s1 = int(self.slice_end if self.slice_end is not None else s0)
        if self.scope == "slice" or s0 == s1:
            return f"Slice {s0 + 1}"
        return f"Slices {s0 + 1}–{s1 + 1}"


@dataclass
class SliceAnalysis:
    """Full retinal thickness analysis for a single B-scan slice."""

    slice_idx: int
    width_px: int
    height_px: int
    thickness_um: np.ndarray  # length == width_px, NaN where invalid
    global_stats: RegionStats
    sectors: list[RegionStats]
    quality_flag: str  # "OK" | "UNSEGMENTED" | "LOW_COVERAGE" | "OUT_OF_RANGE" | "INVERTED"
    quality_reason: str
    included_in_summary: bool
    segmentation_source: str = "heyex"


MEASUREMENT_SOURCE_TYPES = (
    "volume_summary",
    "single_slice",
    "sector",
    "custom_roi",
)

PRIMARY_METRICS = ("mean", "median")

MEASUREMENT_REASON_PRESETS = (
    "",
    "Standard volume (good automatic segmentation)",
    "Excluded optic nerve head (ONH)",
    "Manual ILM/BM segmentation correction",
    "Representative single B-scan",
    "Focal lesion / edema ROI",
    "Artefact / low-quality slice avoidance",
    "Other",
)


def _format_slice_indices_1based(indices: list[int]) -> str:
    """Format sorted 0-based slice indices as compact 1-based ranges (e.g. '10–18' or '1, 3–5')."""
    if not indices:
        return ""
    uniq = sorted({int(i) + 1 for i in indices if int(i) >= 0})
    if not uniq:
        return ""
    ranges: list[str] = []
    start = prev = uniq[0]
    for val in uniq[1:]:
        if val == prev + 1:
            prev = val
        else:
            ranges.append(f"{start}" if start == prev else f"{start}–{prev}")
            start = prev = val
    ranges.append(f"{start}" if start == prev else f"{start}–{prev}")
    return ", ".join(ranges)


@dataclass
class SelectedMeasurement:
    """Official researcher-selected retinal thickness measurement with full audit provenance."""

    # Locator fields (how to reconstruct the exact value from the read-only OCT source)
    source_type: str  # "volume_summary" | "single_slice" | "sector" | "custom_roi"
    primary_metric: str = "mean"  # "mean" | "median"
    slice_idx: int | None = None  # 0-based; used by single_slice, sector, and single-slice custom_roi
    sector_idx: int | None = None  # 0-based; used by sector
    roi_id: str = ""  # matches CustomROI.roi_id; used by custom_roi
    source_label: str = ""

    # Optional experimental context & scientific rationale
    timepoint_label: str = ""  # e.g. "D+6", "Baseline", "Day 14"
    reason_tag: str = ""
    note: str = ""

    # Computed statistical & geometric snapshot (µm / px) for audit & verification on reload
    primary_value_um: float = float("nan")
    mean_um: float = float("nan")
    sd_um: float = float("nan")
    median_um: float = float("nan")
    iqr_um: float = float("nan")
    min_um: float = float("nan")
    max_um: float = float("nan")
    valid_cols: int = 0
    total_cols: int = 0
    valid_pct: float = 0.0
    x_start_px: int | None = None
    x_end_px: int | None = None
    x_start_pct: float | None = None
    x_end_pct: float | None = None
    slice_indices: list[int] = field(default_factory=list)
    n_slices_used: int = 0
    scaley_um_px: float = 0.0

    # Provenance snapshot
    segmentation_source: str = "heyex"
    modified_slices_used: list[int] = field(default_factory=list)
    operator_id: str = ""
    selected_at_utc: str = ""

    def __post_init__(self) -> None:
        if self.source_type not in MEASUREMENT_SOURCE_TYPES:
            self.source_type = "volume_summary"
        if self.primary_metric not in PRIMARY_METRICS:
            self.primary_metric = "mean"

    @property
    def slice_indices_1based_str(self) -> str:
        return _format_slice_indices_1based(self.slice_indices)

    @property
    def modified_slices_1based_str(self) -> str:
        return _format_slice_indices_1based(self.modified_slices_used)

    @property
    def primary_dispersion_um(self) -> float:
        return self.iqr_um if self.primary_metric == "median" else self.sd_um

    def formatted_primary(self) -> str:
        """Return compact formatted primary readout (e.g. '150.0 ± 8.2 µm' or '151.3 µm (IQR 9.4)')."""
        val = self.primary_value_um
        if val is None or np.isnan(val):
            return "—"
        if self.primary_metric == "median":
            if self.iqr_um is not None and not np.isnan(self.iqr_um):
                return f"{val:.1f} µm (IQR {self.iqr_um:.1f})"
            return f"{val:.1f} µm (Med)"
        if self.sd_um is not None and not np.isnan(self.sd_um):
            return f"{val:.1f} ± {self.sd_um:.1f} µm"
        return f"{val:.1f} µm"


@dataclass
class MeasurementVerification:
    """Result of recomputing a saved SelectedMeasurement against live read-only OCT data."""

    status: str = "none"  # "verified" | "mismatch" | "missing_source" | "none"
    saved_value_um: float = float("nan")
    recomputed_value_um: float = float("nan")
    delta_um: float = float("nan")
    message: str = ""


@dataclass
class VolumeAnalysis:
    """Complete quantitative analysis of an OCT series (volume summary + slices + custom ROIs)."""

    patient: PatientMetadata
    summary: SeriesSummary
    scaley_um_px: float
    num_sectors: int
    thresholds: QualityThresholds
    slices: list[SliceAnalysis]
    custom_rois: list[CustomROI]
    # Volume-level aggregates across included slices
    mean_um: float
    sd_um: float
    median_um: float
    min_um: float
    max_um: float
    valid_slices: int
    flagged_slices: int
    included_slices: int
    sector_means_um: list[float]
    sector_sds_um: list[float]
    segmentation_source: str = "heyex"
    modified_slices: list[int] = field(default_factory=list)
    operator_id: str = ""
    selected_measurement: SelectedMeasurement | None = None



@dataclass
class LongitudinalPoint:
    """Single exam timepoint in an animal's multi-day retinal thickness trajectory."""

    volume_key: str
    source_label: str
    laterality: str  # "L" | "R" | ""
    exam_date: datetime
    day_offset: float
    mean_um: float
    sd_um: float
    median_um: float
    valid_slices: int
    total_slices: int
    has_contours: bool
    summary: SeriesSummary | None = None

    @property
    def date_str(self) -> str:
        return self.exam_date.strftime("%Y-%m-%d")

