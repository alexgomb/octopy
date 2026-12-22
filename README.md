<div align="center">

<a href="http://nbio.umh.es">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="src/octopy/assets/umh_nbio_dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="src/octopy/assets/umh_nbio_light.svg" />
    <img src="src/octopy/assets/umh_nbio_light.svg" alt="Universidad Miguel Hernández — Grupo nBio" width="380" />
  </picture>
</a>

<br />

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/octopy/assets/octopy_logo_dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="src/octopy/assets/octopy_logo_light.svg" />
  <img src="src/octopy/assets/octopy_logo_light.svg" alt="OCToPy Emblem" width="84" height="84" />
</picture>

# OCToPy

**Heidelberg Spectralis OCT & HEYEX NAS retinal thickness analyzer and batch exporter — built for cross-platform preclinical and clinical vision-science workflows.**

<p>
  <a href="https://github.com/alexgomb/octopy/releases"><img src="https://img.shields.io/badge/Version-v3.1.3-0F766E?style=for-the-badge" alt="Version v3.1.3" /></a>
  <a href="https://doi.org/10.5281/zenodo.24720439"><img src="https://img.shields.io/badge/DOI-10.5281%2Fzenodo.24720439-1D4ED8?style=for-the-badge&logo=zenodo&logoColor=white" alt="Zenodo DOI 10.5281/zenodo.24720439" /></a>
  <a href="https://github.com/alexgomb/octopy/actions/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-Linux%20%7C%20Windows%20%7C%20macOS-2563EB?style=for-the-badge&logo=githubactions&logoColor=white" alt="CI Workflows" /></a>
  <a href="https://github.com/alexgomb/octopy/actions/workflows/release-windows.yml"><img src="https://img.shields.io/badge/Windows-.exe%20Build-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows Executables" /></a>
  <a href="https://github.com/alexgomb/octopy/actions/workflows/release-macos.yml"><img src="https://img.shields.io/badge/macOS-.dmg%20Build-111827?style=for-the-badge&logo=apple&logoColor=white" alt="macOS App Bundle" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/HEYEX%20NAS-Read--Only%20Safe-166534?style=for-the-badge" alt="HEYEX NAS Read-Only Safe" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-334155?style=for-the-badge&logo=open-source-initiative&logoColor=white" alt="MIT License" /></a>
</p>

<p>
  <a href="https://github.com/alexgomb/octopy/releases/latest/download/OCToPy.exe"><img src="https://img.shields.io/badge/Download_for_Windows-OCToPy.exe-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Download for Windows (OCToPy.exe)" /></a>
  &nbsp;
  <a href="https://github.com/alexgomb/octopy/releases/latest/download/OCToPy-macOS-arm64.dmg"><img src="https://img.shields.io/badge/Download_for_macOS-Apple_Silicon_.dmg-111827?style=for-the-badge&logo=apple&logoColor=white" alt="Download for macOS (OCToPy-macOS-arm64.dmg)" /></a>
</p>

<p>
  <sub>Also available: <a href="https://github.com/alexgomb/octopy/releases/latest/download/OCToPy-Windows-portable.zip">Windows Portable ZIP</a> &middot; <a href="https://github.com/alexgomb/octopy/releases/latest">Release Notes &amp; All Assets</a> &middot; <a href="#installation--usage-local-python">Linux / Python Install</a></sub>
</p>

<br />

<img src="docs/demo.gif" alt="OCToPy Interactive Demo — Fundus (SLO) Scan-Line Navigation, Volumetric Pin ROIs, Final Measurement Provenance & Longitudinal Progression" width="100%" />

</div>

---

## Overview

**OCToPy** is a local Python desktop workstation (`PySide6` + `PyQtGraph`) designed for vision-science laboratories acquiring retinal Optical Coherence Tomography (OCT) scans with **Heidelberg Spectralis** systems (rodent preclinical models such as *rd10*, laser-induced CNV, and clinical human exams).

In addition to extracting anatomically scaled B-scans and SLO fundus images from standalone **`.e2e`** exports, OCToPy connects **strictly read-only** to a live **HEYEX NAS `patients/` database** (`*.pat` folders containing `.pdb`, `.edb`, and `.sdb` files), joins Heidelberg retinal layer segmentations (`ILM` / `BM-RPE`) with raw B-scans on the fly, supports **volumetric & slice-range ROIs**, **optional non-destructive manual ILM/BM contour adjustment**, **auditable final measurement provenance & live verification** backed by an open FAIR **`.octopy.json`** external project format (schema `3.1`), and an **interactive Fundus (SLO) scan-line navigator** — while guaranteeing that original `.e2e`/`.sdb`/`.edb`/`.pdb` files are **never modified**.

### Key Features

