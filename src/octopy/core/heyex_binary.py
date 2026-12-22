"""Strictly read-only parser for Heidelberg HEYEX native database files (.pdb, .edb, .sdb).

Safety invariant:
    Every function in this module opens HEYEX files exclusively in binary read-only mode ('rb')
    and closes file handles immediately. No temporary or cache files are ever created inside
    the HEYEX patients/ directory.
"""

from __future__ import annotations

import os
import re
import struct
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
from oct_converter.readers import E2E
from oct_converter.readers.binary_structs import e2e_binary

from octopy.core.models import (
    DEFAULT_SCALEX_MM,
    DEFAULT_SCALEY_MM,
    DEFAULT_SLICE_THICKNESS_MM,
    ContourSet,
    OCTSeriesData,
    PatientMetadata,
    SeriesSummary,
)

# Canonical HEYEX database filenames only — intentionally excludes backup copies such as "00000011 (1).edb".
CANONICAL_PAT_RE = re.compile(r"^\d+\.pat$", re.IGNORECASE)
CANONICAL_PDB_RE = re.compile(r"^\d+\.pdb$", re.IGNORECASE)
CANONICAL_EDB_RE = re.compile(r"^\d+\.edb$", re.IGNORECASE)
CANONICAL_SDB_RE = re.compile(r"^\d+\.sdb$", re.IGNORECASE)

_WINDOWS_EPOCH = datetime(1601, 1, 1)
_FLOAT32_MAX = np.finfo(np.float32).max


@dataclass
class BScanMetaRecord:
    """Per-slice geometric and acquisition metadata extracted from chunk type 10004."""

    img_size_x: int = 0
    img_size_y: int = 0
    scaley_mm: float = DEFAULT_SCALEY_MM
    pos: tuple[float, float, float, float] | None = None
    acquisition_date: datetime | None = None
    num_images: int = 0


