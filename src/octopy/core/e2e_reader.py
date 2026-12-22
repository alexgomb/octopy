"""Read-only loader for standalone Heidelberg Spectralis .e2e files."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
from oct_converter.readers import E2E

from octopy.core.heyex_binary import parse_edb, resolve_slice_indices
from octopy.core.models import (
    DEFAULT_SCALEX_MM,
    DEFAULT_SCALEY_MM,
    DEFAULT_SLICE_THICKNESS_MM,
    ContourSet,
    OCTSeriesData,
    PatientMetadata,
    SeriesSummary,
)


def _extract_contours_from_oct_volume(
    vol,
    num_slices: int,
    slice_indices: list[int] | None = None,
) -> tuple[ContourSet, list[int]]:
    """Normalize oct-converter `vol.contours` dictionary into a `ContourSet`.

    When *slice_indices* is supplied (mapping dense position ``0..num_slices-1`` to the
    original HEYEX ``slice_id // 2``), exported single B-scans or sparse subsets that retain
    a non-zero HEYEX slice index are aligned cleanly with ``vol.volume``.
    """
    raw = getattr(vol, "contours", None)
    if not raw or not isinstance(raw, dict) or num_slices <= 0:
        return ContourSet(ilm=[None] * num_slices, bm=[None] * num_slices, source="none"), []

    indices = (
        slice_indices
        if slice_indices is not None and len(slice_indices) == num_slices
        else list(range(num_slices))
    )

    ilm: list[np.ndarray | None] = [None] * num_slices
    bm: list[np.ndarray | None] = [None] * num_slices
    extras: dict[str, list[np.ndarray | None]] = {}
    valid_ids: list[int] = []

    for key, arr_list in sorted(raw.items()):
        if not isinstance(arr_list, list):
            continue
        norm_list: list[np.ndarray | None] = [None] * num_slices
        any_valid = False
        for dense_idx, orig_idx in enumerate(indices):
            if 0 <= orig_idx < len(arr_list):
                item = arr_list[orig_idx]
                if item is not None:
                    arr = np.asarray(item, dtype=np.float32).copy()
                    norm_list[dense_idx] = arr
                    if np.any(~np.isnan(arr)):
                        any_valid = True
        cid_str = key.replace("contour", "")
        cid = int(cid_str) if cid_str.isdigit() else -1
        if any_valid and cid >= 0:
            valid_ids.append(cid)
        if key == "contour0":
            ilm = norm_list
        elif key == "contour1":
            bm = norm_list
        elif any_valid:
            extras[key] = norm_list

    cset = ContourSet(ilm=ilm, bm=bm, extra_contours=extras, source="heyex")
    if not cset.has_valid_retinal_bounds():
        cset.source = "none"
    return cset, sorted(set(valid_ids))


def load_e2e_file(filepath: str | Path) -> list[OCTSeriesData]:
    """Load all OCT volumes from a standalone .e2e file in read-only mode.

    Uses a single sequential read into a local temporary directory so loading over
    SMB/NAS shares is fast and leaves no open file handle on the source file.
    """
    path = Path(filepath)
    if not path.is_file():
        raise FileNotFoundError(f"E2E file not found: {path}")

    raw_bytes = path.read_bytes()
    with tempfile.TemporaryDirectory(prefix="octopy_e2e_") as tmpdir:
        local_copy = Path(tmpdir) / path.name
        local_copy.write_bytes(raw_bytes)

        reader = E2E(local_copy)
        volumes = reader.read_oct_volume()
        try:
            fundus_images = reader.read_fundus_image()
        except Exception:
            fundus_images = []

        # Extract per-slice B-scan scan positions using the shared read-only parser
        edb_like = parse_edb(local_copy)

    if not volumes:
        return []

    # Build lookup of fundus images by volume_id (if present) or fallback by index
    fundus_by_id: dict[str, object] = {}
    for f_img in fundus_images or []:
        vid = getattr(f_img, "image_id", None) or getattr(f_img, "volume_id", None)
        if vid:
            fundus_by_id[str(vid)] = f_img

    results: list[OCTSeriesData] = []
    for idx, vol in enumerate(volumes):
        if vol is None or not getattr(vol, "volume", None):
            continue

        raw_slices = [np.asarray(s, dtype=np.float32) for s in vol.volume]
        if not raw_slices:
            continue

        num_slices = len(raw_slices)
        height, width = raw_slices[0].shape[:2]
        vkey = str(getattr(vol, "volume_id", None) or f"{path.stem}_vol_{idx}")
        parts = vkey.split("_")
        pat_db_id = int(parts[0]) if len(parts) >= 1 and parts[0].isdigit() else None
        study_id = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None
        series_id = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else None

        latest_pat = edb_like.latest_patient
        patient = PatientMetadata(
            patient_db_id=pat_db_id or (latest_pat.patient_db_id if latest_pat else None),
            pat_folder="",
            first_name=(
                latest_pat.first_name
                if (latest_pat and latest_pat.first_name)
                else str(getattr(vol, "first_name", "") or "").strip()
            ),
            surname=(
                latest_pat.surname
                if (latest_pat and latest_pat.surname)
                else str(getattr(vol, "surname", "") or "").strip()
            ),
            patient_id=(
                latest_pat.patient_id
                if (latest_pat and latest_pat.patient_id)
                else str(getattr(vol, "patient_id", "") or "").strip()
            ),
            sex=(
                latest_pat.sex
                if (latest_pat and latest_pat.sex)
                else str(getattr(vol, "sex", "") or "").strip()
            ),
            dob=(
                latest_pat.dob
                if (latest_pat and latest_pat.dob is not None)
                else getattr(vol, "DOB", None)
            ),
            source_type="e2e",
            source_path=str(path),
        )

        ps = getattr(vol, "pixel_spacing", None)
        if ps and len(ps) >= 2 and ps[1] > 0:
            pixel_spacing = [float(x) for x in ps]
        else:
            pixel_spacing = [DEFAULT_SCALEX_MM, DEFAULT_SCALEY_MM, DEFAULT_SLICE_THICKNESS_MM]
        scaley_mm = float(pixel_spacing[1])

        bmeta_map = edb_like.bscan_meta.get(vkey, {})
        edb_contour_map = edb_like.contours.get(vkey, {})
        slice_indices = resolve_slice_indices(num_slices, bmeta_map, edb_contour_map)

        contours, contour_ids = _extract_contours_from_oct_volume(
            vol, num_slices, slice_indices=slice_indices
        )
        # Prefer chronologically resolved laterality (chunk 5 -> chunk 3 -> chunk 11) over oct-converter's chunk 11
        laterality = (
            edb_like.laterality.get(vkey, "")
            or str(getattr(vol, "laterality", "") or "").strip().upper()
        )
        acq_date = getattr(vol, "acquisition_date", None)

        # Match fundus image by volume_id prefix or index
        f_obj = fundus_by_id.get(vkey)
        if f_obj is None and fundus_images and idx < len(fundus_images):
            f_obj = fundus_images[idx]
        elif f_obj is None and fundus_images:
            f_obj = fundus_images[0]

        fundus_arr = None
        fundus_spacing = None
        if f_obj is not None and getattr(f_obj, "image", None) is not None:
            fundus_arr = np.asarray(f_obj.image)
            if getattr(f_obj, "pixel_spacing", None):
                fundus_spacing = [float(x) for x in f_obj.pixel_spacing]

        positions: list[tuple[float, float, float, float] | None] = [
            bmeta_map[orig_idx].pos if orig_idx in bmeta_map else None
            for orig_idx in slice_indices
        ]

        summary = SeriesSummary(
            volume_key=vkey,
            study_id=study_id,
            series_id=series_id,
            laterality=laterality,
            num_slices=num_slices,
            width=width,
            height=height,
            scaley_mm=scaley_mm,
            acquisition_date=acq_date,
            has_oct=True,
            has_fundus=fundus_arr is not None,
            has_contours=contours.has_valid_retinal_bounds(),
            contour_ids=contour_ids,
            sdb_path=None,
            edb_path=None,
            source_label=f"{path.name} [Vol {idx}]",
        )

        results.append(
            OCTSeriesData(
                patient=patient,
                summary=summary,
                slices=raw_slices,
                pixel_spacing=pixel_spacing,
                contours=contours,
                fundus_image=fundus_arr,
                fundus_spacing=fundus_spacing,
                bscan_positions=positions,
                source_file_path=path,
            )
        )

    return results