- **Fast, Strictly Read-Only HEYEX NAS Browser (`patients/*.pat`):**
  - **Period Date-Range Pre-Filter (`Last 7 / 20 / 30 / 90 / 365 days`, Custom `N` days, or `All animals`; default 30 days):** Skips older `*.pat` folders using top-level directory modification timestamps *before* entering any subfolder, avoiding thousands of SMB/CIFS round-trips on large lab archives and sorting the most recently acquired animals first.
  - Reads `.pdb` metadata in binary read-only mode (`"rb"`) across a bounded worker pool and stores an incremental **local SQLite cache** strictly inside the local user app-data directory — validating cached `.pdb` `(mtime_ns, size)` so post-acquisition edits on Windows/SMB shares refresh cleanly without ever writing or locking files on the NAS.
  - Lazily inspects `.edb` and `.sdb` headers in **chronological block/offset order**, automatically ignores duplicate backup copies (e.g., `00000011 (1).edb`), resolves post-acquisition **eye laterality updates (`OD ↔ OS`)** from the latest HEYEX chunks (`5` → `3` → `11`), tags series as `Segmented`, `Unsegmented`, or `Fundus only`, and joins `.edb` contours (`contour0` = ILM, `contour1` = BM/RPE) and axial scale (`scaley`) with `.sdb` B-scan images.
- **Interactive Fundus (SLO) Scan-Line Overlay & Click-to-Navigate:**
  - Projects all volume B-scan lines directly onto the SLO localizer (`SLO Scan Lines` toggle, ON by default) using HEYEX angular scan coordinates (`30°` / `55°` FOV auto-detection).
  - Unmistakably highlights the **active B-scan** (cyan line + `x = 0` start orientation dot), overlays the **live sliding window** (purple segment), **pinned Custom ROIs** (amber bands), and the **selected final measurement region** (translucent gold), and lets you **click any scan line on the fundus** to jump directly to that B-scan.
- **Volumetric & Slice-Range Pin ROIs:**
  - Pin any horizontal sub-region (`R` / **Pin ROI**) to the **Active Slice**, **All Slices (Volume)**, or a configurable **Slice Range `[start..end]`** to quantify the exact same anatomical band or retinal lesion across the entire volume.
  - Displays each ROI as a single clean logical row in the `Custom ROIs` table (`Scope`, editable `ROI Name`, `X Range`, global `Mean ± SD`, `Median`, `Min–Max`, and `Slices` count respecting `Exclude Flagged`) and exports both a logical summary table (with a final bold **`TOTAL`** aggregate row) and a slice-by-slice breakdown (`Custom_ROIs_By_Slice`).
- **Auditable Final Measurement Provenance, Live Reconstruction & Offline Audit (`.octopy.json` v3.1):**
  - **1-Click Final Measurement Designation (`☆ Use` → `★ Final`):** Mark the official reported retinal thickness directly from **Volume Summary**, **Active B-Scan**, **Sliding Window** (auto-pinned with the active Pin Scope), any **Sector**, or any **Custom ROI**. Choose **Mean ± SD** or **Median (IQR)** as the primary reported metric while recording the full statistical snapshot, optional **Timepoint/Tag** (e.g., `D+6`), preset **Reason**, and free-text **Note**.
  - **Live Reproducibility Verification & Visual Audit on Reload:** Opening a saved `.octopy.json` with access to the read-only NAS or `.e2e` automatically re-links the original binary, replays edits/ROIs, jumps to the exact slice and horizontal span, highlights it in gold across the B-scan, Thickness Profile, and Fundus SLO, and checks live mathematical reproducibility (`✓ Verified` within `0.05 µm` or `⚠ Mismatch`).
  - **Offline Read-Only Audit Mode:** If opened without access to the raw `.e2e`/`.sdb`, OCToPy offers an immediate **Measurement Audit Summary** dialog displaying full provenance, statistics, rationale, and source SHA-256 fingerprint without failing.
  - **Single-Exam CSV / Excel Integration:** Selected measurement columns are appended to `Volume_Summary`, and dedicated `*_selected_measurement.csv` / `Selected_Measurement` Excel sheets are generated whenever a final measurement is recorded.
- **Optional Non-Destructive ILM/BM Contour Editing & Open FAIR `.octopy.json` Projects:**
  - **Optional Edit Mode (OFF by default):** Toggle **Edit ILM/BM** to refine automatic Heidelberg contours on thin or pathological retinas without altering original binary files. Supports both **Smooth Brush** (pure-NumPy Gaussian smoothing + cosine feathering) and **Control Points** (pure-NumPy Fritsch–Carlson PCHIP monotone cubic spline), layer hotkeys (`I` / `B`), full **Undo/Redo (`Ctrl+Z` / `Ctrl+Y`)**, per-slice **Restore HEYEX**, and instant live recalculation of profiles, sectors, ROIs, and quality flags.
  - **Open FAIR External Project Format (`.octopy.json`, schema `3.1`, backward-compatible with `3.0`):** Saves source SHA-256 fingerprints and identifiers for automatic read-only re-linking, subject metadata, full provenance (`heyex` vs. `manual_corrected`, `modified_slices`, UTC timestamp, optional `operator_id` in Settings), quality thresholds, volumetric ROIs, edited contours, and the official `selected_measurement` strictly **outside** the NAS/patient folder.
  - **Centralized Read-Only Safety Invariant:** Every export, project save, batch run, and optional **Export Unmodified `.e2e` Copy (Outside NAS)** (SHA-256 verified) passes through `validate_output_path_outside_sources`, blocking any write inside the connected NAS root, any `*.pat` folder, any directory holding native `.pdb`/`.edb`/`.sdb` files, or any source `.e2e` folder (resolving symlinks).
