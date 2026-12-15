"""Scalable, strictly read-only HEYEX NAS patients/ indexer with date-window pre-filtering and local SQLite cache.

Safety invariant:
    - The HEYEX patients/ directory is NEVER written to, modified, or locked.
    - The local metadata cache lives strictly inside the user's local app-data folder.
    - Date-window pre-filtering checks top-level *.pat folder mtime before entering any
      subfolder, eliminating thousands of redundant SMB round-trips on large NAS shares.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import numpy as np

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


CURRENT_PDB_PARSER_VERSION = 2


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
                    pat_mtime_ns INTEGER DEFAULT 0,
                    parser_version INTEGER DEFAULT 1,
                    PRIMARY KEY (nas_root, pat_folder)
                )
                """
            )
            # Seamless schema upgrade for pre-existing local cache databases
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(pat_index)").fetchall()}
            if "pat_mtime_ns" not in cols:
                conn.execute("ALTER TABLE pat_index ADD COLUMN pat_mtime_ns INTEGER DEFAULT 0")
            if "parser_version" not in cols:
                conn.execute("ALTER TABLE pat_index ADD COLUMN parser_version INTEGER DEFAULT 1")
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
                r.pat_mtime_ns,
                CURRENT_PDB_PARSER_VERSION,
            )
            for r in records
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO pat_index (
                    nas_root, pat_folder, pdb_filename, pdb_mtime_ns, pdb_size,
                    patient_db_id, first_name, surname, patient_id, sex, dob,
                    edb_count, sdb_count, pat_mtime_ns, parser_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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


def _record_from_cache_row(pat_dir: Path, row: dict, pat_mtime_ns: int = 0) -> NASPatientRecord:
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
        pat_mtime_ns=int(pat_mtime_ns or row.get("pat_mtime_ns") or 0),
    )


def _cache_row_missing_name(cached: dict | None) -> bool:
    """Return True when a legacy cache row (parser_version < current) has a .pdb but blank names.

    Self-heals rows cached by pre-v3.1.1 versions that failed to decode non-ASCII
    (Windows-1252 / Latin-1) HEYEX patient names exactly once, while preserving
    zero-SMB-call cache hits for genuinely nameless/placeholder .pdb files thereafter.
    """
    if not cached:
        return False
    if int(cached.get("parser_version") or 1) >= CURRENT_PDB_PARSER_VERSION:
        return False
    if not str(cached.get("pdb_filename") or "").strip():
        return False
    return not (
        str(cached.get("first_name") or "").strip()
        or str(cached.get("surname") or "").strip()
        or str(cached.get("patient_id") or "").strip()
    )


def _read_single_pat_folder(
    folder_name: str,
    pat_dir: Path,
    pat_mtime_ns: int,
    cached: dict | None,
) -> tuple[NASPatientRecord, bool]:
    """Read one *.pat folder (strictly read-only). Returns (record, was_dirty)."""
    pdbs, edbs, sdbs = list_canonical_files(pat_dir)
    pdb_path = pdbs[0] if pdbs else None
    pdb_name = pdb_path.name if pdb_path else ""
    try:
        st = pdb_path.stat() if pdb_path else None
        mtime_ns = int(st.st_mtime_ns) if st else 0
        size = int(st.st_size) if st else 0
    except OSError:
        mtime_ns, size = 0, 0

    if (
        cached is not None
        and not _cache_row_missing_name(cached)
        and cached["pdb_filename"] == pdb_name
        and int(cached["pdb_mtime_ns"]) == mtime_ns
        and int(cached["pdb_size"]) == size
        and int(cached["edb_count"]) == len(edbs)
        and int(cached["sdb_count"]) == len(sdbs)
    ):
        rec = _record_from_cache_row(pat_dir, cached, pat_mtime_ns=pat_mtime_ns)
        # Mark dirty only if we need to backfill pat_mtime_ns into legacy cache rows
        needs_mtime_update = int(cached.get("pat_mtime_ns") or 0) != pat_mtime_ns
        return rec, needs_mtime_update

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
        pat_mtime_ns=pat_mtime_ns,
    )
    return rec, True


