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
  <a href="https://github.com/alexgomb/octopy/releases"><img src="https://img.shields.io/badge/Version-v2.1.1-0F766E?style=for-the-badge" alt="Version v2.1.1" /></a>
  <a href="https://doi.org/10.5281/zenodo.24720439"><img src="https://img.shields.io/badge/DOI-10.5281%2Fzenodo.24720439-1D4ED8?style=for-the-badge&logo=zenodo&logoColor=white" alt="Zenodo DOI 10.5281/zenodo.24720439" /></a>
  <a href="https://github.com/alexgomb/octopy/actions/workflows/ci.yml"><img src="https://img.shields.io/badge/CI-Linux%20%7C%20Windows%20%7C%20macOS-2563EB?style=for-the-badge&logo=githubactions&logoColor=white" alt="CI Workflows" /></a>
  <a href="https://github.com/alexgomb/octopy/actions/workflows/release-windows.yml"><img src="https://img.shields.io/badge/Windows-.exe%20Build-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Windows Executables" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/HEYEX%20NAS-Read--Only%20Safe-166534?style=for-the-badge" alt="HEYEX NAS Read-Only Safe" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-334155?style=for-the-badge&logo=open-source-initiative&logoColor=white" alt="MIT License" /></a>
</p>

</div>

---

## Overview

**OCToPy** is a local Python desktop workstation (`PySide6` + `PyQtGraph`) designed for vision-science laboratories acquiring retinal Optical Coherence Tomography (OCT) scans with **Heidelberg Spectralis** systems (rodent preclinical models such as *rd10*, laser-induced CNV, and clinical human exams).

In addition to extracting anatomically scaled B-scans and SLO fundus images from standalone **`.e2e`** exports, OCToPy connects **strictly read-only** to a live **HEYEX NAS `patients/` database** (`*.pat` folders containing `.pdb`, `.edb`, and `.sdb` files), joins Heidelberg retinal layer segmentations (`ILM` / `BM-RPE`) with raw B-scans on the fly, and provides dual-slider regional thickness quantification with clean CSV and formatted Excel (`.xlsx`) export.

### Key Features

- **Fast, Strictly Read-Only HEYEX NAS Browser (`patients/*.pat`):**
  - **Period Date-Range Pre-Filter (`Last 7 / 20 / 30 / 90 / 365 days`, Custom `N` days, or `All animals`; default 30 days):** Skips older `*.pat` folders using top-level directory modification timestamps *before* entering any subfolder, avoiding thousands of SMB/CIFS round-trips on large lab archives and sorting the most recently acquired animals first.
  - Reads `.pdb` metadata in binary read-only mode (`"rb"`) across a bounded worker pool and stores an incremental **local SQLite cache** strictly inside the local user app-data directory (zero subfolder calls on cache hits; **never writing or locking files on the NAS**).
  - Lazily inspects `.edb` and `.sdb` headers when an animal is selected, automatically ignores duplicate backup copies (e.g., `00000011 (1).edb`), tags series as `Segmented`, `Unsegmented`, or `Fundus only`, and joins `.edb` contours (`contour0` = ILM, `contour1` = BM/RPE), axial scale (`scaley`), and eye laterality (`L`/`R`) with `.sdb` B-scan images.
- **Longitudinal Multi-Day Progression Chart (`PyQtGraph`):**
  - Automatically appears whenever an animal has OCT records spanning **≥ 2 distinct calendar days** (and stays neatly hidden for single-day exams).
  - Computes retinal thickness (`Mean ± SD`) across every timepoint directly from `.edb` contours in milliseconds (without loading `.sdb` pixel volumes), plots separate progression lines for **OS (Left)** and **OD (Right)**, unmistakably highlights the **currently active timepoint** (`★` + vertical dashed cursor + callout badge), lets you **click any point on the chart** to jump straight to that visit, and exports cleanly to `*_longitudinal.csv`.