- **Longitudinal Multi-Day Progression Chart (`PyQtGraph`):**
  - Automatically appears whenever an animal has OCT records spanning **≥ 2 distinct calendar days** (and stays neatly hidden for single-day exams).
  - Computes retinal thickness (`Mean ± SD`) across every timepoint directly from `.edb` contours in milliseconds (without loading `.sdb` pixel volumes), plots separate progression lines for **OS (Left)** and **OD (Right)**, highlights the **currently active timepoint** (`★` + vertical dashed cursor + callout badge), lets you **click any point on the chart** to jump straight to that visit, and exports cleanly to `*_longitudinal.csv`.
- **Standalone `.e2e` Multi-Volume Support & Dual-Slider Thickness Viewer:**
  - Supports multi-volume `.e2e` exams across mixed horizontal resolutions (`384`, `512`, `768`, `1536 px`) while preserving exact `496 px` axial resolution (`~3.872 µm/px`), `2–10` configurable horizontal sectors, X-linked thickness profile plot, automatic segmentation anomaly flagging (`UNSEGMENTED`, `LOW_COVERAGE`, `OUT_OF_RANGE`, `INVERTED`), calibrated PNG/TIFF/Fundus export, Batch Processing, and live **Light / Dark** themes (`T`).

---

## Technology Stack

<p>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/PySide6-Qt%206-41CD52?style=for-the-badge&logo=qt&logoColor=white" alt="PySide6 Qt 6" />
  <img src="https://img.shields.io/badge/PyQtGraph-Interactive%20OCT%20Canvas-0C4A6E?style=for-the-badge&logo=python&logoColor=white" alt="PyQtGraph" />
  <img src="https://img.shields.io/badge/oct--converter-Heidelberg%20E2E%2FSDB-1E3A5F?style=for-the-badge" alt="oct-converter" />
  <img src="https://img.shields.io/badge/NumPy-Thickness%20%26%20Splines-013243?style=for-the-badge&logo=numpy&logoColor=white" alt="NumPy" />
  <img src="https://img.shields.io/badge/OpenCV%20Headless-Scaling%20%26%20Overlays-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white" alt="OpenCV Headless" />
  <img src="https://img.shields.io/badge/OpenPyXL-Multi--Sheet%20.xlsx-1D6F42?style=for-the-badge" alt="OpenPyXL" />
  <img src="https://img.shields.io/badge/SQLite-Local%20NAS%20Cache-003B57?style=for-the-badge&logo=sqlite&logoColor=white" alt="SQLite" />
  <img src="https://img.shields.io/badge/pytest-77%20Tests-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white" alt="pytest" />
  <img src="https://img.shields.io/badge/Ruff-Linter-D7FF64?style=for-the-badge&logo=ruff&logoColor=1E293B" alt="Ruff" />
</p>

---

## Architecture

OCToPy cleanly separates read-only binary parsing, pure-NumPy quantitative analysis & spline editing, FAIR project persistence, read-only path protection, tabular/image exporters, and the `PySide6` + `PyQtGraph` desktop interface inside `src/octopy/`.

```mermaid
flowchart TB
    subgraph INPUT["Strictly Read-Only Sources (Never Modified)"]
        NAS["HEYEX NAS Folder (patients/*.pat: .pdb + .edb + .sdb)"]
        E2E["Standalone .e2e Files & Folders"]
    end

    subgraph CORE["Core Engine — src/octopy/core/ (Pure Python & NumPy)"]
        direction TB
        HB["heyex_binary.py — Chronological .pdb/.edb/.sdb Parser (Latest OD/OS Chunks)"]
        NI["nas_index.py — Date-Filtered Scanner + Local SQLite Cache (Zero NAS Writes)"]
        ER["e2e_reader.py — Multi-Volume .e2e Loader (oct-converter)"]
        CE["contour_edit.py + fundus_geometry.py — Pure-NumPy Brush/PCHIP Spline & SLO Geometry"]
        AN["analysis.py — Axial Thickness (µm), Sectors, ROIs, Quality Flags & Measurement Verification"]
        SG["safety.py — Centralized Read-Only Output Path Guard (Blocks NAS/Patient/Source Writes)"]
        PJ["project_io.py — Open FAIR .octopy.json v3.1 (SHA-256 Relink + Final Decision) & .e2e Copy"]
        EX["exporters.py — UTF-8 CSVs, Multi-Sheet .xlsx (TOTAL & Selected Measurement), PNG/TIFF & Batch"]
        HB --> NI
        NI --> AN
        ER --> AN
        CE --> AN
        AN --> EX
        AN --> PJ
        SG --> PJ
        SG --> EX
    end

    subgraph UI["Desktop Workstation — src/octopy/ui/ (PySide6 + PyQtGraph)"]
        direction TB
        SB["sidebar.py — Date-Filtered NAS Table, Exam Dates, .e2e List, Controls & Metadata"]
        LW["longitudinal_widget.py — Multi-Day OS/OD Line Chart with Active Timepoint Highlight"]
        VW["viewer.py — B-Scan, Optional ILM/BM Editor, Volumetric ROIs & Interactive SLO Navigator"]
        MP["metrics_panel.py — KPI Cards, Final Measurement Bar, Sectors, Custom ROIs & Export Bar"]
        BT["batch_tab.py — Multi-Format Batch Processor with Read-Only Output Safety Guard"]
        MW["main_window.py + dialogs.py + themes.py — Audit Dialog, Light/Dark QSS & Shortcuts"]
        SB --> MW
        LW --> MW
        VW --> MW
        MP --> MW
        BT --> MW
    end

    NAS -->|"Binary Read-Only ('rb')"| HB
    E2E -->|"Binary Read-Only ('rb')"| ER
    CORE <--> UI

    classDef src fill:#1E3A8A,stroke:#1D4ED8,color:#FFFFFF
    classDef core fill:#0F4C81,stroke:#38BDF8,color:#F8FAFC
    classDef ui fill:#065F46,stroke:#34D399,color:#ECFDF5

    class NAS,E2E src
    class HB,NI,ER,CE,AN,SG,PJ,EX core
    class SB,LW,VW,MP,BT,MW ui
```

