"""Tests for HEYEX chronological directory reading, updated OD/OS laterality (chunks 5/3), multi-record .pdb & SMB cache invalidation."""

from __future__ import annotations

import os
from pathlib import Path

from oct_converter.readers.binary_structs import e2e_binary

from octopy.core.heyex_binary import parse_edb, parse_pdb
from octopy.core.nas_index import NASIndexCache, scan_patients_directory


def _build_synthetic_cmdb_file(
    path: Path,
    chunks: list[tuple[int, int, int, int, int, bytes]],
    *,
    two_directory_blocks: bool = False,
) -> Path:
    """Build a minimal valid HEYEX CMDb binary (.pdb or .edb) with arbitrary chronological chunks."""
    file_header = e2e_binary.header_structure.build(
        {"magic1": "CMDb", "version": 0, "unknown": [0] * 10}
    )

    def _pack_dir_header(num_entries: int, current: int, prev: int) -> bytes:
        return e2e_binary.main_directory_structure.build(
            {
                "magic2": "MDbMDir",
                "version": 0,
                "unknown": [0] * 10,
                "num_entries": num_entries,
                "current": current,
                "prev": prev,
                "unknown3": 0,
            }
        )

    def _pack_sub_entry(
        pos: int, start: int, size: int, pat: int, study: int, ser: int, sl: int, ctype: int
    ) -> bytes:
        return e2e_binary.sub_directory_structure.build(
            {
                "pos": pos,
                "start": start,
                "size": size,
                "unknown": 0,
                "patient_db_id": pat & 0xFFFFFFFF,
                "study_id": study & 0xFFFFFFFF,
                "series_id": ser & 0xFFFFFFFF,
                "slice_id": sl,
                "unknown2": 0,
                "unknown3": 0,
                "type": ctype,
                "unknown4": 0,
            }
        )

    def _pack_chunk_header(
        pos: int, size: int, pat: int, study: int, ser: int, sl: int, ctype: int
    ) -> bytes:
        return e2e_binary.chunk_structure.build(
            {
                "magic3": "MDbData",
                "unknown": 0,
                "unknown2": 0,
                "pos": pos,
                "size": size,
                "unknown3": 0,
                "patient_db_id": pat & 0xFFFFFFFF,
                "study_id": study & 0xFFFFFFFF,
                "series_id": ser & 0xFFFFFFFF,
                "slice_id": sl,
                "ind": 0,
                "unknown4": 0,
                "type": ctype,
                "unknown5": 0,
            }
        )

    dir1_offset = len(file_header) + 52  # 88
    if two_directory_blocks and len(chunks) >= 2:
        split = len(chunks) // 2
        blk1_chunks = chunks[:split]
        blk2_chunks = chunks[split:]
    else:
        blk1_chunks = chunks
        blk2_chunks = []

    blk1_dir_size = 52 + 44 * len(blk1_chunks)
    data1_start = dir1_offset + blk1_dir_size

    buf = bytearray(b"\x00" * data1_start)

    blk1_entries = []
    for pat, study, ser, sl, ctype, payload in blk1_chunks:
        start = len(buf)
        buf.extend(_pack_chunk_header(start, len(payload), pat, study, ser, sl, ctype))
        buf.extend(payload)
        blk1_entries.append((start, len(payload), pat, study, ser, sl, ctype))

    dir2_offset = 0
    if blk2_chunks:
        dir2_offset = len(buf)
        blk2_dir_size = 52 + 44 * len(blk2_chunks)
        buf.extend(b"\x00" * blk2_dir_size)
        blk2_entries = []
        for pat, study, ser, sl, ctype, payload in blk2_chunks:
            start = len(buf)
            buf.extend(_pack_chunk_header(start, len(payload), pat, study, ser, sl, ctype))
            buf.extend(payload)
            blk2_entries.append((start, len(payload), pat, study, ser, sl, ctype))

        d2 = bytearray(_pack_dir_header(len(blk2_entries), dir2_offset, dir1_offset))
        for idx, (start, size, pat, study, ser, sl, ctype) in enumerate(blk2_entries):
            sub_pos = dir2_offset + 52 + idx * 44
            d2.extend(_pack_sub_entry(sub_pos, start, size, pat, study, ser, sl, ctype))
        buf[dir2_offset : dir2_offset + len(d2)] = d2

    d1 = bytearray(_pack_dir_header(len(blk1_entries), dir1_offset, 0))
    for idx, (start, size, pat, study, ser, sl, ctype) in enumerate(blk1_entries):
        sub_pos = dir1_offset + 52 + idx * 44
        d1.extend(_pack_sub_entry(sub_pos, start, size, pat, study, ser, sl, ctype))
    buf[dir1_offset : dir1_offset + len(d1)] = d1

    newest_dir = dir2_offset if dir2_offset else dir1_offset
    main_dir_bytes = _pack_dir_header(0, newest_dir, 0)
    buf[0:36] = file_header
    buf[36:88] = main_dir_bytes

    path.write_bytes(bytes(buf))
    return path


