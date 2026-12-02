"""Centralized read-only safety guards protecting HEYEX NAS shares and source patient folders.

Safety invariant:
    OCToPy NEVER opens any HEYEX NAS file (.pdb, .edb, .sdb, .e2e) for writing and
    refuses to create or overwrite any export, project annotation (.octopy.json), or
    backup file inside the connected NAS directory, any HEYEX ``*.pat`` patient folder,
    any directory containing native HEYEX database files, or the parent folder of an
    opened source ``.e2e`` file.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

HEYEX_NATIVE_EXTENSIONS = frozenset({".pdb", ".edb", ".sdb"})


class ReadOnlySafetyError(PermissionError):
    """Raised when an export or save target falls inside a protected read-only source."""


def _normalize_path(path: str | Path) -> Path:
    """Resolve symlinks (even if target doesn't exist yet) and normalize case on case-insensitive OSes."""
    p = Path(path).expanduser()
    try:
        resolved = p.resolve(strict=False)
    except OSError:
        resolved = p.absolute()
    return resolved


def _is_same_or_descendant(candidate: Path, root: Path) -> bool:
    """Return True if *candidate* is equal to *root* or located inside *root*."""
    c_str = os.path.normcase(str(candidate))
    r_str = os.path.normcase(str(root))
    if c_str == r_str:
        return True
    try:
        return Path(c_str).is_relative_to(Path(r_str))
    except ValueError:
        return False


def _dir_contains_heyex_native_files(directory: Path) -> bool:
    """Return True if *directory* exists and directly contains native HEYEX (.pdb/.edb/.sdb) files."""
    if not directory.is_dir():
        return False
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if entry.is_file():
                    suffix = Path(entry.name).suffix.lower()
                    if suffix in HEYEX_NATIVE_EXTENSIONS:
                        return True
    except OSError:
        return False
    return False


def _has_pat_ancestor_or_self(path: Path) -> Path | None:
    """Return the first ``*.pat`` directory matching *path* or any of its parents, else None."""
    for anc in (path, *path.parents):
        if anc.name.lower().endswith(".pat"):
            return anc
    return None


def _find_heyex_native_ancestor(target_dir: Path) -> Path | None:
    """Walk up from *target_dir* to check if any existing ancestor holds native HEYEX files."""
    # Check target_dir itself plus up to 3 existing parent levels (avoids walking to / on deep paths)
    checked = 0
    for anc in (target_dir, *target_dir.parents):
        if anc.exists() and anc.is_dir():
            if _dir_contains_heyex_native_files(anc):
                return anc
            checked += 1
            if checked >= 3:
                break
    return None


def validate_output_path_outside_sources(
    target_path: str | Path,
    *,
    forbidden_roots: Iterable[str | Path | None] = (),
    target_is_dir: bool = False,
) -> Path:
    """Verify that *target_path* is strictly outside all protected read-only sources.

    Args:
        target_path: Destination file or directory to be written.
        forbidden_roots: Protected directories (e.g. connected NAS ``patients/`` root,
            active ``*.pat`` folder, or source ``.e2e`` parent directory) or source file
            paths (whose parent directory will be protected).
        target_is_dir: Set True when *target_path* represents an output directory rather
            than a file path.

    Returns:
        Normalized ``Path`` ready for writing.

    Raises:
        ReadOnlySafetyError: If *target_path* matches or lies inside any protected source
            directory, any ``*.pat`` folder, or any directory containing native HEYEX
            database files (``.pdb`` / ``.edb`` / ``.sdb``).
    """
    resolved_target = _normalize_path(target_path)
    target_dir = resolved_target if target_is_dir else resolved_target.parent

    # 1. Explicit forbidden roots (NAS root, active patient directory, source .e2e directory)
    for raw_root in forbidden_roots:
        if raw_root is None or str(raw_root).strip() == "":
            continue
        root = _normalize_path(raw_root)
        # If caller passed a file path (e.g., source .e2e or .sdb), protect its containing folder
        if root.exists() and root.is_file():
            protected_dir = root.parent
        elif root.suffix.lower() in (".e2e", ".sdb", ".edb", ".pdb"):
            protected_dir = root.parent
        else:
            protected_dir = root

        if _is_same_or_descendant(resolved_target, protected_dir) or _is_same_or_descendant(
            target_dir, protected_dir
        ):
            raise ReadOnlySafetyError(
                "Read-only safety guard blocked write inside protected source folder:\n"
                f"  Target: {resolved_target}\n"
                f"  Protected source: {protected_dir}\n"
                "Please choose an external output folder outside the HEYEX NAS and source patient folder."
            )

    # 2. Structural HEYEX guard: never write inside ANY *.pat folder
    pat_anc = _has_pat_ancestor_or_self(target_dir)
    if pat_anc is not None:
        raise ReadOnlySafetyError(
            "Read-only safety guard blocked write inside a HEYEX patient (*.pat) folder:\n"
            f"  Target: {resolved_target}\n"
            f"  HEYEX folder: {pat_anc}\n"
            "Original HEYEX patient folders are strictly read-only."
        )

    # 3. Structural HEYEX guard: never write into a folder holding native .pdb/.edb/.sdb files
    native_anc = _find_heyex_native_ancestor(target_dir)
    if native_anc is not None:
        raise ReadOnlySafetyError(
            "Read-only safety guard blocked write inside a directory containing native HEYEX files "
            "(.pdb / .edb / .sdb):\n"
            f"  Target: {resolved_target}\n"
            f"  HEYEX directory: {native_anc}\n"
            "Please save outside the HEYEX database directory."
        )

    return resolved_target
