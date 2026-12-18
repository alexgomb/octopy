"""Tests for open FAIR .octopy.json project/annotation save, load, SHA-256 relinking & safety guard."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from octopy.core.analysis import analyze_volume
from octopy.core.e2e_reader import load_e2e_file
from octopy.core.models import (
    CustomROI,
    QualityThresholds,
)
from octopy.core.project_io import (
    apply_project_to_series,
    compute_file_sha256,
    load_project_json,
    save_project_json,
)
from octopy.core.safety import ReadOnlySafetyError

REPO_ROOT = Path(__file__).resolve().parents[1]
TEST_E2E_PATH = REPO_ROOT / "sample_data" / "C_T001.E2E"


def test_project_json_round_trip_and_readonly_source_invariance(tmp_path: Path) -> None:
    src_dir = tmp_path / "readonly_source"
    ext_dir = tmp_path / "external_projects"
    src_dir.mkdir()
    ext_dir.mkdir()

    e2e_copy = src_dir / "demo.e2e"
    shutil.copy2(TEST_E2E_PATH, e2e_copy)
    orig_sha = compute_file_sha256(e2e_copy)

    series = load_e2e_file(e2e_copy)[0]
    w = series.slices[0].shape[1]

    # Edit slice 0 ILM manually while leaving original file untouched
    edited_ilm = np.full(w, 85.0, dtype=np.float32)
    edited_bm = np.full(w, 135.0, dtype=np.float32)
    series.contours.set_slice_contour(0, "ilm", edited_ilm, operator_id="AG-ORCID")
    series.contours.set_slice_contour(0, "bm", edited_bm, operator_id="AG-ORCID")

    rois = [
        CustomROI(roi_id="roi_v", slice_idx=0, name="Volumetric_Band", x_start_px=50, x_end_px=150, scope="volume"),
        CustomROI(
            roi_id="roi_r",
            slice_idx=0,
            name="Range_Lesion",
            x_start_px=100,
            x_end_px=200,
            scope="range",
            slice_start=0,
            slice_end=min(2, series.num_slices - 1),
        ),
    ]
    thresholds = QualityThresholds(min_valid_pct=60.0, min_median_um=40.0, max_median_um=380.0)
    analysis = analyze_volume(series, num_sectors=6, thresholds=thresholds, custom_rois=rois)

    # Attempting to save inside the source folder MUST be blocked!
    with pytest.raises(ReadOnlySafetyError):
        save_project_json(src_dir / "forbidden.octopy.json", series, analysis)

    # Save strictly outside the source folder
    saved_path = save_project_json(
        ext_dir / "session_01",
        series,
        analysis,
        window_width_pct=20,
        operator_id="AG-ORCID",
    )
    assert saved_path.name == "session_01.octopy.json"
    assert saved_path.is_file()

    # Original .e2e must be 100% byte-identical!
    assert compute_file_sha256(e2e_copy) == orig_sha

    # Inspect raw JSON schema for FAIR readability & provenance
    raw = json.loads(saved_path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "3.1"
    assert raw["source_fingerprint"]["sha256"] == orig_sha
    assert raw["provenance"]["operator_id"] == "AG-ORCID"
    assert raw["provenance"]["modified_slices"] == [0]
    assert "0" in raw["edited_contours"]
    assert len(raw["custom_rois"]) == 2

    # Reload project onto a fresh read-only load of the same .e2e
    proj = load_project_json(saved_path)
    fresh_series = load_e2e_file(e2e_copy)[0]
    restored_rois, warnings = apply_project_to_series(proj, fresh_series)

    assert warnings == []
    assert fresh_series.contours.modified_slices == {0}
    assert fresh_series.contours.operator_id == "AG-ORCID"
    assert float(fresh_series.contours.ilm[0][10]) == 85.0
    assert float(fresh_series.contours.bm[0][10]) == 135.0
    assert len(restored_rois) == 2
    assert restored_rois[0].scope == "volume"
    assert restored_rois[1].scope == "range"
    assert proj.num_sectors == 6
    assert proj.window_width_pct == 20
    assert proj.thresholds.min_valid_pct == 60.0

    # Restoring slice 0 reverts cleanly back to the unmodified HEYEX baseline
    fresh_series.contours.restore_slice(0)
    assert fresh_series.contours.modified_slices == set()
    assert not fresh_series.contours.is_modified


def test_apply_project_rejects_mismatched_dimensions(tmp_path: Path) -> None:
    series = load_e2e_file(TEST_E2E_PATH)[0]
    proj_path = save_project_json(tmp_path / "valid.octopy.json", series)
    proj = load_project_json(proj_path)
    proj.source_fingerprint["num_slices"] = series.num_slices + 99

    with pytest.raises(ValueError, match="Slice count mismatch"):
        apply_project_to_series(proj, series)