def _pack_patient_payload(first_name: str, surname: str, patient_id: str = "", sex: str = "M") -> bytes:
    return e2e_binary.patient_id_structure.build(
        {
            "first_name": first_name,
            "surname": surname,
            "title": "",
            "birthdate": 20250101,
            "sex": sex,
            "patient_id": patient_id,
        }
    )


def _pack_lat_chunk11(eye: str) -> bytes:
    return e2e_binary.lat_structure.build({"unknown": [0] * 14, "laterality": eye, "unknown2": 0}) + b"\x00" * 4


def _pack_chunk5(eye: str) -> bytes:
    return b"\x06\x00" + eye.encode("ascii")[:1] + b"\x00" * 56


def _pack_chunk3(eye: str) -> bytes:
    return b"\xbd\x02\x00\x00" + eye.encode("ascii")[:1] + b"\x00" * 91


def test_parse_pdb_returns_latest_appended_patient_record(tmp_path: Path) -> None:
    """When HEYEX appends a newer chunk type 9 in .pdb, parse_pdb must return the LATEST name."""
    pdb_path = tmp_path / "00002115.pdb"
    _build_synthetic_cmdb_file(
        pdb_path,
        [
            (2115, 0xFFFFFFFF, 0xFFFFFFFF, -1, 9, _pack_patient_payload("Mouse 1", "Mouse 1")),
            (2115, 0xFFFFFFFF, 0xFFFFFFFF, -1, 9, _pack_patient_payload("Mouse 2338", "Mouse 2338")),
        ],
        two_directory_blocks=True,
    )
    meta = parse_pdb(pdb_path, pat_folder="00002115.pat")
    assert meta.display_name == "Mouse 2338"
    assert meta.first_name == "Mouse 2338"


def test_parse_edb_resolves_updated_laterality_from_chunks_5_and_3(tmp_path: Path) -> None:
    """Chunk 11 remains frozen at recording time; appended chunks 5 & 3 carry the corrected OD <-> OS eye."""
    edb_path = tmp_path / "00005553.edb"
    _build_synthetic_cmdb_file(
        edb_path,
        [
            # Series 29116: initially recorded OD ('R') in chunk 11 & chunk 5, later changed to OS ('L')
            (2116, 5553, 29116, 0, 5, _pack_chunk5("R")),
            (2116, 5553, 29116, -1, 11, _pack_lat_chunk11("R")),
            # Series 29118: initially recorded OS ('L'), later changed to OD ('R') in block 2
            (2116, 5553, 29118, 0, 5, _pack_chunk5("L")),
            (2116, 5553, 29118, -1, 11, _pack_lat_chunk11("L")),
            # Appended updates placed in the second (newer) directory block
            (2116, 5553, 29116, 0, 5, _pack_chunk5("L")),
            (2116, 5553, 29116, 0, 3, _pack_chunk3("L")),
            (2116, 5553, 29118, 0, 5, _pack_chunk5("R")),
            (2116, 5553, 29118, 0, 3, _pack_chunk3("R")),
            # Series 29199: only chunk 11 present -> falls back to chunk 11 cleanly
            (2116, 5553, 29199, -1, 11, _pack_lat_chunk11("L")),
        ],
        two_directory_blocks=True,
    )
    ed = parse_edb(edb_path)
    assert ed.laterality["2116_5553_29116"] == "L"
    assert ed.laterality["2116_5553_29118"] == "R"
    assert ed.laterality["2116_5553_29199"] == "L"