@dataclass
class EDBStudyData:
    """Aggregated metadata & contours extracted from a single canonical .edb (or .e2e) file."""

    edb_path: Path
    contours: dict[str, dict[int, dict[int, np.ndarray]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(dict))
    )
    bscan_meta: dict[str, dict[int, BScanMetaRecord]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    laterality: dict[str, str] = field(default_factory=dict)
    latest_patient: PatientMetadata | None = None


@dataclass
class SDBQuickInfo:
    """Fast header-only inspection of a canonical .sdb file (no image decompression)."""

    sdb_path: Path
    volume_key: str = ""
    patient_db_id: int | None = None
    study_id: int | None = None
    series_id: int | None = None
    num_slices: int = 0
    width: int = 0
    height: int = 0
    has_oct: bool = False
    has_fundus: bool = False


def is_canonical_pat(name: str) -> bool:
    return bool(CANONICAL_PAT_RE.match(name))


def is_canonical_pdb(name: str) -> bool:
    return bool(CANONICAL_PDB_RE.match(name))


def is_canonical_edb(name: str) -> bool:
    return bool(CANONICAL_EDB_RE.match(name))


def is_canonical_sdb(name: str) -> bool:
    return bool(CANONICAL_SDB_RE.match(name))


def parse_windows_filetime(ticks: int) -> datetime | None:
    """Convert Heidelberg Windows FILETIME (100-ns ticks since 1601-01-01) to datetime."""
    if not ticks or ticks <= 0:
        return None
    try:
        dt = _WINDOWS_EPOCH + timedelta(microseconds=ticks / 10.0)
        if 1990 <= dt.year <= 2100:
            return dt
    except (OverflowError, OSError, ValueError):
        return None
    return None


def parse_heyex_birthdate(raw_value: int) -> date | str | None:
    """Parse Heidelberg patient birthdate field safely (YYYYMMDD or shifted Julian day)."""
    if not raw_value or raw_value <= 0:
        return None
    s = str(raw_value)
    if len(s) == 8:
        try:
            return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        except ValueError:
            return s
    try:
        julian_day = (raw_value / 64.0) - 14558805.0
        y, m, d = E2E.julian_to_ymd(julian_day)
        if 1900 <= y <= 2100:
            return date(int(y), int(m), int(d))
    except Exception:
        return None
    return None


def _read_directory_chunks(f) -> tuple[int, list[tuple[int, int, int, int, int, int, int]]]:
    """Traverse HEYEX CMDb/MDbMDir directory chain in read-only stream in chronological order.

    Directory blocks are linked newest -> oldest via ``prev``; reversing the chain and
    sorting by ``start`` offset guarantees appended updates (e.g. corrected OD/OS laterality,
    updated patient demographics, or re-segmented contours) always supersede initial records.

    Returns:
        (byte_skip, entries) where each entry is
        (start, size, patient_db_id, study_id, series_id, slice_id, chunk_type).
    """
    raw21 = f.read(21)
    byte_skip = 64 if raw21 == b"E2EMultipleVolumeFile" else 0
    f.seek(byte_skip)
    raw_hdr = f.read(36)
    if len(raw_hdr) < 36:
        return byte_skip, []
    header = e2e_binary.header_structure.parse(raw_hdr)
    if not str(header.magic1).startswith("CMDb"):
        return byte_skip, []

    raw_mdir = f.read(52)
    if len(raw_mdir) < 52:
        return byte_skip, []
    main_dir = e2e_binary.main_directory_structure.parse(raw_mdir)

    dir_stack: list[int] = []
    visited: set[int] = set()
    current = main_dir.current
    while current != 0 and current not in visited:
        visited.add(current)
        dir_stack.append(current)
        f.seek(current + byte_skip)
        raw_d = f.read(52)
        if len(raw_d) < 52:
            break
        dchunk = e2e_binary.main_directory_structure.parse(raw_d)
        current = dchunk.prev

    entries: list[tuple[int, int, int, int, int, int, int]] = []
    for pos in reversed(dir_stack):
        f.seek(pos + byte_skip)
        raw_d = f.read(52)
        if len(raw_d) < 52:
            continue
        dchunk = e2e_binary.main_directory_structure.parse(raw_d)
        for _ in range(dchunk.num_entries):
            raw_sub = f.read(44)
            if len(raw_sub) < 44:
                break
            sub = e2e_binary.sub_directory_structure.parse(raw_sub)
            if sub.start > sub.pos:
                entries.append(
                    (
                        sub.start,
                        sub.size,
                        sub.patient_db_id,
                        sub.study_id,
                        sub.series_id,
                        sub.slice_id,
                        sub.type,
                    )
                )

    # Guarantee strict chronological append order (lowest -> highest file offset)
    entries.sort(key=lambda item: item[0])
    return byte_skip, entries


def _clean_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return _decode_heyex_cstr(value)
    return value.replace("\x00", "").strip()


def _decode_heyex_cstr(raw: bytes) -> str:
    """Decode a NUL-terminated fixed-width HEYEX string field safely.

    HEYEX on Spanish/European Windows workstations writes extended characters
    (e.g. ``ó`` = ``0xF3``, ``ñ`` = ``0xF1``, ``ü`` = ``0xFC``) using Windows-1252 / Latin-1.
    Try strict UTF-8 first, then CP1252, and finally Latin-1 so accented names never fail.
    """
    head = raw.split(b"\x00", 1)[0]
    if not head:
        return ""
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return head.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return head.decode("latin-1", errors="ignore").strip()


def _parse_patient_chunk_9(
    raw_pat: bytes,
) -> tuple[str, str, str, date | str | None, str, str]:
    """Parse Heidelberg HEYEX chunk type 9 (127-byte fixed patient metadata layout).

    Avoids ``oct_converter``'s ASCII-only ``PaddedString`` struct so non-ASCII patient
    names (e.g. ``Mouse 101 Mónaco``) decode cleanly without raising ``StringError``.

    Returns:
        ``(first_name, surname, title, dob, sex, patient_id)``
    """
    if len(raw_pat) < 127:
        raise ValueError(f"Expected >= 127 bytes for HEYEX chunk 9, got {len(raw_pat)}")
    first_name = _decode_heyex_cstr(raw_pat[0:31])
    surname = _decode_heyex_cstr(raw_pat[31:82])
    title = _decode_heyex_cstr(raw_pat[82:97])
    (birthdate_raw,) = struct.unpack("<I", raw_pat[97:101])
    sex = _decode_heyex_cstr(raw_pat[101:102])
    patient_id = _decode_heyex_cstr(raw_pat[102:127])
    dob = parse_heyex_birthdate(birthdate_raw)
    return first_name, surname, title, dob, sex, patient_id


def _parse_chunk_laterality_byte(raw: bytes, byte_offset: int) -> str:
    """Decode ASCII 'L' / 'R' laterality stored in HEYEX chunk type 5 (offset 2) or 3 (offset 4)."""
    if len(raw) <= byte_offset:
        return ""
    code = raw[byte_offset]
    if code in (ord("L"), ord("l")):
        return "L"
    if code in (ord("R"), ord("r")):
        return "R"
    return ""


def parse_pdb(pdb_path: Path, pat_folder: str = "") -> PatientMetadata:
    """Parse latest patient/animal metadata record from a HEYEX .pdb file in read-only mode."""
    meta = PatientMetadata(
        pat_folder=pat_folder or pdb_path.parent.name,
        source_type="heyex_nas",
        source_path=str(pdb_path.parent),
    )
    stem = pdb_path.stem
    if stem.isdigit():
        meta.patient_db_id = int(stem)

    try:
        with open(pdb_path, "rb") as f:
            byte_skip, entries = _read_directory_chunks(f)
            for start, _size, pat_id, _study, _series, _slice_id, ctype in entries:
                if ctype != 9:
                    continue
                try:
                    f.seek(start + byte_skip)
                    raw_chunk = f.read(60)
                    if len(raw_chunk) < 60:
                        continue
                    chunk = e2e_binary.chunk_structure.parse(raw_chunk)
                    if chunk.type != 9:
                        continue
                    raw_pat = f.read(127)
                    if len(raw_pat) < 127:
                        continue
                    first_name, surname, _title, dob, sex, patient_id = _parse_patient_chunk_9(
                        raw_pat
                    )
                    # Entries are sorted chronologically; do NOT break so newer appended records win.
                    meta.patient_db_id = chunk.patient_db_id or pat_id or meta.patient_db_id
                    meta.first_name = first_name
                    meta.surname = surname
                    meta.patient_id = patient_id
                    meta.sex = sex
                    meta.dob = dob
                except Exception:
                    # Isolate per-chunk failures so one malformed record never drops later updates.
                    continue
    except Exception:
        # Never fail indexing on a single corrupted/locked .pdb; keep folder fallback metadata.
        pass

    return meta


def parse_edb(edb_path: Path) -> EDBStudyData:
    """Extract contours, B-scan metadata, latest patient record, and updated laterality from .edb/.e2e.

    HEYEX stores initial series laterality in chunk 11, which is NOT rewritten when an operator
    later corrects OD <-> OS; instead HEYEX appends updated chunk 5 (offset 2) and chunk 3
    (offset 4) entries at higher file offsets. Reading all entries in chronological offset order
    and prioritizing chunk 5 -> chunk 3 -> chunk 11 guarantees the corrected eye is always shown.
    """
    result = EDBStudyData(edb_path=edb_path)
    lat_from_c11: dict[str, str] = {}
    lat_from_c3: dict[str, str] = {}
    lat_from_c5: dict[str, str] = {}
    try:
        with open(edb_path, "rb") as f:
            byte_skip, entries = _read_directory_chunks(f)
            for start, _size, _pat, _study, _series, _slice, ctype in entries:
                if ctype not in (3, 5, 9, 11, 10004, 10019):
                    continue
                try:
                    f.seek(start + byte_skip)
                    raw_chunk = f.read(60)
                    if len(raw_chunk) < 60:
                        continue
                    chunk = e2e_binary.chunk_structure.parse(raw_chunk)
                    vkey = f"{chunk.patient_db_id}_{chunk.study_id}_{chunk.series_id}"
                    slice_idx = chunk.slice_id // 2

                    if chunk.type == 10019:
                        raw_c = f.read(16)
                        if len(raw_c) < 16:
                            continue
                        cd = e2e_binary.contour_structure.parse(raw_c)
                        if cd.width > 0:
                            buf = f.read(cd.width * 4)
                            if len(buf) == cd.width * 4:
                                vals = np.frombuffer(buf, dtype=np.float32).copy()
                                vals[(vals < 1e-9) | (vals >= _FLOAT32_MAX * 0.99)] = np.nan
                                # Chronological order: overwrite if valid data or not yet set
                                existing = result.contours[vkey][cd.id].get(slice_idx)
                                if existing is None or np.any(~np.isnan(vals)):
                                    result.contours[vkey][cd.id][slice_idx] = vals
                    elif chunk.type == 10004:
                        raw_bm = f.read(104)
                        if len(raw_bm) < 104:
                            continue
                        bm = e2e_binary.bscan_metadata.parse(raw_bm)
                        scaley = (
                            float(bm.scaley) if bm.scaley and bm.scaley > 0 else DEFAULT_SCALEY_MM
                        )
                        rec = BScanMetaRecord(
                            img_size_x=int(bm.imgSizeX),
                            img_size_y=int(bm.imgSizeY),
                            scaley_mm=scaley,
                            pos=(float(bm.posX1), float(bm.posY1), float(bm.posX2), float(bm.posY2)),
                            acquisition_date=parse_windows_filetime(int(bm.acquisitionTime)),
                            num_images=int(bm.numImages),
                        )
                        result.bscan_meta[vkey][slice_idx] = rec
                    elif chunk.type == 11:
                        raw_lat = f.read(20)
                        if len(raw_lat) < 20:
                            continue
                        lat = e2e_binary.lat_structure.parse(raw_lat)
                        lat_str = _clean_text(lat.laterality).upper()
                        if lat_str in ("L", "R"):
                            lat_from_c11[vkey] = lat_str
                    elif chunk.type == 5:
                        lat_str = _parse_chunk_laterality_byte(f.read(4), 2)
                        if lat_str:
                            lat_from_c5[vkey] = lat_str
                    elif chunk.type == 3:
                        lat_str = _parse_chunk_laterality_byte(f.read(6), 4)
                        if lat_str:
                            lat_from_c3[vkey] = lat_str
                    elif chunk.type == 9:
                        raw_pat = f.read(127)
                        if len(raw_pat) < 127:
                            continue
                        first_name, surname, _title, dob, sex, patient_id = _parse_patient_chunk_9(
                            raw_pat
                        )
                        result.latest_patient = PatientMetadata(
                            patient_db_id=chunk.patient_db_id or None,
                            first_name=first_name,
                            surname=surname,
                            patient_id=patient_id,
                            sex=sex,
                            dob=dob,
                            source_type="e2e",
                            source_path=str(edb_path),
                        )
                except Exception:
                    # Isolate per-chunk failures so one malformed chunk never aborts the rest of the file.
                    continue
    except Exception:
        pass

    # Merge resolved lateralities: latest chunk 5 > latest chunk 3 > chunk 11
    for vk in set(lat_from_c11) | set(lat_from_c3) | set(lat_from_c5):
        resolved = lat_from_c5.get(vk) or lat_from_c3.get(vk) or lat_from_c11.get(vk)
        if resolved:
            result.laterality[vk] = resolved

    return result


def read_sdb_quick_info(sdb_path: Path) -> SDBQuickInfo:
    """Inspect .sdb chunk headers (no pixel decompression) to accurately count OCT slices & fundus."""
    info = SDBQuickInfo(sdb_path=sdb_path)
    try:
        with open(sdb_path, "rb") as f:
            byte_skip, entries = _read_directory_chunks(f)
            oct_slice_ids: set[int] = set()
            for start, _size, pat_id, study_id, series_id, slice_id, ctype in entries:
                if not info.volume_key and series_id > 0:
                    info.patient_db_id = pat_id
                    info.study_id = study_id
                    info.series_id = series_id
                    info.volume_key = f"{pat_id}_{study_id}_{series_id}"
                if ctype != 1073741824:
                    continue
                f.seek(start + byte_skip)
                raw_chunk = f.read(60)
                if len(raw_chunk) < 60:
                    continue
                chunk = e2e_binary.chunk_structure.parse(raw_chunk)
                if chunk.ind == 0:
                    info.has_fundus = True
                elif chunk.ind == 1:
                    oct_slice_ids.add(max(0, slice_id // 2))
                    if info.width == 0 or info.height == 0:
                        raw_img = f.read(20)
                        if len(raw_img) == 20:
                            im = e2e_binary.image_structure.parse(raw_img)
                            info.width = int(im.width)
                            info.height = int(im.height)
            info.num_slices = len(oct_slice_ids)
            info.has_oct = info.num_slices > 0
    except Exception:
        pass
    return info


def resolve_slice_indices(
    num_slices: int,
    bmeta_map: dict[int, BScanMetaRecord] | None = None,
    contour_map: dict[int, dict[int, np.ndarray]] | None = None,
) -> list[int]:
    """Map dense loaded slice positions [0..num_slices-1] to original HEYEX slice indices.

    Standard full volumes use contiguous indices ``0..num_slices-1``. When HEYEX exports a
    single B-scan (or sparse subset) from a multi-slice series, the file retains its original
    ``slice_id // 2`` (e.g. ``1`` or ``2``) while ``oct-converter`` loads ``vol.volume``
    densely as ``[0..num_slices-1]``. Aligning via the sorted present slice keys restores
    both ILM/BM contours and SLO scan-line overlays without altering contiguous volumes.
    """
    if num_slices <= 0:
        return []
    if bmeta_map:
        bkeys = sorted(k for k in bmeta_map if k >= 0)
        if len(bkeys) == num_slices:
            return bkeys
    if contour_map:
        ckeys = sorted(
            {
                k
                for sdict in contour_map.values()
                for k, arr in sdict.items()
                if k >= 0 and arr is not None and np.any(~np.isnan(arr))
            }
        )
        if len(ckeys) == num_slices:
            return ckeys
    return list(range(num_slices))


def build_contour_set_from_dict(
    contour_map: dict[int, dict[int, np.ndarray]] | None,
    num_slices: int,
    slice_indices: list[int] | None = None,
) -> ContourSet:
    """Convert `{contour_id: {slice_idx: array}}` into a normalized `ContourSet`."""
    if not contour_map or num_slices <= 0:
        return ContourSet(ilm=[None] * num_slices, bm=[None] * num_slices, source="none")

    indices = (
        slice_indices
        if slice_indices is not None and len(slice_indices) == num_slices
        else resolve_slice_indices(num_slices, contour_map=contour_map)
    )
    orig_to_dense = {orig: dense for dense, orig in enumerate(indices)}

    ilm: list[np.ndarray | None] = [None] * num_slices
    bm: list[np.ndarray | None] = [None] * num_slices
    extras: dict[str, list[np.ndarray | None]] = {}

    for cid, slice_dict in sorted(contour_map.items()):
        arr_list: list[np.ndarray | None] = [None] * num_slices
        any_valid = False
        for s_idx, arr in slice_dict.items():
            dense_idx = orig_to_dense.get(s_idx)
            if dense_idx is not None and arr is not None:
                arr_list[dense_idx] = arr.astype(np.float32, copy=True)
                if np.any(~np.isnan(arr)):
                    any_valid = True
        if cid == 0:
            ilm = arr_list
        elif cid == 1:
            bm = arr_list
        elif any_valid:
            extras[f"contour{cid}"] = arr_list

    cset = ContourSet(ilm=ilm, bm=bm, extra_contours=extras, source="heyex")
    if not cset.has_valid_retinal_bounds():
        cset.source = "none"
    return cset


def _read_e2e_via_local_copy(path: Path) -> tuple[list, list]:
    """Read an .sdb or .e2e file with a single sequential read into a local temp file.

    This avoids keeping long-lived handles open on SMB/NAS shares and turns hundreds of
    small random seeks during oct-converter parsing into fast local disk reads.
    """
    raw_bytes = path.read_bytes()
    with tempfile.TemporaryDirectory(prefix="octopy_ro_") as tmpdir:
        local_copy = Path(tmpdir) / path.name
        local_copy.write_bytes(raw_bytes)
        reader = E2E(local_copy)
        volumes = reader.read_oct_volume()
        try:
            fundus_images = reader.read_fundus_image()
        except Exception:
            fundus_images = []
        return volumes, fundus_images


def load_sdb_series(
    sdb_path: Path,
    edb_data: EDBStudyData | None,
    patient: PatientMetadata,
    summary: SeriesSummary | None = None,
) -> OCTSeriesData | None:
    """Load an OCT series from a HEYEX .sdb file (read-only) joined with its .edb metadata."""
    volumes, fundus_images = _read_e2e_via_local_copy(sdb_path)
    if not volumes:
        return None

    vol = volumes[0]
    raw_slices = [np.asarray(s, dtype=np.float32) for s in (vol.volume or [])]
    if not raw_slices:
        return None

    vkey = vol.volume_id or (summary.volume_key if summary else sdb_path.stem)
    num_slices = len(raw_slices)
    height, width = raw_slices[0].shape[:2]

    # Join contours, scaley, laterality, timestamps, and scan positions from .edb
    bmeta_map = edb_data.bscan_meta.get(vkey, {}) if edb_data else {}
    contour_map = edb_data.contours.get(vkey, {}) if edb_data else {}
    laterality = (edb_data.laterality.get(vkey, "") if edb_data else "") or (vol.laterality or "")
    slice_indices = resolve_slice_indices(num_slices, bmeta_map, contour_map)
    orig_to_dense = {orig: dense for dense, orig in enumerate(slice_indices)}

    scaley_mm = DEFAULT_SCALEY_MM
    acq_date = vol.acquisition_date
    positions: list[tuple[float, float, float, float] | None] = [None] * num_slices
    for s_idx, rec in bmeta_map.items():
        if rec.scaley_mm > 0:
            scaley_mm = rec.scaley_mm
        if acq_date is None and rec.acquisition_date is not None:
            acq_date = rec.acquisition_date
        dense_idx = orig_to_dense.get(s_idx)
        if dense_idx is not None:
            positions[dense_idx] = rec.pos

    pixel_spacing = (
        list(vol.pixel_spacing)
        if getattr(vol, "pixel_spacing", None) and len(vol.pixel_spacing) >= 2
        else [DEFAULT_SCALEX_MM, scaley_mm, DEFAULT_SLICE_THICKNESS_MM]
    )
    pixel_spacing[1] = scaley_mm

    contours = build_contour_set_from_dict(contour_map, num_slices, slice_indices=slice_indices)
    contour_ids = sorted(
        cid
        for cid, sdict in contour_map.items()
        if any(arr is not None and np.any(~np.isnan(arr)) for arr in sdict.values())
    )

    fundus_img = None
    fundus_spacing = None
    if fundus_images and getattr(fundus_images[0], "image", None) is not None:
        fundus_img = np.asarray(fundus_images[0].image)
        if getattr(fundus_images[0], "pixel_spacing", None):
            fundus_spacing = list(fundus_images[0].pixel_spacing)

    if summary is None:
        parts = vkey.split("_")
        summary = SeriesSummary(
            volume_key=vkey,
            study_id=int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None,
            series_id=int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else None,
            laterality=laterality,
            num_slices=num_slices,
            width=width,
            height=height,
            scaley_mm=scaley_mm,
            acquisition_date=acq_date,
            has_oct=True,
            has_fundus=fundus_img is not None,
            has_contours=contours.has_valid_retinal_bounds(),
            contour_ids=contour_ids,
            sdb_path=sdb_path,
            edb_path=edb_data.edb_path if edb_data else None,
            source_label=sdb_path.name,
        )
    else:
        summary = SeriesSummary(
            volume_key=vkey,
            study_id=summary.study_id,
            series_id=summary.series_id,
            laterality=laterality or summary.laterality,
            num_slices=num_slices,
            width=width,
            height=height,
            scaley_mm=scaley_mm,
            acquisition_date=acq_date or summary.acquisition_date,
            has_oct=True,
            has_fundus=fundus_img is not None,
            has_contours=contours.has_valid_retinal_bounds(),
            contour_ids=contour_ids or summary.contour_ids,
            sdb_path=sdb_path,
            edb_path=edb_data.edb_path if edb_data else summary.edb_path,
            source_label=sdb_path.name,
        )

    return OCTSeriesData(
        patient=patient,
        summary=summary,
        slices=raw_slices,
        pixel_spacing=pixel_spacing,
        contours=contours,
        fundus_image=fundus_img,
        fundus_spacing=fundus_spacing,
        bscan_positions=positions,
        source_file_path=sdb_path,
    )


def list_canonical_files(directory: Path) -> tuple[list[Path], list[Path], list[Path]]:
    """Return sorted canonical (.pdb, .edb, .sdb) paths inside a .pat folder (strictly read-only)."""
    pdbs: list[Path] = []
    edbs: list[Path] = []
    sdbs: list[Path] = []
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if not entry.is_file():
                    continue
                name = entry.name
                if is_canonical_pdb(name):
                    pdbs.append(Path(entry.path))
                elif is_canonical_edb(name):
                    edbs.append(Path(entry.path))
                elif is_canonical_sdb(name):
                    sdbs.append(Path(entry.path))
    except OSError:
        return [], [], []

    return sorted(pdbs), sorted(edbs), sorted(sdbs)