- **Standalone `.e2e` Multi-Volume Support:** Open individual `.e2e` / `.E2E` files or entire folders, supporting multi-volume exams across mixed horizontal resolutions (`384`, `512`, `768`, `1536 px`) while preserving exact `496 px` axial resolution (`~3.872 µm/px`).
- **Dual-Slider Interactive Thickness Viewer (`PyQtGraph`):**
  - **Volume Slice Slider (`0..N-1`):** Step through every B-scan (slider, `◀`/`▶`, arrow keys, or mouse wheel) with `ILM` (emerald) and `BM/RPE` (coral) contour overlays, optional anatomical aspect ratio, and side-by-side **Fundus (SLO)** preview.
  - **Configurable `N` Horizontal Sectors (`2–10`):** Divides each B-scan evenly across X with translucent sector overlays, live mean labels, and full per-sector statistics (`Mean`, `SD`, `Median`, `Min–Max`, `Valid %`).
  - **Horizontal Sliding Window & Named Custom ROIs:** Drag the interactive region directly on the B-scan or scrub the horizontal `Window X` slider to measure any sub-region in real time, then press **`R`** (*Pin ROI*) to save multiple named custom regions per slice (e.g., *Lesion* vs. *Control*) and jump back to any ROI with a click.
  - **X-Linked Thickness Profile Plot:** Pixel-for-pixel horizontally locked thickness curve (`µm` vs. `px`) directly beneath the B-scan showing the full slice profile, mean reference line, sectors, and sliding window.
- **Automatic Segmentation Quality & Anomaly Flagging:** Flags slices where automatic HEYEX segmentation fails on thin/noisy rodent retinas (`UNSEGMENTED`, `LOW_COVERAGE`, `OUT_OF_RANGE`, `INVERTED`) with configurable physiological thresholds (`Settings`) and one-click exclusion from volume averages.
- **Clean Tabular CSV, Multi-Sheet Excel (`.xlsx`), Image & Batch Export:**
  - Exports rectangular UTF-8-BOM CSV files (`_summary.csv`, `_slices_sectors.csv`, `_custom_rois.csv`, and `_longitudinal.csv`) or a single formatted 3-sheet Excel workbook (`Volume_Summary`, `Slices_and_Sectors`, `Custom_ROIs`) containing full animal/patient metadata.
  - Preserves calibrated **PNG** slices, **multi-page TIFF** stacks, **Fundus PNG**, and **Annotated B-Scan + Profile PNG** export, plus a dedicated **Batch Processing** tab supporting both `.e2e` folders and read-only HEYEX `patients/` directories.
- **Light & Dark Themes:** Live theme switcher (`T`) with adaptive vector SVGs (OCToPy emblem & UMH · nBio institutional banner) and automatic `QSettings` persistence.

---

## Technology Stack

<p>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/PySide6-Qt%206-41CD52?style=for-the-badge&logo=qt&logoColor=white" alt="PySide6 Qt 6" />
  <img src="https://img.shields.io/badge/PyQtGraph-Interactive%20OCT%20Canvas-0C4A6E?style=for-the-badge&logo=python&logoColor=white" alt="PyQtGraph" />
  <img src="https://img.shields.io/badge/oct--converter-Heidelberg%20E2E%2FSDB-1E3A5F?style=for-the-badge" alt="oct-converter" />
  <img src="https://img.shields.io/badge/NumPy-Thickness%20Engine-013243?style=for-the-badge&logo=numpy&logoColor=white" alt="NumPy" />
  <img src="https://img.shields.io/badge/OpenCV%20Headless-Scaling%20%26%20Overlays-5C3EE8?style=for-the-badge&logo=opencv&logoColor=white" alt="OpenCV Headless" />
  <img src="https://img.shields.io/badge/OpenPyXL-Multi--Sheet%20.xlsx-1D6F42?style=for-the-badge" alt="OpenPyXL" />
  <img src="https://img.shields.io/badge/SQLite-Local%20NAS%20Cache-003B57?style=for-the-badge&logo=sqlite&logoColor=white" alt="SQLite" />
  <img src="https://img.shields.io/badge/pytest-39%20Tests-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white" alt="pytest" />
  <img src="https://img.shields.io/badge/Ruff-Linter-D7FF64?style=for-the-badge&logo=ruff&logoColor=1E293B" alt="Ruff" />
</p>

---

## Architecture

OCToPy cleanly separates read-only binary parsing, NumPy quantitative analysis, tabular/image exporters, and the `PySide6` + `PyQtGraph` desktop interface inside `src/octopy/`. Contours are stored in a decoupled `ContourSet` model so future manual contour editing or ML segmentation backends plug in without changing the viewer or export pipeline.

