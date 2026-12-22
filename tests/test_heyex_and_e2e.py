"""Unit tests for E2E loading, HEYEX canonical filtering, date helpers, and read-only NAS cache."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

from octopy.core.e2e_reader import load_e2e_file
from octopy.core.heyex_binary import (
    is_canonical_edb,
    is_canonical_pat,
    is_canonical_pdb,
    is_canonical_sdb,
    list_canonical_files,
    parse_heyex_birthdate,
    parse_windows_filetime,
)
from octopy.core.nas_index import NASIndexCache, scan_patients_directory

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DATA_DIR = REPO_ROOT / "sample_data"
SAMPLE_E2E_FILES = [
    SAMPLE_DATA_DIR / "C_T001.E2E",
    SAMPLE_DATA_DIR / "C_T002.E2E",
    SAMPLE_DATA_DIR / "C_T004.E2E",
]


def test_load_bundled_test_e2e() -> None:
    for sample_path in SAMPLE_E2E_FILES:
        assert sample_path.is_file(), f"Bundled sample {sample_path.name} should exist in sample_data/"
        volumes = load_e2e_file(sample_path)
        assert len(volumes) == 1
        vol = volumes[0]
        assert vol.num_slices == 7
        assert vol.summary.width == 1536
        assert vol.summary.height == 496
        assert 3.8 <= vol.scaley_um <= 3.95
        assert vol.summary.has_contours is True
        assert vol.summary.status_badge == "Segmented"
        assert vol.fundus_image is not None
        assert len(vol.bscan_positions) == 7


def test_canonical_filename_filters_reject_backups() -> None:
    assert is_canonical_pat("00000013.pat")
    assert is_canonical_pat("00000007.PAT")
    assert not is_canonical_pat("00000013 (1).pat")
    assert not is_canonical_pat("notes.txt")

    assert is_canonical_pdb("00000004.pdb")
    assert not is_canonical_pdb("00000004 (1).pdb")

    assert is_canonical_edb("00000011.edb")
    assert not is_canonical_edb("00000011 (1).edb")

    assert is_canonical_sdb("00000028.sdb")
    assert not is_canonical_sdb("00000028_copy.sdb")


def test_list_canonical_files_ignores_duplicates(tmp_path: Path) -> None:
    pat_dir = tmp_path / "00000007.pat"
    pat_dir.mkdir()
    for name in [
        "00000007.pdb",
        "00000011.edb",
        "00000011 (1).edb",
        "00000020.sdb",
        "00000028.sdb",
        "Thumbs.db",
    ]:
        (pat_dir / name).write_bytes(b"placeholder")

    pdbs, edbs, sdbs = list_canonical_files(pat_dir)
    assert [p.name for p in pdbs] == ["00000007.pdb"]
    assert [p.name for p in edbs] == ["00000011.edb"]
    assert [p.name for p in sdbs] == ["00000020.sdb", "00000028.sdb"]


def test_date_helpers() -> None:
    # 2014-01-02 approximate Windows FILETIME ticks from real HEYEX .edb
    dt = parse_windows_filetime(130331419516410000)
    assert isinstance(dt, datetime)
    assert dt.year == 2014
    assert parse_windows_filetime(0) is None

    assert parse_heyex_birthdate(20240515) == date(2024, 5, 15)
    assert parse_heyex_birthdate(0) is None


def test_nas_index_cache_strictly_read_only_on_patients_dir(tmp_path: Path) -> None:
    nas_dir = tmp_path / "patients"
    nas_dir.mkdir()
    for pat_name, pdb_name, sdb_count in [
        ("00000001.pat", "00000001.pdb", 2),
        ("00000002.pat", "00000002.pdb", 3),
    ]:
        pdir = nas_dir / pat_name
        pdir.mkdir()
        (pdir / pdb_name).write_bytes(b"not_a_real_pdb_falls_back_gracefully")
        (pdir / "00000010.edb").write_bytes(b"placeholder")
        (pdir / "00000010 (1).edb").write_bytes(b"backup_ignored")
        for idx in range(sdb_count):
            (pdir / f"000000{20 + idx}.sdb").write_bytes(b"placeholder")

    # Record exact snapshot of patients/ before scanning
    def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
        snap: dict[str, tuple[int, int]] = {}
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                fp = Path(dirpath) / fn
                st = fp.stat()
                snap[str(fp.relative_to(root))] = (st.st_size, st.st_mtime_ns)
        return snap

    before = _snapshot(nas_dir)
    cache_path = tmp_path / "local_appdata" / "nas_cache.sqlite3"
    cache = NASIndexCache(cache_path)

    emitted_batches: list[int] = []
    recs1 = scan_patients_directory(
        nas_dir,
        cache=cache,
        batch_cb=lambda b: emitted_batches.append(len(b)),
        batch_size=1,
    )
    assert len(recs1) == 2
    assert sum(emitted_batches) == 2
    by_folder = {r.pat_folder: r for r in recs1}
    assert by_folder["00000001.pat"].edb_count == 1  # Backup "(1).edb" ignored
    assert by_folder["00000001.pat"].sdb_count == 2
    assert by_folder["00000002.pat"].sdb_count == 3

    # Repeat scan hits local cache (zero subfolder IO when pat_mtime_ns unchanged)
    recs2 = scan_patients_directory(nas_dir, cache=cache)
    assert {r.pat_folder for r in recs2} == {"00000001.pat", "00000002.pat"}
    assert cache_path.is_file()

    # Safety invariant: ZERO files added, removed, or modified inside patients/
    after = _snapshot(nas_dir)
    assert before == after


def test_scan_patients_date_filter_and_zero_subdir_cache_hits(tmp_path: Path, monkeypatch) -> None:
    import sqlite3
    import time

    from octopy.core import nas_index

    nas_dir = tmp_path / "patients"
    nas_dir.mkdir()
    now = time.time()

    specs = [
        ("00000001.pat", now - 5 * 86400),
        ("00000002.pat", now - 25 * 86400),
        ("00000003.pat", now - 60 * 86400),
    ]
    for folder, mtime in specs:
        pdir = nas_dir / folder
        pdir.mkdir()
        (pdir / f"{folder[:-4]}.pdb").write_bytes(b"placeholder")
        (pdir / "00000010.sdb").write_bytes(b"placeholder")
        os.utime(pdir, (mtime, mtime))

    read_calls: list[str] = []
    real_reader = nas_index._read_single_pat_folder

    def _spy_reader(folder_name, pat_dir, pat_mtime_ns, cached):
        read_calls.append(folder_name)
        return real_reader(folder_name, pat_dir, pat_mtime_ns, cached)

    monkeypatch.setattr(nas_index, "_read_single_pat_folder", _spy_reader)

    cache = NASIndexCache(tmp_path / "nas_cache.sqlite3")
    totals: list[tuple[int, int]] = []

    # 1) Last 20 days -> ONLY 00000001.pat is opened; older folders never entered!
    recs_20 = scan_patients_directory(
        nas_dir,
        cache=cache,
        days_limit=20,
        total_found_cb=lambda m, t: totals.append((m, t)),
    )
    assert [r.pat_folder for r in recs_20] == ["00000001.pat"]
    assert totals[-1] == (1, 3)
    assert read_calls == ["00000001.pat"]

    # 2) Last 30 days -> 00000001.pat served from cache (0 subdir calls!), only 00000002.pat read
    read_calls.clear()
    recs_30 = scan_patients_directory(
        nas_dir,
        cache=cache,
        days_limit=30,
        total_found_cb=lambda m, t: totals.append((m, t)),
    )
    assert [r.pat_folder for r in recs_30] == ["00000001.pat", "00000002.pat"]
    assert totals[-1] == (2, 3)
    assert read_calls == ["00000002.pat"]

    # 3) All animals -> newest-first, only 00000003.pat read
    read_calls.clear()
    recs_all = scan_patients_directory(nas_dir, cache=cache, days_limit=None)
    assert [r.pat_folder for r in recs_all] == ["00000001.pat", "00000002.pat", "00000003.pat"]
    assert read_calls == ["00000003.pat"]

    # 4) Narrowing back to 7 days hits cache with ZERO subdir reads AND keeps all 3 cached!
    read_calls.clear()
    recs_7 = scan_patients_directory(nas_dir, cache=cache, days_limit=7)
    assert [r.pat_folder for r in recs_7] == ["00000001.pat"]
    assert read_calls == []
    assert len(cache.load_root_map(nas_dir)) == 3

    # 5) Legacy SQLite schema without pat_mtime_ns migrates automatically
    legacy_db = tmp_path / "legacy_cache.sqlite3"
    with sqlite3.connect(legacy_db) as conn:
        conn.execute(
            """
            CREATE TABLE pat_index (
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
    migrated = NASIndexCache(legacy_db)
    recs_mig = scan_patients_directory(nas_dir, cache=migrated, days_limit=30)
    assert [r.pat_folder for r in recs_mig] == ["00000001.pat", "00000002.pat"]
    with sqlite3.connect(legacy_db) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(pat_index)").fetchall()}
    assert "pat_mtime_ns" in cols


def test_shifted_single_bscan_slice_id_restores_contours_and_positions() -> None:
    """Exported single B-scans retaining non-zero HEYEX slice_id (e.g. 1 or 2) must stay segmented."""
    from types import SimpleNamespace

    import numpy as np

    from octopy.core.e2e_reader import _extract_contours_from_oct_volume
    from octopy.core.heyex_binary import (
        BScanMetaRecord,
        build_contour_set_from_dict,
        resolve_slice_indices,
    )

    ilm = np.full(768, 120.0, dtype=np.float32)
    bm = np.full(768, 170.0, dtype=np.float32)
    bmeta = {2: BScanMetaRecord(img_size_x=768, img_size_y=496, scaley_mm=0.0038717, pos=(1.0, 2.0, 3.0, 4.0))}
    contour_map = {0: {2: ilm}, 1: {2: bm}}

    # 1) Single exported slice originally at slice_idx=2
    indices = resolve_slice_indices(1, bmeta, contour_map)
    assert indices == [2]

    # oct-converter pads preceding slots with None: [None, None, array]
    fake_vol = SimpleNamespace(contours={"contour0": [None, None, ilm], "contour1": [None, None, bm]})
    cset_e2e, cids = _extract_contours_from_oct_volume(fake_vol, num_slices=1, slice_indices=indices)
    assert cset_e2e.has_valid_retinal_bounds() is True
    assert cset_e2e.source == "heyex"
    assert cids == [0, 1]
    assert np.allclose(cset_e2e.ilm[0], ilm)
    assert np.allclose(cset_e2e.bm[0], bm)

    # build_contour_set_from_dict also maps original index 2 -> dense index 0
    cset_edb = build_contour_set_from_dict(contour_map, num_slices=1, slice_indices=indices)
    assert cset_edb.has_valid_retinal_bounds() is True
    assert np.allclose(cset_edb.ilm[0], ilm)
    assert np.allclose(cset_edb.bm[0], bm)

    # 2) Sparse multi-slice subset [1, 3] with num_slices=2
    sparse_bmeta = {
        1: BScanMetaRecord(img_size_x=768, img_size_y=496, scaley_mm=0.0038717, pos=(0.0, 1.0, 2.0, 1.0)),
        3: BScanMetaRecord(img_size_x=768, img_size_y=496, scaley_mm=0.0038717, pos=(0.0, 3.0, 2.0, 3.0)),
    }
    assert resolve_slice_indices(2, sparse_bmeta) == [1, 3]

    # 3) Partially segmented 5-slice volume must NOT collapse slice 2 onto index 0
    full_bmeta = {
        i: BScanMetaRecord(img_size_x=768, img_size_y=496, scaley_mm=0.0038717)
        for i in range(5)
    }
    assert resolve_slice_indices(5, full_bmeta, contour_map) == [0, 1, 2, 3, 4]
    assert resolve_slice_indices(5, None, contour_map) == [0, 1, 2, 3, 4]
    cset_partial = build_contour_set_from_dict(contour_map, num_slices=5)
    assert cset_partial.ilm[0] is None
    assert cset_partial.ilm[2] is not None
    assert np.allclose(cset_partial.ilm[2], ilm)