| Layer | Module(s) | Responsibility |
| --- | --- | --- |
| **Domain Models** | `src/octopy/core/models.py` | Typed dataclasses (`PatientMetadata`, `SeriesSummary`, `ContourSet` with provenance, `OCTSeriesData`, volumetric `CustomROI`, `SelectedMeasurement`, `MeasurementVerification`, `VolumeAnalysis`, `LongitudinalPoint`) |
| **HEYEX NAS Engine** | `heyex_binary.py`, `nas_index.py` | Chronological read-only `.pdb`/`.edb`/`.sdb` parser (latest `OD`/`OS` chunks), date-window pre-filter, local SQLite cache with `(mtime_ns, size)` verification & lazy series join |
| **E2E Reader** | `src/octopy/core/e2e_reader.py` | Multi-volume `.e2e` loader with embedded contours, fundus images, scan positions, and latest laterality resolution |
| **Editing & SLO Math** | `contour_edit.py`, `fundus_geometry.py` | Pure-NumPy Gaussian smooth brush, Fritsch–Carlson PCHIP monotone cubic spline, Undo/Redo stack, and HEYEX SLO angular-to-pixel geometry |
| **Thickness Engine** | `src/octopy/core/analysis.py` | Axial thickness (`µm`), `N` horizontal sectors, sliding-window stats, volumetric & slice-range ROIs, anomaly flagging, `SelectedMeasurement` resolution & reproducibility verification |
| **Safety & FAIR I/O** | `safety.py`, `project_io.py` | Centralized `validate_output_path_outside_sources` guard, `.octopy.json` v3.1 save/relink/verify (v3.0 backward-compatible), and SHA-256-verified unmodified `.e2e` copy |
| **Exporters & Batch** | `src/octopy/core/exporters.py` | Rectangular UTF-8-BOM CSVs (summary, slices/sectors, ROIs, optional selected measurement & longitudinal), multi-sheet formatted `.xlsx`, PNG/TIFF/Fundus images, batch processor |
| **Desktop UI** | `src/octopy/ui/*.py` | `PySide6` + `PyQtGraph` interactive workstation, 1-click Final Measurement bar & offline Audit Dialog, optional ILM/BM editor, click-to-navigate SLO overlay, longitudinal strip, Light/Dark QSS |
| **Automated Tests** | `tests/test_*.py` | `ruff` + `pytest` + `pytest-qt` (**77 automated unit, non-ASCII HEYEX, read-only safety, spline, project I/O, measurement provenance & verification, SLO geometry, update checker & headless UI tests**) |

---

## Screenshot

> *Note: All animal identifiers, IDs, folder paths, and acquisition dates shown below are anonymized demonstration values. A full **Dark Mode** theme (with adaptive vector SVGs) is also included and can be toggled live via `T` or the toolbar.*

![OCToPy v3.1.1 Interactive Analysis — Period-Filtered NAS Browser, Longitudinal Progression Chart, Dual-Slider Retinal Thickness Viewer, Volumetric Pin ROIs, ★ Final Measurement Provenance & Interactive Fundus (SLO) Scan-Line Overlay](docs/screenshot_light.png)

---

## Prebuilt Installers — Windows & macOS (No Python Required)