def scan_patients_directory(
    patients_dir: str | Path,
    cache: NASIndexCache | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
    batch_cb: Callable[[list[NASPatientRecord]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    force_refresh: bool = False,
    batch_size: int = 25,
    days_limit: int | None = None,
    total_found_cb: Callable[[int, int], None] | None = None,
    max_workers: int = 6,
) -> list[NASPatientRecord]:
    """Scan a HEYEX patients/ directory read-only with optional date-window pre-filtering.

    Performance optimizations for large SMB/CIFS shares (hundreds–thousands of *.pat folders):
    1. Top-level `os.scandir` reads folder `mtime` once; when `days_limit` is set (e.g. 30 days),
       older folders are skipped immediately without ever opening or listing their contents.
    2. Folders whose `pat_mtime_ns` matches the local SQLite cache are served in zero SMB
       subfolder calls.
    3. Uncached folders are read concurrently across a small read-only worker pool and emitted
       in newest-first order.
    """
    root = Path(patients_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"HEYEX patients directory not found: {root}")

    cutoff_ns = 0
    if days_limit is not None and days_limit > 0:
        cutoff_ns = int((time.time() - days_limit * 86400.0) * 1e9)

    all_pat_names: set[str] = set()
    matched_entries: list[tuple[str, Path, int]] = []
    with os.scandir(root) as it:
        for entry in it:
            if not (entry.is_dir() and is_canonical_pat(entry.name)):
                continue
            all_pat_names.add(entry.name)
            try:
                pat_mtime_ns = int(entry.stat().st_mtime_ns)
            except OSError:
                pat_mtime_ns = 0
            if cutoff_ns > 0 and pat_mtime_ns < cutoff_ns:
                continue
            matched_entries.append((entry.name, Path(entry.path), pat_mtime_ns))

    # Most recently modified animals first so active studies appear immediately at top
    matched_entries.sort(key=lambda item: (-item[2], item[0].lower()))
    total = len(matched_entries)
    if total_found_cb:
        total_found_cb(total, len(all_pat_names))

    cached_map = {} if (cache is None or force_refresh) else cache.load_root_map(root)

    # Split into zero-SMB-call cache hits vs folders needing .pdb reads
    fast_hits: list[NASPatientRecord] = []
    to_read: list[tuple[str, Path, int, dict | None]] = []

    for folder_name, pat_dir, pat_mtime_ns in matched_entries:
        cached = cached_map.get(folder_name)
        pdb_fresh = False
        if (
            not force_refresh
            and cached is not None
            and not _cache_row_missing_name(cached)
            and pat_mtime_ns > 0
            and int(cached.get("pat_mtime_ns") or 0) == pat_mtime_ns
        ):
            # On Windows NTFS / SMB, editing an existing .pdb in-place updates pdb_mtime_ns
            # without bumping the parent *.pat directory mtime. Verify the cached .pdb stat.
            pdb_fname = str(cached.get("pdb_filename") or "")
            if pdb_fname:
                try:
                    st = (pat_dir / pdb_fname).stat()
                    pdb_fresh = (
                        int(st.st_mtime_ns) == int(cached.get("pdb_mtime_ns") or 0)
                        and int(st.st_size) == int(cached.get("pdb_size") or 0)
                    )
                except OSError:
                    pdb_fresh = False
            else:
                pdb_fresh = True

        if pdb_fresh and cached is not None:
            fast_hits.append(_record_from_cache_row(pat_dir, cached, pat_mtime_ns=pat_mtime_ns))
        else:
            to_read.append((folder_name, pat_dir, pat_mtime_ns, cached))

    all_records: list[NASPatientRecord] = []
    dirty_cache: list[NASPatientRecord] = []
    processed = 0

    # Emit fast cache hits immediately in clean batches
    if fast_hits:
        all_records.extend(fast_hits)
        processed += len(fast_hits)
        if batch_cb:
            for start in range(0, len(fast_hits), max(batch_size, 100)):
                batch_cb(fast_hits[start : start + max(batch_size, 100)])
        if progress_cb:
            progress_cb(processed, total)

    # Read uncached/changed folders concurrently (bounded small thread pool for SMB safety)
    pending_emit: list[NASPatientRecord] = []
    if to_read and not (cancel_check and cancel_check()):
        workers = max(1, min(max_workers, len(to_read)))
        if workers == 1:
            for folder_name, pat_dir, pat_mtime_ns, cached in to_read:
                if cancel_check and cancel_check():
                    break
                rec, dirty = _read_single_pat_folder(folder_name, pat_dir, pat_mtime_ns, cached)
                all_records.append(rec)
                pending_emit.append(rec)
                if dirty:
                    dirty_cache.append(rec)
                processed += 1
                if len(pending_emit) >= batch_size:
                    if batch_cb:
                        batch_cb(pending_emit)
                    pending_emit = []
                if progress_cb:
                    progress_cb(processed, total)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [
                    pool.submit(_read_single_pat_folder, fn, pd, mt, cd)
                    for fn, pd, mt, cd in to_read
                ]
                for fut in as_completed(futures):
                    if cancel_check and cancel_check():
                        for rem in futures:
                            rem.cancel()
                        break
                    rec, dirty = fut.result()
                    all_records.append(rec)
                    pending_emit.append(rec)
                    if dirty:
                        dirty_cache.append(rec)
                    processed += 1
                    if len(pending_emit) >= batch_size:
                        if batch_cb:
                            batch_cb(pending_emit)
                        pending_emit = []
                    if progress_cb:
                        progress_cb(processed, total)

    if pending_emit and batch_cb:
        batch_cb(pending_emit)

    # Keep final return list sorted newest-first consistently
    all_records.sort(key=lambda r: (-r.pat_mtime_ns, r.pat_folder.lower()))

    if cache is not None and not (cancel_check and cancel_check()):
        if dirty_cache:
            cache.upsert_records(root, dirty_cache)
        # Only prune folders that genuinely no longer exist on the NAS (never prune outside date window!)
        cache.prune_missing(root, all_pat_names)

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
        for vkey in (
            set(edata.bscan_meta.keys())
            | set(edata.contours.keys())
            | set(edata.laterality.keys())
        ):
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

        # Fallback to .sdb mtime only if .edb acquisitionTime was absent
        if acq_date is None:
            try:
                acq_date = datetime.fromtimestamp(sdb_path.stat().st_mtime)
            except OSError:
                acq_date = None

        # Valid retinal contours require non-NaN entries in both contour0 (ILM) and contour1 (BM)
        valid_ids: list[int] = []
        has_c0 = False
        has_c1 = False
        for cid, sdict in contour_map.items():
            if any(
                arr is not None and arr.size > 0 and bool((~np.isnan(arr)).any())
                for arr in sdict.values()
            ):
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

    # Sort OCT series first (chronologically newest-first, segmented first), then fundus-only
    summaries.sort(
        key=lambda s: (
            not s.has_oct,
            -(s.acquisition_date.timestamp() if s.acquisition_date else 0.0),
            not s.has_contours,
            s.study_id or 0,
            s.series_id or 0,
        )
    )
    return summaries, edb_by_path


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
