"""Strict read-only safety guard tests verifying NAS, *.pat, and source .e2e folders can NEVER be written to."""

from __future__ import annotations

from pathlib import Path

import pytest

from octopy.core.exporters import ReadOnlySafetyError, validate_output_path_outside_sources
from octopy.core.project_io import compute_file_sha256, export_readonly_e2e_copy


def test_blocks_writes_inside_explicit_forbidden_roots(tmp_path: Path) -> None:
    nas_root = tmp_path / "heyex_nas" / "patients"
    nas_root.mkdir(parents=True)
    safe_dir = tmp_path / "exports"
    safe_dir.mkdir()

    # Exact root & nested child must both be blocked
    with pytest.raises(ReadOnlySafetyError):
        validate_output_path_outside_sources(nas_root, forbidden_roots=[nas_root], target_is_dir=True)
    with pytest.raises(ReadOnlySafetyError):
        validate_output_path_outside_sources(
            nas_root / "sub" / "report.xlsx", forbidden_roots=[nas_root]
        )

    # Separate external folder is allowed
    ok = validate_output_path_outside_sources(safe_dir / "report.xlsx", forbidden_roots=[nas_root])
    assert ok == (safe_dir / "report.xlsx").resolve()


def test_blocks_writes_inside_pat_folders_and_native_heyex_dirs_even_without_explicit_roots(
    tmp_path: Path,
) -> None:
    pat_dir = tmp_path / "00000042.pat"
    pat_dir.mkdir()
    with pytest.raises(ReadOnlySafetyError):
        validate_output_path_outside_sources(pat_dir / "annotations.octopy.json")
    with pytest.raises(ReadOnlySafetyError):
        validate_output_path_outside_sources(pat_dir / "nested" / "out.csv")

    # Any folder holding native .edb/.sdb/.pdb files is also automatically protected
    native_dir = tmp_path / "unrenamed_heyex_dump"
    native_dir.mkdir()
    (native_dir / "00000001.edb").write_bytes(b"dummy")
    with pytest.raises(ReadOnlySafetyError):
        validate_output_path_outside_sources(native_dir / "export.xlsx")


def test_blocks_symlink_escape_into_nas_folder(tmp_path: Path) -> None:
    nas_root = tmp_path / "nas_patients"
    nas_root.mkdir()
    symlink_dir = tmp_path / "sneaky_link"
    symlink_dir.symlink_to(nas_root, target_is_directory=True)

    with pytest.raises(ReadOnlySafetyError):
        validate_output_path_outside_sources(
            symlink_dir / "session.octopy.json", forbidden_roots=[nas_root]
        )


def test_export_readonly_e2e_copy_blocks_source_folder_and_verifies_sha256(tmp_path: Path) -> None:
    src_dir = tmp_path / "source_e2e"
    ext_dir = tmp_path / "external_backup"
    src_dir.mkdir()
    ext_dir.mkdir()

    src_file = src_dir / "sample.e2e"
    src_file.write_bytes(b"CMDb_synthetic_e2e_payload_bytes_1234567890")
    orig_sha = compute_file_sha256(src_file)

    # Must block copying into the same source directory
    with pytest.raises(ReadOnlySafetyError):
        export_readonly_e2e_copy(src_file, src_dir / "sample_copy.e2e")

    # External destination succeeds with identical SHA-256 and leaves source untouched
    copied_path, copied_sha = export_readonly_e2e_copy(src_file, ext_dir / "sample_copy.e2e")
    assert copied_path.is_file()
    assert copied_sha == orig_sha
    assert compute_file_sha256(src_file) == orig_sha
