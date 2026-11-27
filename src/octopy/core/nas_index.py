"""Scalable, strictly read-only HEYEX NAS patients/ indexer with local SQLite metadata cache.

Safety invariant:
    - The HEYEX patients/ directory is NEVER written to, modified, or locked.
    - The local metadata cache lives strictly inside the user's local app-data folder
      (e.g. %LOCALAPPDATA%\\OCToPy\\nas_cache.sqlite3 on Windows, ~/Library/Application Support/OCToPy
      on macOS, ~/.local/share/OCToPy on Linux).
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

from octopy.core.heyex_binary import (
    EDBStudyData,
    is_canonical_pat,
    list_canonical_files,
    load_sdb_series,
    parse_edb,
    parse_pdb,
    read_sdb_quick_info,
)
from octopy.core.models import (
    DEFAULT_SCALEY_MM,
    NASPatientRecord,
    OCTSeriesData,
    PatientMetadata,
    SeriesSummary,
)


def default_local_cache_path() -> Path:
    """Return a cross-platform local-only path for the SQLite NAS index cache."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    elif os.uname().sysname == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    cache_dir = base / "OCToPy"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / "nas_cache.sqlite3"


class NASIndexCache:
    """Local SQLite metadata cache for HEYEX *.pat directories (never stored on the NAS)."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or default_local_cache_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pat_index (
                    nas_root TEXT NOT NULL,
                    pat_folder TEXT NOT NULL,
                    pdb_filename TEXT NOT NULL,
                    pdb_mtime_ns INTEGER NOT NULL,
                    pdb_size INTEGER NOT NULL,
                    patient_db_id INTEGER,
                    first_name TEXT,
                    surname TEXT,
                    patient_id TEXT,
                    sex TEXT,
                    dob TEXT,
                    edb_count INTEGER DEFAULT 0,
                    sdb_count INTEGER DEFAULT 0,
                    PRIMARY KEY (nas_root, pat_folder)
                )
                """
            )
            conn.commit()

    def load_root_map(self, nas_root: Path) -> dict[str, dict]:
        root_key = str(nas_root.resolve())
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM pat_index WHERE nas_root = ?",
                (root_key,),
            ).fetchall()
        return {row["pat_folder"]: dict(row) for row in rows}

    def upsert_records(self, nas_root: Path, records: list[NASPatientRecord]) -> None:
        if not records:
            return
        root_key = str(nas_root.resolve())
        payload = [
            (
                root_key,
                r.pat_folder,
                r.pdb_filename,
                r.pdb_mtime_ns,
                r.pdb_size,
                r.patient.patient_db_id,
                r.patient.first_name,
                r.patient.surname,
                r.patient.patient_id,
                r.patient.sex,
                r.patient.dob_str,
                r.edb_count,
                r.sdb_count,
            )
            for r in records
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO pat_index (
                    nas_root, pat_folder, pdb_filename, pdb_mtime_ns, pdb_size,
                    patient_db_id, first_name, surname, patient_id, sex, dob,
                    edb_count, sdb_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
            conn.commit()

    def prune_missing(self, nas_root: Path, active_folders: set[str]) -> None:
        root_key = str(nas_root.resolve())
        existing = set(self.load_root_map(nas_root).keys())
        stale = existing - active_folders
        if not stale:
            return
        with self._connect() as conn:
            conn.executemany(
                "DELETE FROM pat_index WHERE nas_root = ? AND pat_folder = ?",
                [(root_key, folder) for folder in stale],
            )
            conn.commit()

    def clear_root(self, nas_root: Path | None = None) -> None:
        with self._connect() as conn:
            if nas_root is None:
                conn.execute("DELETE FROM pat_index")
            else:
                conn.execute("DELETE FROM pat_index WHERE nas_root = ?", (str(nas_root.resolve()),))
            conn.commit()


def _record_from_cache_row(pat_dir: Path, row: dict) -> NASPatientRecord:
    patient = PatientMetadata(
        patient_db_id=row["patient_db_id"],
        pat_folder=row["pat_folder"],
        first_name=row["first_name"] or "",
        surname=row["surname"] or "",
        patient_id=row["patient_id"] or "",
        sex=row["sex"] or "",
        dob=row["dob"] or None,
        source_type="heyex_nas",
        source_path=str(pat_dir),
    )
    return NASPatientRecord(
        pat_dir=pat_dir,
        pat_folder=row["pat_folder"],
        pdb_filename=row["pdb_filename"],
        pdb_mtime_ns=int(row["pdb_mtime_ns"]),
        pdb_size=int(row["pdb_size"]),
        patient=patient,
        edb_count=int(row["edb_count"] or 0),
        sdb_count=int(row["sdb_count"] or 0),
    )


def scan_patients_directory(
    patients_dir: str | Path,
    cache: NASIndexCache | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    batch_cb: Callable[[list[NASPatientRecord]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    force_refresh: bool = False,
    batch_size: int = 25,
) -> list[NASPatientRecord]:
    """Scan a HEYEX patients/ directory read-only, using local cache for instant repeat loads."""
    root = Path(patients_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"HEYEX patients directory not found: {root}")

    pat_entries: list[tuple[str, Path]] = []
    with os.scandir(root) as it:
        for entry in it:
            if entry.is_dir() and is_canonical_pat(entry.name):
                pat_entries.append((entry.name, Path(entry.path)))
    pat_entries.sort(key=lambda pair: pair[0].lower())

    total = len(pat_entries)
    cached_map = {} if (cache is None or force_refresh) else cache.load_root_map(root)

    all_records: list[NASPatientRecord] = []
    pending_emit: list[NASPatientRecord] = []
    dirty_cache: list[NASPatientRecord] = []

    for idx, (folder_name, pat_dir) in enumerate(pat_entries, start=1):
        if cancel_check and cancel_check():
            break

        pdbs, edbs, sdbs = list_canonical_files(pat_dir)
        pdb_path = pdbs[0] if pdbs else None
        pdb_name = pdb_path.name if pdb_path else ""
        try:
            st = pdb_path.stat() if pdb_path else None
            mtime_ns = int(st.st_mtime_ns) if st else 0
            size = int(st.st_size) if st else 0
        except OSError:
            mtime_ns, size = 0, 0

        cached = cached_map.get(folder_name)
        if (
            cached is not None
            and cached["pdb_filename"] == pdb_name
            and int(cached["pdb_mtime_ns"]) == mtime_ns
            and int(cached["pdb_size"]) == size
            and int(cached["edb_count"]) == len(edbs)
            and int(cached["sdb_count"]) == len(sdbs)
        ):
            rec = _record_from_cache_row(pat_dir, cached)
        else:
            if pdb_path is not None:
                patient = parse_pdb(pdb_path, pat_folder=folder_name)
            else:
                patient = PatientMetadata(
                    pat_folder=folder_name,
                    source_type="heyex_nas",
                    source_path=str(pat_dir),
                )
            rec = NASPatientRecord(
                pat_dir=pat_dir,
                pat_folder=folder_name,
                pdb_filename=pdb_name,
                pdb_mtime_ns=mtime_ns,
                pdb_size=size,
                patient=patient,
                edb_count=len(edbs),
                sdb_count=len(sdbs),
            )
            dirty_cache.append(rec)

        all_records.append(rec)
        pending_emit.append(rec)

        if len(pending_emit) >= batch_size:
            if batch_cb:
                batch_cb(pending_emit)
            pending_emit = []
        if progress_cb:
            progress_cb(idx, total)

    if pending_emit and batch_cb:
        batch_cb(pending_emit)

    if cache is not None and not (cancel_check and cancel_check()):
        if dirty_cache:
            cache.upsert_records(root, dirty_cache)
        cache.prune_missing(root, {name for name, _ in pat_entries})

    return all_records


def list_patient_series(
    pat_dir: Path,
    patient: PatientMetadata | None = None,
) -> tuple[list[SeriesSummary], dict[Path, EDBStudyData]]:
    """Lazily inspect canonical .edb and .sdb headers for a single *.pat folder (read-only)."""
    _pdbs, edbs, sdbs = list_canonical_files(pat_dir)
    edb_by_path: dict[Path, EDBStudyData] = {}
    edb_by_vkey: dict[str, EDBStudyData] = {}

    for edb_path in edbs:
        edata = parse_edb(edb_path)
        edb_by_path[edb_path] = edata
        for vkey in set(edata.bscan_meta.keys()) | set(edata.contours.keys()) | set(edata.laterality.keys()):
            edb_by_vkey[vkey] = edata

    summaries: list[SeriesSummary] = []
    for sdb_path in sdbs:
        quick = read_sdb_quick_info(sdb_path)
        vkey = quick.volume_key or sdb_path.stem
        edata = edb_by_vkey.get(vkey)

        bmeta_map = edata.bscan_meta.get(vkey, {}) if edata else {}
        contour_map = edata.contours.get(vkey, {}) if edata else {}
        laterality = edata.laterality.get(vkey, "") if edata else ""

        width = quick.width
        height = quick.height
        scaley_mm = DEFAULT_SCALEY_MM
        acq_date = None
        for rec in bmeta_map.values():
            if rec.img_size_x > 0:
                width = rec.img_size_x
            if rec.img_size_y > 0:
                height = rec.img_size_y
            if rec.scaley_mm > 0:
                scaley_mm = rec.scaley_mm
            if acq_date is None and rec.acquisition_date is not None:
                acq_date = rec.acquisition_date

        # Valid retinal contours require non-NaN entries in both contour0 (ILM) and contour1 (BM)
        valid_ids: list[int] = []
        has_c0 = False
        has_c1 = False
        for cid, sdict in contour_map.items():
            if any(arr is not None and bool(arr.size > 0) and bool((~arr_isnan(arr)).any()) for arr in sdict.values()):
                valid_ids.append(cid)
                if cid == 0:
                    has_c0 = True
                elif cid == 1:
                    has_c1 = True

        summaries.append(
            SeriesSummary(
                volume_key=vkey,
                study_id=quick.study_id,
                series_id=quick.series_id,
                laterality=laterality,
                num_slices=quick.num_slices,
                width=width,
                height=height,
                scaley_mm=scaley_mm,
                acquisition_date=acq_date,
                has_oct=quick.has_oct,
                has_fundus=quick.has_fundus,
                has_contours=has_c0 and has_c1,
                contour_ids=sorted(valid_ids),
                sdb_path=sdb_path,
                edb_path=edata.edb_path if edata else None,
                source_label=sdb_path.name,
            )
        )

    # Sort OCT series first (segmented first), then fundus-only series
    summaries.sort(key=lambda s: (not s.has_oct, not s.has_contours, s.study_id or 0, s.series_id or 0))
    return summaries, edb_by_path


def arr_isnan(arr):
    import numpy as np

    return np.isnan(arr)


def load_series_from_summary(
    summary: SeriesSummary,
    patient: PatientMetadata,
    edb_cache: dict[Path, EDBStudyData] | None = None,
) -> OCTSeriesData | None:
    """Load full OCT pixels + contours for a chosen `SeriesSummary` from a HEYEX .pat folder."""
    if summary.sdb_path is None:
        return None
    edata = None
    if summary.edb_path is not None:
        if edb_cache is not None and summary.edb_path in edb_cache:
            edata = edb_cache[summary.edb_path]
        else:
            edata = parse_edb(summary.edb_path)
    return load_sdb_series(summary.sdb_path, edata, patient, summary=summary)