def test_nas_cache_invalidates_when_pdb_modified_in_place_without_dir_mtime_change(
    tmp_path: Path,
) -> None:
    """Simulate Windows/SMB behavior where editing .pdb in-place keeps parent *.pat mtime unchanged."""
    patients_dir = tmp_path / "patients"
    pat_dir = patients_dir / "00002115.pat"
    pat_dir.mkdir(parents=True)
    pdb_path = pat_dir / "00002115.pdb"

    _build_synthetic_cmdb_file(
        pdb_path,
        [(2115, 0xFFFFFFFF, 0xFFFFFFFF, -1, 9, _pack_patient_payload("Mouse 1", "Mouse 1"))],
    )
    dir_stat_before = pat_dir.stat()

    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    recs1 = scan_patients_directory(patients_dir, cache=cache)
    assert len(recs1) == 1
    assert recs1[0].patient.display_name == "Mouse 1"

    # Overwrite .pdb in-place with updated name and bump pdb mtime, while pinning parent dir mtime
    _build_synthetic_cmdb_file(
        pdb_path,
        [(2115, 0xFFFFFFFF, 0xFFFFFFFF, -1, 9, _pack_patient_payload("Mouse 2338", "Mouse 2338"))],
    )
    new_pdb_ns = pdb_path.stat().st_mtime_ns + 5_000_000_000
    os.utime(pdb_path, ns=(new_pdb_ns, new_pdb_ns))
    os.utime(pat_dir, ns=(dir_stat_before.st_atime_ns, dir_stat_before.st_mtime_ns))

    # Re-scan WITHOUT force_refresh: must detect updated .pdb stat and refresh display_name!
    recs2 = scan_patients_directory(patients_dir, cache=cache, force_refresh=False)
    assert len(recs2) == 1
    assert recs2[0].patient.display_name == "Mouse 2338"


def _pack_raw_patient_payload(
    first_name: str,
    surname: str,
    *,
    title: str = "",
    birthdate: int = 20250101,
    sex: str = "M",
    patient_id: str = "",
    encoding: str = "cp1252",
) -> bytes:
    """Build exact 127-byte HEYEX chunk-9 payload using CP1252/Latin-1/UTF-8 bytes."""
    import struct

    def _pad(text: str, width: int) -> bytes:
        enc = text.encode(encoding)[:width]
        return enc + b"\x00" * (width - len(enc))

    return (
        _pad(first_name, 31)
        + _pad(surname, 51)
        + _pad(title, 15)
        + struct.pack("<I", birthdate)
        + _pad(sex, 1)
        + _pad(patient_id, 25)
    )


def test_parse_pdb_decodes_cp1252_accented_spanish_names(tmp_path: Path) -> None:
    """Accented Windows-1252 characters (e.g. 'Mónaco', 'España', 'ü', 'º') must not fall back to *.pat."""
    pdb_path = tmp_path / "00009101.pdb"
    _build_synthetic_cmdb_file(
        pdb_path,
        [
            (
                9101,
                0xFFFFFFFF,
                0xFFFFFFFF,
                -1,
                9,
                _pack_raw_patient_payload(
                    "Mouse 101 Cage Mónaco",
                    "Mouse 101 Cage Mónaco",
                    patient_id="Nº12-España-ü",
                    encoding="cp1252",
                ),
            )
        ],
    )
    meta = parse_pdb(pdb_path, pat_folder="00009101.pat")
    assert meta.first_name == "Mouse 101 Cage Mónaco"
    assert meta.surname == "Mouse 101 Cage Mónaco"
    assert meta.display_name == "Mouse 101 Cage Mónaco"
    assert meta.patient_id == "Nº12-España-ü"
    assert meta.sex == "M"


