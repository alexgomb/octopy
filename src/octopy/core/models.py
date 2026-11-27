"""Typed domain models for OCToPy (decoupled from storage backends and Qt UI)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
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


@dataclass
class ContourSet:
    """Retinal layer boundaries per slice (mutable to support Phase 2 manual editing)."""

    ilm: list[np.ndarray | None] = field(default_factory=list)  # contour0 (upper boundary)
    bm: list[np.ndarray | None] = field(default_factory=list)  # contour1 (lower boundary)
    extra_contours: dict[str, list[np.ndarray | None]] = field(default_factory=dict)
    source: str = "heyex"  # "heyex" | "manual" | "none"
    is_modified: bool = False

    def has_valid_retinal_bounds(self) -> bool:
        """Return True if at least one slice has non-NaN ILM and BM curves."""
        for c0, c1 in zip(self.ilm, self.bm):
            if c0 is not None and c1 is not None:
                n = min(len(c0), len(c1))
                if n > 0 and bool(np.any(~np.isnan(c0[:n]) & ~np.isnan(c1[:n]))):
                    return True
        return False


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


@dataclass
class CustomROI:
    """User-pinned named horizontal ROI on a specific B-scan slice."""

    roi_id: str
    slice_idx: int
    name: str
    x_start_px: int
    x_end_px: int
    stats: RegionStats | None = None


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