Prebuilt standalone packages are built automatically via **GitHub Actions** (`Build Windows Executables` & `Build macOS App (.dmg)`) and published on **[GitHub Releases](https://github.com/alexgomb/octopy/releases)**:

### Windows 10/11
- **`OCToPy.exe` (`--onefile`):** Single portable executable — easiest to share; unpacks in a few seconds on launch.
- **`OCToPy-Windows-portable.zip` (`--onedir`):** Unzip once and launch `OCToPy.exe` inside — faster startup (~1 s) and fewer antivirus false positives.

> *First launch on Windows:* Because the executable is not signed with a commercial certificate, Windows SmartScreen may display *"Windows protected your PC"*. Click **More info → Run anyway** to launch.

### macOS (Apple Silicon M1–M4)
- **`OCToPy-macOS-arm64.dmg`:** Open the disk image and drag **`OCToPy.app`** into your **Applications** folder — includes Python 3.12 and all dependencies bundled inside.

> *First launch on macOS:* Because `OCToPy.app` is ad-hoc signed without a paid Apple Developer certificate, macOS Gatekeeper may block the initial launch. Open **System Settings → Privacy & Security → Open Anyway**, or run once in Terminal:
> ```bash
> xattr -cr /Applications/OCToPy.app
> ```

To compile locally using PyInstaller:
```bash
pip install -e ".[dev]"
python build_script.py --mode both    # Windows (--onefile + --onedir ZIP)
python build_script.py --mode macos   # macOS (OCToPy.app + OCToPy-macOS-arm64.dmg)
```

---

## Installation & Usage (Local Python)

Requires **Python 3.10+** on **Linux**, **Windows 10/11**, or **macOS**.

### 1. Clone and Create a Virtual Environment

**Linux / macOS:**
```bash
git clone https://github.com/alexgomb/octopy.git
cd octopy
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

**Windows 10/11 (PowerShell):**
```powershell
git clone https://github.com/alexgomb/octopy.git
cd octopy
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

*(Alternatively, install dependencies directly via `pip install -r requirements.txt`.)*

### 2. Run OCToPy

```bash
# Installed entry point
octopy

# Or directly via Python
python app.py

# Optionally pass an anonymized sample .e2e file or HEYEX patients/ directory on startup
python app.py sample_data/C_T001.E2E
```

*(Three anonymized, pre-segmented Spectralis `.E2E` sample volumes with Fundus SLO and scan-line geometry are bundled in [`sample_data/`](sample_data/) for immediate interactive and batch testing.)*

### 3. Connecting to a HEYEX NAS `patients/` Folder (Read-Only)

1. Ensure your HEYEX NAS `patients` directory is mounted locally on your system (Windows, macOS, or Linux; mounting read-only at the OS level is recommended when available).
2. Choose a **Period** window in the left sidebar (`Last 30 days` by default, or `Last 7 / 20 / 90 / 365 days`, `Custom days...`, or `All animals`) so only recent `*.pat` folders are scanned over the network.
3. Click **Connect NAS...** (`Ctrl+Shift+O`) and select the `patients` folder. OCToPy pre-filters folders by modification date, reads `.pdb` metadata in parallel read-only mode, and caches results in a local SQLite database so subsequent sessions open almost instantly.
4. Search by animal name, ID, date, or `*.pat` folder, select an animal to list its dated `.sdb` series (`Segmented` / `Unsegmented` / `Fundus only`), and click any OCT series to open it interactively. Click any scan line on the **Fundus (SLO)** image to jump directly to that B-scan, or click any point on the **Longitudinal Progression** chart (for multi-day exams) to switch visits.

> **Strict Read-Only NAS & Source Invariant:** OCToPy exclusively opens HEYEX database and `.e2e` source files with `open(..., "rb")`, closes handles immediately, stores its SQLite index cache strictly on the local PC, and enforces a centralized path guard (`safety.py`) that blocks **any** CSV, Excel, image, `.octopy.json`, unmodified `.e2e` copy, or batch write inside the connected NAS root, any `*.pat` folder, any directory containing `.pdb`/`.edb`/`.sdb` files, or any source `.e2e` folder.

---

## Exported Measurements & Project Formats

Exporting measurements from the Interactive Analysis workspace or Batch tab produces clean, analysis-ready tables suitable for **R**, **Python (`pandas`)**, and **Excel**:

| Output File / Excel Sheet | Granularity | Key Columns Included |
| --- | --- | --- |
| `*_summary.csv` / `Volume_Summary` | 1 row per OCT volume | Animal/patient metadata (`patient_name`, `patient_id`, `pat_folder`, `sex`, `dob`), exam metadata (`volume_id`, `laterality`, `acquisition_date`, `scaley_um_px`), provenance (`segmentation_source`, `modified_slices`, `operator_id`), `valid_slices`, `flagged_slices`, `volume_mean_um`, `volume_sd_um`, `volume_median_um`, `volume_min_um`, `volume_max_um`, `sector_1_mean_um .. sector_N_mean_um`, and optional `selected_*` final measurement columns |
| `*_slices_sectors.csv` / `Slices_and_Sectors` | 1 row per B-scan slice | Metadata identifiers + `slice_idx`, `slice_segmentation_source`, slice global stats (`mean_um`, `sd_um`, `median_um`, `min_um`, `max_um`, `valid_cols`, `valid_pct`), `quality_flag`, `quality_reason`, `included_in_summary`, and per-sector `sector_k_mean_um`, `sector_k_sd_um`, `sector_k_median_um` |
| `*_custom_rois.csv` / `Custom_ROIs` | 1 row per logical ROI + final **`TOTAL`** aggregate row | Metadata identifiers + `roi_id`, `roi_name`, `scope` (`slice` / `range` / `volume`), `slice_start`, `slice_end`, `x_start_px`, `x_end_px`, `x_start_pct`, `x_end_pct`, `n_slices_valid`, `n_slices_total`, `mean_um`, `sd_um`, `median_um`, `iqr_um`, `min_um`, `max_um`, `valid_cols`, `valid_pct` |
| `*_custom_rois_by_slice.csv` / `Custom_ROIs_By_Slice` | 1 row per `(ROI, slice)` pair | Metadata identifiers + `roi_id`, `roi_name`, `scope`, `slice_idx`, `included_in_summary`, `x_start_px`, `x_end_px`, `mean_um`, `sd_um`, `median_um`, `iqr_um`, `min_um`, `max_um`, `valid_cols`, `valid_pct` |
| `*_selected_measurement.csv` / `Selected_Measurement` | 1 row per exam (when designated) | Official final measurement decision (`timepoint_label`, `source_type`, `source_label`, `primary_metric`, `primary_value_um`, `mean_um`, `sd_um`, `median_um`, `iqr_um`, `min_um`, `max_um`, `slices_used`, `x_start_px..x_end_px`, `segmentation_source`, `reason_tag`, `note`, `operator_id`, `selected_at_utc`) |
| `*_longitudinal.csv` | 1 row per timepoint / OCT series | Metadata identifiers + `volume_id`, `source_file`, `laterality`, `exam_date`, `day_offset`, `mean_um`, `sd_um`, `median_um`, `valid_slices`, `total_slices`, `segmented` |
| `*.octopy.json` | External FAIR project (`schema_version: "3.1"`, backward-compatible with `"3.0"`) | Source SHA-256 fingerprint & `volume_key` (auto-relinks read-only source on reopen), `subject_metadata`, provenance (`segmentation_source`, `modified_slices`, `last_modified_utc`, `operator_id`), quality thresholds, volumetric/range/slice ROIs, edited ILM/BM contours, and live-verifiable `selected_measurement` block |

---

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+O` | Open standalone `.e2e` file(s) |
| `Ctrl+Shift+O` | Connect HEYEX NAS `patients/` folder (read-only) |
| `Ctrl+S` | Save external FAIR project & annotations (`.octopy.json`, outside NAS) |
| `Ctrl+P` | Open external `.octopy.json` project and auto-relink read-only source |
| `Ctrl+E` | Export measurements to CSV |
| `Ctrl+Shift+E` | Export measurements to formatted Excel (`.xlsx`) |
| `←` / `→` or Mouse Wheel | Step to previous / next B-scan slice (or click any SLO scan line) |
| `Ctrl` + Mouse Wheel | Zoom B-scan and synced thickness profile |
| `R` | Pin current horizontal sliding window as a Custom ROI (slice, range, or volume) |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo manual ILM/BM contour edit |
| `I` / `B` | Select `ILM (Upper)` / `BM (Lower)` layer while Edit Mode is active |
| `L` | Toggle ILM / BM contour overlay |
| `S` | Toggle `N` sector overlays |
| `W` | Toggle horizontal sliding window |
| `T` | Toggle Light / Dark theme |
| `0` | Reset B-scan and thickness profile view |
| `Ctrl+Q` | Exit |

---

## Development & Testing

```bash
pip install -e ".[dev]"

# Lint
ruff check src tests app.py build_script.py

# Automated unit, read-only NAS safety, spline, SLO geometry & headless PySide6/PyQtGraph UI tests
QT_QPA_PLATFORM=offscreen pytest -v
```

---

## Changelog

### [3.1.3] — 2026-12-22

#### Fixed
- **Exported Single B-Scans & Sparse Subsets with Non-Zero HEYEX `slice_id` (`.e2e` / `.sdb`):** Fixed a contour and SLO scan-line alignment bug when Heidelberg HEYEX exports an individual B-scan (or sparse subset) from a multi-slice series while preserving its original `slice_id` (e.g. slice `#2` or `#3` stored at `slice_idx = 1` or `2` with `num_slices = 1`). Previously, [`_extract_contours_from_oct_volume`](src/octopy/core/e2e_reader.py) and [`build_contour_set_from_dict`](src/octopy/core/heyex_binary.py) indexed only `0..num_slices-1`, falsely marking valid segmented B-scans as `Unsegmented` and dropping their Fundus (SLO) scan-line overlay. Added [`resolve_slice_indices`](src/octopy/core/heyex_binary.py) to align both ILM/BM contours and SLO B-scan positions via sorted present HEYEX slice keys without collapsing partially segmented full volumes, backed by unit tests in `tests/test_heyex_and_e2e.py`.

### [3.1.2] — 2026-12-18

#### Changed
- **Anonymized Segmented Sample Dataset (`sample_data/`):** Replaced legacy unsegmented `Test_file.e2e` with three fully anonymized, pre-segmented Heidelberg Spectralis `.E2E` volumes (`sample_data/C_T001.E2E`, `C_T002.E2E`, `C_T004.E2E`, `7` B-scans × `1536×496`, with ILM/BM contours and Fundus SLO scan-line geometry) archived on both GitHub and Zenodo for reproducible interactive and batch testing.
- **Documentation & GitHub Presentation:** Added interactive hero demo GIF (`docs/demo.gif`), evergreen direct Windows/macOS download buttons, refreshed v3.1 screenshot (`docs/screenshot_light.png`), and a `1280×640` Social Preview card (`docs/social_preview.png`).

### [3.1.1] — 2026-12-15

#### Fixed
- **Non-ASCII / Accented HEYEX Patient Names (`.pdb`, `.edb`, `.e2e`):** Replaced `oct-converter`'s ASCII-only `patient_id_structure` call in `src/octopy/core/heyex_binary.py` with a dedicated 127-byte chunk-9 parser decoding NUL-terminated strings via UTF-8 → Windows-1252 (`cp1252`) → Latin-1 fallback (fixing Spanish/European characters such as `ó`, `á`, `é`, `í`, `ú`, `ñ`, `ü`, `º` that previously caused `.pat` folder-name fallback), and isolated per-chunk parsing errors so a malformed chunk never aborts subsequent contours or laterality chunks.
- **Automatic Local NAS Cache Self-Healing:** Added a `parser_version` migration column to `NASIndexCache` (`src/octopy/core/nas_index.py`) so previously cached blank-name entries re-parse automatically once without requiring a manual cache wipe.

#### Added
- **Check for Updates (`Help → Check for Updates...` & `About`):** Added a zero-dependency, strictly on-demand background GitHub Releases update checker (`src/octopy/core/updater.py`) and platform-aware `UpdateDialog` offering direct Windows/macOS installer links or copyable Linux `git pull` update commands without automatic network calls on startup.
- **Accent-Insensitive NAS Animal Search:** Folded diacritics in the HEYEX NAS search box (`src/octopy/ui/sidebar.py`) so unaccented queries (e.g. `monaco`) seamlessly match accented patient names (e.g. `Mónaco`).

### [3.1.0] — 2026-12-11

#### Added
- **Auditable Final Measurement Selection (`.octopy.json` Schema `3.1`, Backward-Compatible with `3.0`):** Added one-click `☆ Use` → `★ Final` selection across all 5 measurement strategies (`Volume Summary`, `Active B-Scan`, `Sliding Window` with automatic ROI pinning respecting the active scope, `Sectors`, and `Custom ROIs`), with a primary metric selector (`Mean ± SD` vs. `Median (IQR)`), full statistical & geometric snapshot, optional experimental `timepoint_label` (e.g. `D+6`), preset `reason_tag`, free-text `note`, and exact subset segmentation provenance (`heyex` vs. `manual_corrected`).
- **Live Reproducibility Verification & Visual Reconstruction:** Reopening a saved `.octopy.json` against the read-only NAS/`.e2e` source automatically navigates to the exact slice/ROI, highlights the measured span in translucent gold on the B-scan, thickness profile, and Fundus (SLO), and verifies the recomputed value live (`✓ Verified` within `0.05 µm` vs. `⚠ Mismatch`).
- **Offline Read-Only Audit Mode (`MeasurementAuditDialog`):** Added `Audit...` with `Copy Audit Summary` and graceful read-only audit fallback (`Open Audit Summary (Read-Only)`) when inspecting `.octopy.json` files without access to the raw `.e2e`/NAS binaries.
- **Selected Measurement CSV & Excel Export:** Added `selected_*` columns to `Volume_Summary` (`*_summary.csv` and Excel `Volume_Summary`) plus conditional `*_selected_measurement.csv` and `Selected_Measurement` Excel sheet whenever a final measurement is designated.

### [3.0.0] — 2026-12-02

#### Added
- **Volumetric & Slice-Range Pin ROIs:** Added a Pin ROI scope selector (`Active Slice`, `All Slices (Volume)`, and `Slice Range [start..end]`) allowing a single horizontal anatomical band or lesion to be quantified across the entire B-scan volume or a custom slice interval. Displayed as one grouped row per logical ROI in the `Custom ROIs` table (with `Scope`, global `Mean ± SD`, `Median`, `Min–Max`, and `Slices` count respecting `Exclude Flagged`), and exported to both `Custom_ROIs` (including a final bold **`TOTAL`** summary row) and `Custom_ROIs_By_Slice` in CSV and 4-sheet formatted Excel (`.xlsx`) workbooks.
- **Optional Non-Destructive Manual ILM/BM Contour Editing:** Added an opt-in **Edit ILM/BM** mode (OFF by default) with pure-NumPy **Smooth Brush** (Gaussian smoothing + cosine feathering) and **Control Points** (Fritsch–Carlson PCHIP monotone cubic spline), `ILM`/`BM` hotkeys (`I`/`B`), `Ctrl+Z`/`Ctrl+Y` Undo/Redo, per-slice **Restore HEYEX**, live provenance pill (`HEYEX Original` vs. `Manual Corrected`), and instant recalculation of thickness profiles, sectors, ROIs, and quality flags.
- **Open FAIR External Project Format (`.octopy.json`) & Centralized Read-Only Safety Guard:** Introduced `src/octopy/core/project_io.py` (`schema_version: "3.0"`) storing SHA-256 source fingerprints for automatic read-only re-linking, provenance metadata (`segmentation_source`, `modified_slices`, optional `operator_id` in Settings), quality thresholds, volumetric ROIs, and edited contours, plus an optional **Export Unmodified `.e2e` Copy (Outside NAS)** action (SHA-256 verified). Enforced centralized `validate_output_path_outside_sources` (`src/octopy/core/safety.py`) across all exports, project saves, and batch runs so original HEYEX NAS, `*.pat`, and `.e2e` source folders can never be written to.
- **Interactive Fundus (SLO) Scan-Line Overlay & Click-to-Navigate:** Added `src/octopy/core/fundus_geometry.py` and interactive SLO overlays drawing all volume B-scan lines by default (`SLO Scan Lines` toggle), highlighting the active B-scan with its `x = 0` start orientation dot, projecting both the live sliding window and all pinned ROIs across their covered slices, and enabling direct click-to-navigate to any B-scan slice.

#### Fixed
- **HEYEX Latest-Record Eye Laterality (`OD ↔ OS`) & Multi-Block Chronological Parsing:** Fixed `_read_directory_chunks` to walk HEYEX `CMDb` directory blocks chronologically (`oldest → newest`, sorted by chunk offset) and updated `parse_edb` / `e2e_reader` to resolve post-acquisition eye-laterality changes from the latest chunks `5` → `3` → `11` (fixing cases where HEYEX kept chunk `11` frozen at initial acquisition eye after flipping `OD ↔ OS`). Also removed a premature `break` in `parse_pdb` and enhanced `scan_patients_directory` to validate cached `.pdb` `(mtime_ns, size)` on Windows/SMB shares.

### [2.1.0] — 2026-11-27

#### Added
- **Fast NAS Period Date-Range Pre-Filter & Parallel Cache:** Added a persisted `Period` selector in the HEYEX NAS browser (`Last 7 / 20 / 30 / 90 / 365 days`, `Custom days...`, or `All animals`; default 30 days) that filters `*.pat` folders using top-level directory `mtime` *before* touching subfolders, sorts newest-modified animals first, serves unchanged folders from local SQLite in zero SMB subfolder calls (with automatic schema migration), and reads cold folders concurrently via a bounded read-only worker pool.
- **Interactive Longitudinal Multi-Day Progression Chart (`LongitudinalTimelineWidget`):** Automatically displays above the B-scan viewer for animals with OCT records across **≥ 2 distinct calendar days** (and hides automatically for single-day exams). Plots `OS (Left)` and `OD (Right)` retinal thickness trajectories (`Mean ± SD`) computed in milliseconds directly from `.edb` contours without loading `.sdb` pixel data, unmistakably highlights the currently open timepoint (`★`, vertical dashed cursor, and edge-safe callout badge), supports click-to-open timepoint navigation, collapses with one click, and exports to `*_longitudinal.csv`.
- **Streamlined NAS Tables & Expanded Test Coverage:** Removed redundant `Folder` and `Series` columns from the NAS browser (retaining them in tooltips and search) so animal names and exam dates have maximum width (`Animal / Patient · Date` and `Date · Eye · Sl · Status`), plus 4 new automated test suites (`39` passing tests total) verifying date pre-filtering, zero-subfolder cache hits, `.edb`-only quick thickness parity with `analyze_volume`, longitudinal CSV round-trip, and headless UI behavior.

### [2.0.0] — 2026-11-27

#### Added
- **PySide6 + PyQtGraph Desktop Workstation (`src/octopy/`):** Complete modular migration with cross-platform Linux, Windows 10/11, and macOS support, adaptive **Light / Dark** themes (`QSettings` persistence), and pure-vector SVG **OCToPy** & **UMH · nBio** institutional branding (sidebar, window icon, README, and institutional About dialog).
- **Strictly Read-Only HEYEX NAS Browser (`patients/*.pat`):** Background `.pat`/`.pdb` scanner with local SQLite metadata cache, virtualized searchable animal table, canonical filename filtering (ignoring duplicate backup copies like `*(1).edb`), lazy `.edb`/`.sdb` series inspection, and automatic joining of Heidelberg contours (`contour0`/`contour1`), `scaley`, and eye laterality (`L`/`R`).
- **Dual-Slider Retinal Thickness Analyzer:** Volume slice slider + interactive draggable horizontal sliding window (`LinearRegionItem`), configurable `N` sectors (`2–10`), editable named Custom ROIs, pixel-aligned X-linked thickness profile plot, side Fundus (SLO) preview, and automatic anomaly/quality flagging (`OK`, `UNSEGMENTED`, `LOW_COVERAGE`, `OUT_OF_RANGE`, `INVERTED`).
- **Clean CSV & Multi-Sheet Excel (`.xlsx`) Exporters:** Rectangular UTF-8-BOM CSV files (`_summary.csv`, `_slices_sectors.csv`, `_custom_rois.csv`), formatted 3-sheet `.xlsx` workbooks (`openpyxl`), annotated PNG capture, and upgraded Batch Processing tab supporting both `.e2e` folders and read-only HEYEX `patients/` directories.
- **Automated Test Suite (`tests/`):** 35 `pytest` + `pytest-qt` tests covering `.e2e` loading, HEYEX canonical parsing, strictly read-only NAS cache verification, thickness/sector/ROI/anomaly math, CSV/Excel/image export round-trips, pure-vector SVG validation, and headless UI workflows.

#### Removed
- Removed legacy `Dockerfile` and obsolete `CustomTkinter` modules (`core/`, `ui/`) in favor of the local Python `src/octopy/` package (preserving root `app.py` as a compatible launcher).

### [1.0.0]

#### Added
- Initial `CustomTkinter` desktop extractor for Heidelberg `.e2e` files supporting single-file preview, batch PNG/multi-page TIFF export, fundus image extraction, anatomical aspect-ratio scaling, and automatic scale bar rendering.

---

## Citation

If you use **OCToPy** in your research, please cite the archived Zenodo release using the DOI [`10.5281/zenodo.24720439`](https://doi.org/10.5281/zenodo.24720439) or GitHub's **"Cite this repository"** button (powered by [`CITATION.cff`](CITATION.cff)).

---

## Research Group, Contributors & License

- **Research Group:** Grupo nBio, Instituto de Bioingeniería, Universidad Miguel Hernández (`http://nbio.umh.es`) · [GitHub](https://github.com/alexgomb) · [LinkedIn](https://www.linkedin.com/in/alejandro-gombau/)
- **AI-Assisted Development:** [Gemini](https://github.com/gemini-code-assist) (`@gemini-code-assist`) & [Antigravity](https://github.com/apps/antigravity-for-github)
- **License:** [MIT License](LICENSE)