```mermaid
flowchart TB
    subgraph INPUT["Strictly Read-Only Sources"]
        NAS["HEYEX NAS Folder (patients/*.pat: .pdb + .edb + .sdb)"]
        E2E["Standalone .e2e Files & Folders"]
    end

    subgraph CORE["Core Engine — src/octopy/core/ (Pure Python & NumPy)"]
        direction TB
        HB["heyex_binary.py — Canonical .pdb/.edb/.sdb Parser (Single-Read SMB Safe)"]
        NI["nas_index.py — Date-Filtered Scanner + Local SQLite Cache (Zero NAS Writes)"]
        ER["e2e_reader.py — Multi-Volume .e2e Loader (oct-converter)"]
        AN["analysis.py — Axial Thickness (µm), Sectors, ROIs, Quality Flags & Longitudinal Engine"]
        EX["exporters.py — UTF-8 CSVs, Timeline CSV, 3-Sheet .xlsx, PNG/TIFF/Fundus & Batch"]
        HB --> NI
        NI --> AN
        ER --> AN
        AN --> EX
    end

    subgraph UI["Desktop Workstation — src/octopy/ui/ (PySide6 + PyQtGraph)"]
        direction TB
        SB["sidebar.py — Date-Filtered NAS Table, Exam Dates, .e2e List, Controls & Metadata"]
        LW["longitudinal_widget.py — Multi-Day OS/OD Line Chart with Active Timepoint Highlight"]
        VW["viewer.py — B-Scan ImageItem, ILM/BM Curves, Sectors, LinearRegionItem & X-Linked Profile"]
        MP["metrics_panel.py — KPI Cards, Sectors Table, Editable Custom ROIs & Export Bar"]
        BT["batch_tab.py — Multi-Format Batch Processor with Read-Only Output Safety Guard"]
        MW["main_window.py + themes.py — Light/Dark QSS, Vector SVGs, QSettings & Shortcuts"]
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
    class HB,NI,ER,AN,EX core
    class SB,LW,VW,MP,BT,MW ui
```

| Layer | Module(s) | Responsibility |
| --- | --- | --- |
| **Domain Models** | `src/octopy/core/models.py` | Typed dataclasses (`PatientMetadata`, `SeriesSummary`, `ContourSet`, `OCTSeriesData`, `CustomROI`, `VolumeAnalysis`, `LongitudinalPoint`) |
| **HEYEX NAS Engine** | `heyex_binary.py`, `nas_index.py` | Read-only `.pdb`/`.edb`/`.sdb` binary parser, date-window pre-filter, local SQLite cache & lazy series join |
| **E2E Reader** | `src/octopy/core/e2e_reader.py` | Multi-volume `.e2e` loader with embedded contours, fundus images, and scan positions |
| **Thickness Engine** | `src/octopy/core/analysis.py` | Axial thickness (`µm`), `N` horizontal sectors, sliding-window stats, custom ROIs, anomaly flagging & instant `.edb` longitudinal timelines |
| **Exporters & Batch** | `src/octopy/core/exporters.py` | Rectangular UTF-8-BOM CSVs (including longitudinal CSV), 3-sheet formatted `.xlsx`, PNG/TIFF/Fundus images, batch processor |
| **Desktop UI** | `src/octopy/ui/*.py` | `PySide6` + `PyQtGraph` interactive workstation, longitudinal progression strip, Light/Dark QSS, 2× HiDPI vector SVG branding |
| **Automated Tests** | `tests/test_*.py` | `ruff` + `pytest` + `pytest-qt` (**39 automated unit, read-only safety & headless UI tests**) |

---

## Screenshot

> *Note: All animal identifiers, IDs, folder paths, and acquisition dates shown below are anonymized demonstration values. A full **Dark Mode** theme (with adaptive vector SVGs) is also included and can be toggled live via `T` or the toolbar.*

![OCToPy v2.1 Interactive Analysis — Period-Filtered NAS Browser, Longitudinal Progression Chart, Dual-Slider Retinal Thickness Viewer & Fundus SLO](docs/screenshot_light.png)

---

## Windows Executables (No Python Required)

