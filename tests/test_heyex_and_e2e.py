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
TEST_E2E_PATH = REPO_ROOT / "Test_file.e2e"


def test_load_bundled_test_e2e() -> None:
    assert TEST_E2E_PATH.is_file(), "Bundled Test_file.e2e should exist at repo root"
    volumes = load_e2e_file(TEST_E2E_PATH)
    assert len(volumes) == 1
    vol = volumes[0]
    assert vol.num_slices == 37
    assert vol.summary.width == 384
    assert vol.summary.height == 496
    assert 3.8 <= vol.scaley_um <= 3.95
    assert vol.summary.has_contours is False
    assert vol.summary.status_badge == "Unsegmented"
    assert vol.fundus_image is not None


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
    assert recs1[0].edb_count == 1  # Backup "(1).edb" ignored
    assert recs1[0].sdb_count == 2
    assert recs1[1].sdb_count == 3

    # Repeat scan hits local cache
    recs2 = scan_patients_directory(nas_dir, cache=cache)
    assert [r.pat_folder for r in recs2] == ["00000001.pat", "00000002.pat"]
    assert cache_path.is_file()

    # Safety invariant: ZERO files added, removed, or modified inside patients/
    after = _snapshot(nas_dir)
    assert before == after