def test_parse_edb_decodes_cp1252_patient_and_preserves_subsequent_chunks(tmp_path: Path) -> None:
    """An accented chunk 9 in an .edb/.e2e file must decode cleanly without aborting later chunks."""
    edb_path = tmp_path / "00005100.edb"
    _build_synthetic_cmdb_file(
        edb_path,
        [
            # Accented chunk 9 first (as in standalone .e2e exports)
            (
                9101,
                5100,
                29100,
                -1,
                9,
                _pack_raw_patient_payload("Mouse 101 Cage Mónaco", "Mouse 101 Cage Mónaco"),
            ),
            # Malformed truncated chunk 11 that must be skipped without breaking later valid chunks
            (9101, 5100, 29100, -1, 11, b"\x00\x01"),
            # Valid updated laterality chunk 5 after chunk 9
            (9101, 5100, 29100, 0, 5, _pack_chunk5("L")),
        ],
    )
    ed = parse_edb(edb_path)
    assert ed.latest_patient is not None
    assert ed.latest_patient.display_name == "Mouse 101 Cage Mónaco"
    assert ed.laterality["9101_5100_29100"] == "L"


def test_nas_cache_self_heals_previously_cached_empty_name_rows(tmp_path: Path) -> None:
    """Rows cached earlier with blank names (due to ASCII decode failure) must auto-heal on next scan."""
    from octopy.core.models import NASPatientRecord, PatientMetadata

    patients_dir = tmp_path / "patients"
    pat_dir = patients_dir / "00009101.pat"
    pat_dir.mkdir(parents=True)
    pdb_path = pat_dir / "00009101.pdb"
    _build_synthetic_cmdb_file(
        pdb_path,
        [
            (
                9101,
                0xFFFFFFFF,
                0xFFFFFFFF,
                -1,
                9,
                _pack_raw_patient_payload("Mouse 101 Cage Mónaco", "Mouse 101 Cage Mónaco"),
            )
        ],
    )

    pat_stat = pat_dir.stat()
    pdb_stat = pdb_path.stat()
    cache = NASIndexCache(tmp_path / "cache.sqlite3")
    # Simulate stale v3.1.0 cache row that matched exact mtimes/size but stored blank name fields
    stale = NASPatientRecord(
        pat_dir=pat_dir,
        pat_folder="00009101.pat",
        pdb_filename="00009101.pdb",
        pdb_mtime_ns=int(pdb_stat.st_mtime_ns),
        pdb_size=int(pdb_stat.st_size),
        patient=PatientMetadata(
            patient_db_id=9101,
            pat_folder="00009101.pat",
            first_name="",
            surname="",
            patient_id="",
            source_type="heyex_nas",
            source_path=str(pat_dir),
        ),
        edb_count=0,
        sdb_count=0,
        pat_mtime_ns=int(pat_stat.st_mtime_ns),
    )
    cache.upsert_records(patients_dir, [stale])
    # Downgrade row to legacy pre-v3.1.1 parser_version = 1 (as on existing user machines)
    with cache._connect() as conn:
        conn.execute("UPDATE pat_index SET parser_version = 1 WHERE pat_folder = '00009101.pat'")
        conn.commit()

    # Scan WITHOUT force_refresh: must detect legacy blank cached name and re-parse .pdb automatically!
    recs = scan_patients_directory(patients_dir, cache=cache, force_refresh=False)
    assert len(recs) == 1
    assert recs[0].patient.display_name == "Mouse 101 Cage Mónaco"

    # Confirm the healed name and upgraded parser_version=2 were persisted back into SQLite cache
    healed_row = cache.load_root_map(patients_dir)["00009101.pat"]
    assert healed_row["first_name"] == "Mouse 101 Cage Mónaco"
    assert healed_row["parser_version"] == 2