Prebuilt Windows 10/11 executables are generated automatically via **GitHub Actions** (`Build Windows Executables`) and published on **[GitHub Releases](https://github.com/alexgomb/octopy/releases)** (and as workflow artifacts on every manual build):

- **`OCToPy.exe` (`--onefile`):** Single portable executable — easiest to share; unpacks in a few seconds on launch.
- **`OCToPy-Windows-portable.zip` (`--onedir`):** Unzip once and launch `OCToPy.exe` inside — faster startup (~1 s) and fewer antivirus false positives.

> *First launch on Windows:* Because the executable is not signed with a commercial certificate, Windows SmartScreen may display *"Windows protected your PC"*. Click **More info → Run anyway** to launch.

To compile locally on Windows/Linux/macOS using PyInstaller:
```bash
pip install -e ".[dev]"
python build_script.py --mode both   # or --mode onefile / --mode onedir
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

# Optionally pass an .e2e file or HEYEX patients/ directory on startup
python app.py Test_file.e2e
```

### 3. Connecting to a HEYEX NAS `patients/` Folder (Read-Only)

1. Ensure your HEYEX NAS `patients` directory is mounted locally on your system (Windows, macOS, or Linux; mounting read-only at the OS level is recommended when available).
2. Choose a **Period** window in the left sidebar (`Last 30 days` by default, or `Last 7 / 20 / 90 / 365 days`, `Custom days...`, or `All animals`) so only recent `*.pat` folders are scanned over the network.
3. Click **Connect NAS...** (`Ctrl+Shift+O`) and select the `patients` folder. OCToPy pre-filters folders by modification date, reads `.pdb` metadata in parallel read-only mode, and caches results in a local SQLite database so subsequent sessions open almost instantly.
4. Search by animal name, ID, date, or `*.pat` folder, select an animal to list its dated `.sdb` series (`Segmented` / `Unsegmented` / `Fundus only`), and click any OCT series to open it interactively. For animals scanned across **multiple days**, the **Longitudinal Progression** line chart appears automatically above the B-scan—highlighting the active timepoint and letting you click any point to jump directly to that visit.

> **Read-Only NAS Guarantee:** OCToPy exclusively opens HEYEX database files with `open(..., "rb")`, closes handles immediately, stores its SQLite index cache strictly on the local PC, and blocks batch export if the destination overlaps the source folder.

---

## Exported Measurements Reference

Exporting measurements from the Interactive Analysis workspace or Batch tab produces clean, analysis-ready tables suitable for **R**, **Python (`pandas`)**, and **Excel**:

| Output File / Excel Sheet | Granularity | Key Columns Included |
| --- | --- | --- |
| `*_summary.csv` / `Volume_Summary` | 1 row per OCT volume | Animal/patient metadata (`patient_name`, `patient_id`, `pat_folder`, `sex`, `dob`), exam metadata (`volume_id`, `laterality`, `acquisition_date`, `scaley_um_px`), `valid_slices`, `flagged_slices`, `volume_mean_um`, `volume_sd_um`, `volume_median_um`, `volume_min_um`, `volume_max_um`, and `sector_1_mean_um .. sector_N_mean_um` |
| `*_slices_sectors.csv` / `Slices_and_Sectors` | 1 row per B-scan slice | Metadata identifiers + `slice_idx`, slice global stats (`mean_um`, `sd_um`, `median_um`, `min_um`, `max_um`, `valid_cols`, `valid_pct`), `quality_flag`, `quality_reason`, `included_in_summary`, and per-sector `sector_k_mean_um`, `sector_k_sd_um`, `sector_k_median_um` |
| `*_custom_rois.csv` / `Custom_ROIs` | 1 row per pinned custom ROI | Metadata identifiers + `slice_idx`, `roi_name`, `x_start_px`, `x_end_px`, `x_start_pct`, `x_end_pct`, `mean_um`, `sd_um`, `median_um`, `min_um`, `max_um`, `valid_cols`, `valid_pct` |
| `*_longitudinal.csv` | 1 row per timepoint / OCT series | Metadata identifiers + `volume_id`, `source_file`, `laterality`, `exam_date`, `day_offset`, `mean_um`, `sd_um`, `median_um`, `valid_slices`, `total_slices`, `segmented` |

---

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+O` | Open standalone `.e2e` file(s) |
| `Ctrl+Shift+O` | Connect HEYEX NAS `patients/` folder (read-only) |
| `Ctrl+E` | Export measurements to CSV |
| `Ctrl+Shift+E` | Export measurements to formatted Excel (`.xlsx`) |
| `←` / `→` or Mouse Wheel | Step to previous / next B-scan slice |
| `Ctrl` + Mouse Wheel | Zoom B-scan and synced thickness profile |
| `R` | Pin current horizontal sliding window as a Custom ROI |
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

# Automated unit, read-only NAS safety & headless PySide6/PyQtGraph UI tests
QT_QPA_PLATFORM=offscreen pytest -v
```

---

## Changelog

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
