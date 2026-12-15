"""Left navigation sidebar: fast date-filtered read-only HEYEX NAS browser, .e2e loader & controls."""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    QThread,
    Signal,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableView,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from octopy import APP_NAME
from octopy.core.analysis import (
    build_longitudinal_timeline,
    build_longitudinal_timeline_from_series,
)
from octopy.core.e2e_reader import load_e2e_file
from octopy.core.heyex_binary import EDBStudyData
from octopy.core.models import (
    NASPatientRecord,
    OCTSeriesData,
    PatientMetadata,
    QualityThresholds,
    SeriesSummary,
)
from octopy.core.nas_index import (
    NASIndexCache,
    list_patient_series,
    load_series_from_summary,
    scan_patients_directory,
)
from octopy.ui.branding import render_octopy_pixmap, render_umh_nbio_pixmap

# ---------------------------------------------------------------------------
# Virtualized Table Model (scales effortlessly to thousands of *.pat animals)
# ---------------------------------------------------------------------------


def _fold_search_text(text: str) -> str:
    """Fold accents and case so typing 'Monaco' matches 'Mónaco' (and vice versa)."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").casefold()


class NASPatientTableModel(QAbstractTableModel):
    """High-performance virtual table model backing the searchable HEYEX animal list."""

    COLUMNS = ("Animal / Patient", "Date")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._records: list[NASPatientRecord] = []

    def clear(self) -> None:
        self.beginResetModel()
        self._records.clear()
        self.endResetModel()

    def append_batch(self, batch: list[NASPatientRecord]) -> None:
        if not batch:
            return
        start = len(self._records)
        self.beginInsertRows(QModelIndex(), start, start + len(batch) - 1)
        self._records.extend(batch)
        self.endInsertRows()

    def record_at(self, row: int) -> NASPatientRecord | None:
        if 0 <= row < len(self._records):
            return self._records[row]
        return None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._records)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        rec = self._records[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return rec.patient.display_name
            if col == 1:
                return rec.modified_date_str or "—"
        elif role == Qt.ItemDataRole.ToolTipRole:
            return (
                f"{rec.patient.display_name}\n"
                f"Modified: {rec.modified_date_str or '—'}\n"
                f"Folder: {rec.pat_folder} · Series: {rec.sdb_count}"
            )
        elif role == Qt.ItemDataRole.UserRole:
            p = rec.patient
            return _fold_search_text(
                f"{p.display_name} {p.first_name} {p.surname} {p.patient_id} "
                f"{rec.pat_folder} {rec.modified_date_str}"
            )
        elif role == Qt.ItemDataRole.TextAlignmentRole and col == 1:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None


# ---------------------------------------------------------------------------
# Background QThread Workers (non-blocking SMB/NAS & E2E IO)
# ---------------------------------------------------------------------------


class NASScanWorker(QThread):
    batch_ready = Signal(list)
    progress_changed = Signal(int, int)
    totals_discovered = Signal(int, int)  # matched_count, total_pat_folders
    finished_scan = Signal(int, int, str)  # matched_count, total_pat_folders, error_msg

    def __init__(
        self,
        patients_dir: Path,
        cache: NASIndexCache,
        days_limit: int | None = 30,
        force_refresh: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._patients_dir = patients_dir
        self._cache = cache
        self._days_limit = days_limit
        self._force_refresh = force_refresh
        self._cancelled = False
        self._total_all = 0

    def cancel(self) -> None:
        self._cancelled = True

    def _on_totals(self, matched: int, total_all: int) -> None:
        self._total_all = total_all
        self.totals_discovered.emit(matched, total_all)

    def run(self) -> None:
        try:
            records = scan_patients_directory(
                self._patients_dir,
                cache=self._cache,
                progress_cb=lambda cur, tot: self.progress_changed.emit(cur, tot),
                batch_cb=lambda batch: self.batch_ready.emit(batch),
                cancel_check=lambda: self._cancelled,
                force_refresh=self._force_refresh,
                days_limit=self._days_limit,
                total_found_cb=self._on_totals,
            )
            self.finished_scan.emit(len(records), self._total_all, "")
        except Exception as exc:
            self.finished_scan.emit(0, self._total_all, str(exc))


class PatientSeriesListWorker(QThread):
    # NASPatientRecord, summaries, edb_cache, longitudinal_points, err
    series_ready = Signal(object, list, dict, list, str)

    def __init__(
        self,
        record: NASPatientRecord,
        thresholds: QualityThresholds,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._record = record
        self._thresholds = thresholds

    def run(self) -> None:
        try:
            summaries, edb_cache = list_patient_series(self._record.pat_dir, self._record.patient)
            timeline = build_longitudinal_timeline(summaries, edb_cache, thresholds=self._thresholds)
            self.series_ready.emit(self._record, summaries, edb_cache, timeline, "")
        except Exception as exc:
            self.series_ready.emit(self._record, [], {}, [], str(exc))


class SeriesLoadWorker(QThread):
    loaded = Signal(object, str)  # OCTSeriesData | None, err

    def __init__(
        self,
        summary: SeriesSummary,
        patient: PatientMetadata,
        edb_cache: dict[Path, EDBStudyData] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._summary = summary
        self._patient = patient
        self._edb_cache = edb_cache

    def run(self) -> None:
        try:
            data = load_series_from_summary(self._summary, self._patient, edb_cache=self._edb_cache)
            if data is None:
                self.loaded.emit(None, "This series contains no OCT B-scans (Fundus only).")
            else:
                self.loaded.emit(data, "")
        except Exception as exc:
            self.loaded.emit(None, str(exc))


class E2ELoadWorker(QThread):
    loaded = Signal(list, str)  # list[OCTSeriesData], err

    def __init__(self, paths: list[Path], parent=None) -> None:
        super().__init__(parent)
        self._paths = paths

    def run(self) -> None:
        loaded_all: list[OCTSeriesData] = []
        errors: list[str] = []
        for path in self._paths:
            try:
                loaded_all.extend(load_e2e_file(path))
            except Exception as exc:
                errors.append(f"{path.name}: {exc}")
        self.loaded.emit(loaded_all, "\n".join(errors))


# ---------------------------------------------------------------------------
# Sidebar Widget
# ---------------------------------------------------------------------------


class SidebarWidget(QWidget):
    """Unified left sidebar hosting fast date-filtered NAS browser, .e2e loader & controls."""

    series_selected = Signal(object)  # OCTSeriesData
    patient_timeline_ready = Signal(object, list)  # PatientMetadata | None, list[LongitudinalPoint]
    controls_changed = Signal()
    status_message = Signal(str)
    nas_folder_connected = Signal(str)
    nas_days_filter_changed = Signal(int)  # 0 means All, >0 means last N days

    def __init__(
        self,
        cache: NASIndexCache,
        dark_mode: bool = False,
        default_days_limit: int = 30,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._cache = cache
        self._dark_mode = dark_mode
        self._thresholds = QualityThresholds()
        self._nas_root: Path | None = None
        self._active_patient_rec: NASPatientRecord | None = None
        self._active_edb_cache: dict[Path, EDBStudyData] = {}
        self._active_summaries: list[SeriesSummary] = []
        self._e2e_series: list[OCTSeriesData] = []

        self._scan_worker: NASScanWorker | None = None
        self._series_list_worker: PatientSeriesListWorker | None = None
        self._series_load_worker: SeriesLoadWorker | None = None
        self._e2e_load_worker: E2ELoadWorker | None = None

        self.setMinimumWidth(315)
        self.setMaximumWidth(420)
        self._build_ui(default_days_limit)

    def _build_ui(self, default_days_limit: int) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(8)

        # Compact App Header with OCToPy SVG Logo
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        self.lbl_app_logo = QLabel()
        self.lbl_app_logo.setPixmap(render_octopy_pixmap(38, dark_mode=self._dark_mode))
        brand_row.addWidget(self.lbl_app_logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        lbl_title = QLabel(APP_NAME)
        lbl_title.setObjectName("AppBrandTitle")
        lbl_sub = QLabel("OCT & HEYEX Retinal Analyzer")
        lbl_sub.setObjectName("MutedLabel")
        title_col.addWidget(lbl_title)
        title_col.addWidget(lbl_sub)
        brand_row.addLayout(title_col, stretch=1)
        outer.addLayout(brand_row)

        # Source Switcher Tabs: HEYEX NAS (Read-Only) vs Standalone .e2e
        self.source_tabs = QTabWidget()
        self.source_tabs.addTab(self._build_nas_tab(default_days_limit), "HEYEX NAS")
        self.source_tabs.addTab(self._build_e2e_tab(), ".e2e Files")
        outer.addWidget(self.source_tabs, stretch=4)

        # Compact Metadata + Measurement Controls in clean lower tabs
        self.info_tabs = QTabWidget()

        ctrl_tab = QWidget()
        ctrl_grid = QGridLayout(ctrl_tab)
        ctrl_grid.setContentsMargins(8, 8, 8, 8)
        ctrl_grid.setVerticalSpacing(5)
        ctrl_grid.setHorizontalSpacing(8)

        self.chk_contours = QCheckBox("ILM / BM Contours")
        self.chk_contours.setChecked(True)
        self.chk_contours.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_contours, 0, 0)

        self.chk_sectors = QCheckBox("Show Sectors")
        self.chk_sectors.setChecked(True)
        self.chk_sectors.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_sectors, 0, 1)

        self.chk_window = QCheckBox("Sliding Window")
        self.chk_window.setChecked(True)
        self.chk_window.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_window, 1, 0)

        self.chk_scale = QCheckBox("Anatomical Scale")
        self.chk_scale.setChecked(False)
        self.chk_scale.setToolTip("Display B-scan with pixel_spacing X/Z anatomical ratio")
        self.chk_scale.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_scale, 1, 1)

        self.chk_fundus = QCheckBox("Show Fundus")
        self.chk_fundus.setChecked(True)
        self.chk_fundus.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_fundus, 2, 0)

        self.chk_scan_lines = QCheckBox("SLO Scan Lines")
        self.chk_scan_lines.setChecked(True)
        self.chk_scan_lines.setToolTip(
            "Overlay volume B-scan lines, active slice, sliding window & pinned ROIs on Fundus (SLO)"
        )
        self.chk_scan_lines.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_scan_lines, 2, 1)

        self.chk_exclude_flagged = QCheckBox("Exclude Flagged")
        self.chk_exclude_flagged.setChecked(True)
        self.chk_exclude_flagged.setToolTip(
            "Exclude slices flagged as anomalous from volume summary averages"
        )
        self.chk_exclude_flagged.toggled.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.chk_exclude_flagged, 3, 0, 1, 2)

        ctrl_grid.addWidget(QLabel("Sectors (N):"), 4, 0)
        self.spin_sectors = QSpinBox()
        self.spin_sectors.setRange(2, 10)
        self.spin_sectors.setValue(5)
        self.spin_sectors.valueChanged.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.spin_sectors, 4, 1)

        ctrl_grid.addWidget(QLabel("Window Width (%):"), 5, 0)
        self.spin_window_pct = QSpinBox()
        self.spin_window_pct.setRange(5, 50)
        self.spin_window_pct.setSuffix(" %")
        self.spin_window_pct.setValue(15)
        self.spin_window_pct.valueChanged.connect(lambda *_: self.controls_changed.emit())
        ctrl_grid.addWidget(self.spin_window_pct, 5, 1)

        self.info_tabs.addTab(ctrl_tab, "Display && Controls")

        meta_tab = QWidget()
        meta_form = QFormLayout(meta_tab)
        meta_form.setContentsMargins(10, 8, 10, 8)
        meta_form.setVerticalSpacing(4)
        meta_form.setHorizontalSpacing(8)

        self.lbl_meta_name = QLabel("—")
        self.lbl_meta_name.setWordWrap(True)
        self.lbl_meta_id = QLabel("—")
        self.lbl_meta_eye = QLabel("—")
        self.lbl_meta_date = QLabel("—")
        self.lbl_meta_dims = QLabel("—")
        self.lbl_meta_scale = QLabel("—")
        self.lbl_meta_seg = QLabel("—")

        meta_form.addRow("Animal / Patient:", self.lbl_meta_name)
        meta_form.addRow("ID / Folder:", self.lbl_meta_id)
        meta_form.addRow("Eye / Slices:", self.lbl_meta_eye)
        meta_form.addRow("Acquired:", self.lbl_meta_date)
        meta_form.addRow("Dimensions:", self.lbl_meta_dims)
        meta_form.addRow("Axial Scale (Z):", self.lbl_meta_scale)
        meta_form.addRow("Segmentation:", self.lbl_meta_seg)

        self.info_tabs.addTab(meta_tab, "Metadata")
        self.info_tabs.setMaximumHeight(222)
        outer.addWidget(self.info_tabs, stretch=0)

        # Institutional UMH · nBio Vector Banner Footer
        self.lbl_umh_banner = QLabel()
        self.lbl_umh_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_umh_banner.setPixmap(render_umh_nbio_pixmap(width=230, dark_mode=self._dark_mode))
        outer.addWidget(self.lbl_umh_banner)

    def _build_nas_tab(self, default_days_limit: int) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)

        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.btn_connect_nas = QPushButton("Connect NAS...")
        self.btn_connect_nas.setObjectName("PrimaryButton")
        self.btn_connect_nas.setToolTip("Select HEYEX patients/ directory (opened strictly read-only)")
        self.btn_connect_nas.clicked.connect(self.prompt_connect_nas)
        top_row.addWidget(self.btn_connect_nas, stretch=1)

        self.btn_refresh_nas = QPushButton("Refresh")
        self.btn_refresh_nas.setEnabled(False)
        self.btn_refresh_nas.setToolTip("Re-scan NAS patients/ folder for newly added animals")
        self.btn_refresh_nas.clicked.connect(lambda: self.refresh_nas(force=True))
        top_row.addWidget(self.btn_refresh_nas)
        layout.addLayout(top_row)

        path_row = QHBoxLayout()
        self.lbl_nas_path = QLabel("No HEYEX patients/ folder connected")
        self.lbl_nas_path.setObjectName("MutedLabel")
        self.lbl_nas_path.setWordWrap(True)
        path_row.addWidget(self.lbl_nas_path, stretch=1)

        ro_badge = QLabel("READ-ONLY")
        ro_badge.setObjectName("ReadOnlyBadge")
        ro_badge.setToolTip("OCToPy never writes or locks files inside the HEYEX NAS directory")
        path_row.addWidget(ro_badge)
        layout.addLayout(path_row)

        # Date Window Filter Row (skips older *.pat folders BEFORE touching SMB subdirs!)
        date_row = QHBoxLayout()
        date_row.setSpacing(6)
        date_row.addWidget(QLabel("Period:"))

        self.combo_nas_days = QComboBox()
        self.combo_nas_days.setToolTip(
            "Pre-filter *.pat folders by last modified date for instant loading on large NAS shares"
        )
        presets = [
            ("Last 7 days", 7),
            ("Last 20 days", 20),
            ("Last 30 days", 30),
            ("Last 90 days", 90),
            ("Last 365 days", 365),
            ("Custom days...", -1),
            ("All animals", 0),
        ]
        for label, val in presets:
            self.combo_nas_days.addItem(label, val)

        self.spin_custom_days = QSpinBox()
        self.spin_custom_days.setRange(1, 3650)
        self.spin_custom_days.setSuffix(" d")
        self.spin_custom_days.setValue(max(1, default_days_limit or 30))
        self.spin_custom_days.setFixedWidth(68)
        self.spin_custom_days.setVisible(False)
        self.spin_custom_days.editingFinished.connect(self._on_days_filter_changed)

        # Select initial preset cleanly
        preset_vals = [v for _, v in presets]
        if default_days_limit in preset_vals:
            self.combo_nas_days.setCurrentIndex(preset_vals.index(default_days_limit))
        else:
            self.combo_nas_days.setCurrentIndex(preset_vals.index(-1))
            self.spin_custom_days.setValue(max(1, default_days_limit))
            self.spin_custom_days.setVisible(True)

        self.combo_nas_days.currentIndexChanged.connect(self._on_days_combo_changed)
        date_row.addWidget(self.combo_nas_days, stretch=1)
        date_row.addWidget(self.spin_custom_days)
        layout.addLayout(date_row)

        self.edit_nas_search = QLineEdit()
        self.edit_nas_search.setPlaceholderText("Search animal, ID, date, or *.pat...")
        self.edit_nas_search.setClearButtonEnabled(True)
        layout.addWidget(self.edit_nas_search)

        self.nas_progress = QProgressBar()
        self.nas_progress.setVisible(False)
        self.nas_progress.setFixedHeight(14)
        layout.addWidget(self.nas_progress)

        # Virtualized Patient Table
        self.nas_model = NASPatientTableModel(self)
        self.nas_proxy = QSortFilterProxyModel(self)
        self.nas_proxy.setSourceModel(self.nas_model)
        self.nas_proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.nas_proxy.setFilterRole(Qt.ItemDataRole.UserRole)
        self.nas_proxy.setFilterKeyColumn(0)
        self.edit_nas_search.textChanged.connect(
            lambda txt: self.nas_proxy.setFilterFixedString(_fold_search_text(txt))
        )

        self.tbl_nas_patients = QTableView()
        self.tbl_nas_patients.setModel(self.nas_proxy)
        self.tbl_nas_patients.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_nas_patients.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_nas_patients.setAlternatingRowColors(True)
        self.tbl_nas_patients.verticalHeader().setVisible(False)
        self.tbl_nas_patients.verticalHeader().setDefaultSectionSize(22)
        hdr = self.tbl_nas_patients.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_nas_patients.selectionModel().currentRowChanged.connect(
            self._on_nas_patient_selected
        )
        layout.addWidget(self.tbl_nas_patients, stretch=3)

        # Series List for Selected Animal (Date-first for clean longitudinal browsing)
        lbl_ser = QLabel("Exams (click to open)")
        lbl_ser.setObjectName("MutedLabel")
        layout.addWidget(lbl_ser)

        self.tree_nas_series = QTreeWidget()
        self.tree_nas_series.setHeaderLabels(["Date", "Eye", "Sl", "Status"])
        self.tree_nas_series.setRootIsDecorated(False)
        self.tree_nas_series.setAlternatingRowColors(True)
        shdr = self.tree_nas_series.header()
        shdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        shdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        shdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        shdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree_nas_series.itemClicked.connect(self._on_nas_series_clicked)
        layout.addWidget(self.tree_nas_series, stretch=2)

        return tab

    def _build_e2e_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.btn_open_e2e = QPushButton("Open .e2e...")
        self.btn_open_e2e.setObjectName("PrimaryButton")
        self.btn_open_e2e.clicked.connect(self.prompt_open_e2e)
        btn_row.addWidget(self.btn_open_e2e, stretch=1)

        self.btn_open_e2e_dir = QPushButton("Folder...")
        self.btn_open_e2e_dir.setToolTip("Load all .e2e files from a local or network folder")
        self.btn_open_e2e_dir.clicked.connect(self.prompt_open_e2e_folder)
        btn_row.addWidget(self.btn_open_e2e_dir)
        layout.addLayout(btn_row)

        self.list_e2e = QListWidget()
        self.list_e2e.setAlternatingRowColors(True)
        self.list_e2e.currentRowChanged.connect(self._on_e2e_row_changed)
        layout.addWidget(self.list_e2e, stretch=1)

        return tab

    # ------------------------------------------------------------------
    # Date Filter Helpers & Settings Sync
    # ------------------------------------------------------------------

    def active_days_limit(self) -> int | None:
        """Return positive integer days limit, or None for All animals."""
        data = int(self.combo_nas_days.currentData())
        if data == 0:
            return None
        if data < 0:
            return max(1, self.spin_custom_days.value())
        return data

    def set_thresholds(self, thresholds: QualityThresholds) -> None:
        self._thresholds = thresholds
        # Recompute active animal's longitudinal timeline with updated thresholds
        if self._active_patient_rec is not None and self._active_summaries:
            timeline = build_longitudinal_timeline(
                self._active_summaries, self._active_edb_cache, thresholds=self._thresholds
            )
            self.patient_timeline_ready.emit(self._active_patient_rec.patient, timeline)

    def _on_days_combo_changed(self) -> None:
        is_custom = int(self.combo_nas_days.currentData()) < 0
        self.spin_custom_days.setVisible(is_custom)
        self._on_days_filter_changed()

    def _on_days_filter_changed(self) -> None:
        days = self.active_days_limit()
        self.nas_days_filter_changed.emit(0 if days is None else days)
        if self._nas_root is not None:
            self.refresh_nas(force=False)

    # ------------------------------------------------------------------
    # Theme & Metadata Updates
    # ------------------------------------------------------------------

    def set_dark_mode(self, dark_mode: bool) -> None:
        self._dark_mode = dark_mode
        self.lbl_app_logo.setPixmap(render_octopy_pixmap(38, dark_mode=dark_mode))
        self.lbl_umh_banner.setPixmap(render_umh_nbio_pixmap(width=230, dark_mode=dark_mode))

    @property
    def nas_root(self) -> Path | None:
        return self._nas_root

    def update_metadata_card(self, series: OCTSeriesData | None) -> None:
        if series is None:
            for lbl in (
                self.lbl_meta_name,
                self.lbl_meta_id,
                self.lbl_meta_eye,
                self.lbl_meta_date,
                self.lbl_meta_dims,
                self.lbl_meta_scale,
                self.lbl_meta_seg,
            ):
                lbl.setText("—")
            return
        p = series.patient
        s = series.summary
        self.lbl_meta_name.setText(p.display_name)
        id_parts = [x for x in (p.patient_id, p.pat_folder) if x]
        self.lbl_meta_id.setText(" · ".join(id_parts) or "—")
        eye_txt = {"L": "OS (Left)", "R": "OD (Right)"}.get(s.laterality, s.laterality or "Unknown")
        self.lbl_meta_eye.setText(f"{eye_txt} · {series.num_slices} slice(s)")
        self.lbl_meta_date.setText(s.acquisition_date_str or "—")
        self.lbl_meta_dims.setText(f"{s.width} × {s.height} px")
        self.lbl_meta_scale.setText(f"{series.scaley_um:.3f} µm/px")
        cset = series.contours
        if cset.modified_slices:
            n_mod = len(cset.modified_slices)
            self.lbl_meta_seg.setText(f"Manual corrected ({n_mod} sl)")
        elif cset.has_valid_retinal_bounds():
            self.lbl_meta_seg.setText("HEYEX original")
        else:
            self.lbl_meta_seg.setText("Unsegmented")

    # ------------------------------------------------------------------
    # NAS Connection & Fast Date-Filtered Background Indexing
    # ------------------------------------------------------------------

    def prompt_connect_nas(self) -> None:
        start_dir = str(self._nas_root) if self._nas_root else str(Path.home())
        folder = QFileDialog.getExistingDirectory(
            self, "Select HEYEX patients/ Directory (Read-Only)", start_dir
        )
        if folder:
            self.connect_nas_folder(Path(folder))

    def connect_nas_folder(self, folder: Path, force_refresh: bool = False) -> None:
        if not folder.is_dir():
            self.status_message.emit(f"Directory not found: {folder}")
            return
        self._nas_root = folder
        self.source_tabs.setCurrentIndex(0)
        self.lbl_nas_path.setText(str(folder))
        self.btn_refresh_nas.setEnabled(True)
        self.nas_folder_connected.emit(str(folder))
        self.refresh_nas(force=force_refresh)

    def refresh_nas(self, force: bool = False) -> None:
        if self._nas_root is None:
            return
        self._stop_scan_worker()
        self.nas_model.clear()
        self.tree_nas_series.clear()
        self.nas_progress.setValue(0)
        self.nas_progress.setVisible(True)
        days = self.active_days_limit()
        scope_txt = f"last {days} days" if days else "all animals"
        self.status_message.emit(f"Scanning HEYEX folder ({scope_txt}, read-only)...")

        self._scan_worker = NASScanWorker(
            self._nas_root,
            self._cache,
            days_limit=days,
            force_refresh=force,
            parent=self,
        )
        self._scan_worker.batch_ready.connect(self.nas_model.append_batch)
        self._scan_worker.progress_changed.connect(self._on_scan_progress)
        self._scan_worker.totals_discovered.connect(self._on_totals_discovered)
        self._scan_worker.finished_scan.connect(self._on_scan_finished)
        self._scan_worker.start()

    def _on_totals_discovered(self, matched: int, total_all: int) -> None:
        if matched > 0:
            self.nas_progress.setMaximum(matched)

    def _on_scan_progress(self, cur: int, tot: int) -> None:
        if tot > 0:
            self.nas_progress.setMaximum(tot)
            self.nas_progress.setValue(cur)

    def _on_scan_finished(self, matched: int, total_all: int, err: str) -> None:
        self.nas_progress.setVisible(False)
        if err:
            self.status_message.emit(f"NAS indexing error: {err}")
            return
        days = self.active_days_limit()
        if days:
            if matched == 0 and total_all > 0:
                self.status_message.emit(
                    f"0 folders modified in last {days} days (of {total_all:,} total) — "
                    "widen the Period filter or select 'All animals'."
                )
            else:
                self.status_message.emit(
                    f"Showing {matched:,} animal(s) modified in last {days} days (of {total_all:,} total)."
                )
        else:
            self.status_message.emit(f"Indexed {matched:,} HEYEX animal folder(s) (read-only cache updated).")

    def _on_nas_patient_selected(self, current: QModelIndex, _previous: QModelIndex) -> None:
        if not current.isValid():
            return
        src_idx = self.nas_proxy.mapToSource(current)
        rec = self.nas_model.record_at(src_idx.row())
        if rec is None:
            return
        self._active_patient_rec = rec
        self.tree_nas_series.clear()
        self.status_message.emit(f"Inspecting exams for {rec.patient.display_name} ({rec.pat_folder})...")

        if self._series_list_worker is not None and self._series_list_worker.isRunning():
            self._series_list_worker.wait(500)
        self._series_list_worker = PatientSeriesListWorker(rec, self._thresholds, parent=self)
        self._series_list_worker.series_ready.connect(self._on_patient_series_ready)
        self._series_list_worker.start()

    def _on_patient_series_ready(
        self,
        rec: NASPatientRecord,
        summaries: list[SeriesSummary],
        edb_cache: dict,
        timeline: list,
        err: str,
    ) -> None:
        if rec != self._active_patient_rec:
            return
        if err:
            self.status_message.emit(f"Error reading exams: {err}")
            return

        self._active_summaries = summaries
        self._active_edb_cache = edb_cache
        self.tree_nas_series.clear()

        for idx, sm in enumerate(summaries):
            date_label = (
                sm.acquisition_date.strftime("%Y-%m-%d")
                if sm.acquisition_date
                else sm.source_label
            )
            item = QTreeWidgetItem(
                [
                    date_label,
                    sm.laterality or "—",
                    str(sm.num_slices),
                    sm.status_badge,
                ]
            )
            item.setData(0, Qt.ItemDataRole.UserRole, idx)
            tooltip = f"{sm.source_label} · {sm.width}×{sm.height} px · {sm.acquisition_date_str or 'No date'}"
            for c in range(4):
                item.setToolTip(c, tooltip)
            if sm.has_contours:
                item.setForeground(3, QColor("#10B981" if not self._dark_mode else "#34D399"))
            elif not sm.has_oct:
                item.setForeground(3, QColor("#94A3B8"))
            else:
                item.setForeground(3, QColor("#D97706" if not self._dark_mode else "#FBBF24"))
            self.tree_nas_series.addTopLevelItem(item)

        self.patient_timeline_ready.emit(rec.patient, timeline)

        n_days = len({pt.exam_date.date() for pt in timeline}) if timeline else 0
        day_note = f" across {n_days} days" if n_days >= 2 else ""
        self.status_message.emit(
            f"{rec.patient.display_name}: {len(summaries)} series{day_note} "
            f"({sum(1 for s in summaries if s.has_contours)} segmented)."
        )

    def _on_nas_series_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        idx = item.data(0, Qt.ItemDataRole.UserRole)
        if idx is None or not (0 <= idx < len(self._active_summaries)):
            return
        sm = self._active_summaries[idx]
        if not sm.has_oct:
            self.status_message.emit(f"{sm.source_label} is Fundus-only (no OCT B-scans).")
            return
        if self._active_patient_rec is None:
            return
        self.load_nas_series(sm, self._active_patient_rec.patient)

    def open_series_by_volume_key(self, volume_key: str) -> None:
        """Open a series directly by volume_key (triggered when clicking a longitudinal chart point)."""
        # First check active NAS patient's series
        if self._active_patient_rec is not None:
            for idx, sm in enumerate(self._active_summaries):
                if sm.volume_key == volume_key and sm.has_oct:
                    item = self.tree_nas_series.topLevelItem(idx)
                    if item is not None:
                        self.tree_nas_series.setCurrentItem(item)
                    self.load_nas_series(sm, self._active_patient_rec.patient)
                    return

        # Fallback: check loaded standalone .e2e list
        for row, sd in enumerate(self._e2e_series):
            if sd.summary.volume_key == volume_key:
                self.list_e2e.setCurrentRow(row)
                return

    def load_nas_series(self, summary: SeriesSummary, patient: PatientMetadata) -> None:
        self.status_message.emit(f"Loading {summary.source_label} (read-only)...")
        if self._series_load_worker is not None and self._series_load_worker.isRunning():
            self._series_load_worker.wait(1000)
        self._series_load_worker = SeriesLoadWorker(
            summary, patient, edb_cache=self._active_edb_cache, parent=self
        )
        self._series_load_worker.loaded.connect(self._on_series_loaded)
        self._series_load_worker.start()

    def _on_series_loaded(self, data: OCTSeriesData | None, err: str) -> None:
        if err or data is None:
            self.status_message.emit(f"Could not load series: {err}")
            return
        self.update_metadata_card(data)
        self.series_selected.emit(data)

    # ------------------------------------------------------------------
    # Standalone .e2e File Loading
    # ------------------------------------------------------------------

    def prompt_open_e2e(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Open Heidelberg E2E File(s)",
            str(Path.home()),
            "Heidelberg E2E Files (*.e2e *.E2E);;All Files (*)",
        )
        if files:
            self.load_e2e_paths([Path(f) for f in files])

    def prompt_open_e2e_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Select Folder Containing .e2e Files", str(Path.home())
        )
        if not folder:
            return
        paths = sorted(
            [
                Path(e.path)
                for e in os.scandir(folder)
                if e.is_file() and e.name.lower().endswith(".e2e")
            ],
            key=lambda p: p.name.lower(),
        )
        if not paths:
            self.status_message.emit("No .e2e files found in selected folder.")
            return
        self.load_e2e_paths(paths)

    def load_e2e_paths(self, paths: list[Path]) -> None:
        self.source_tabs.setCurrentIndex(1)
        self.status_message.emit(f"Loading {len(paths)} .e2e file(s)...")
        if self._e2e_load_worker is not None and self._e2e_load_worker.isRunning():
            self._e2e_load_worker.wait(1000)
        self._e2e_load_worker = E2ELoadWorker(paths, parent=self)
        self._e2e_load_worker.loaded.connect(self._on_e2e_loaded)
        self._e2e_load_worker.start()

    def _on_e2e_loaded(self, series_list: list[OCTSeriesData], err: str) -> None:
        if err:
            self.status_message.emit(f"Warning loading .e2e: {err}")
        if not series_list:
            if not err:
                self.status_message.emit("No OCT volumes found in selected .e2e file(s).")
            return

        first_new_row = len(self._e2e_series)
        for sd in series_list:
            self._e2e_series.append(sd)
            sm = sd.summary
            eye = sm.laterality or "-"
            badge = "✓" if sm.has_contours else "○"
            label = (
                f"{badge} {sm.source_label} · {eye} · "
                f"{sd.num_slices}sl ({sm.width}×{sm.height})"
            )
            item = QListWidgetItem(label)
            item.setToolTip(f"{sd.patient.display_name} — {sm.status_badge}")
            self.list_e2e.addItem(item)

        self.list_e2e.setCurrentRow(first_new_row)
        self.status_message.emit(f"Loaded {len(series_list)} OCT volume(s).")

    def _on_e2e_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._e2e_series):
            sd = self._e2e_series[row]
            self.update_metadata_card(sd)
            # Check whether multiple loaded .e2e volumes belong to this same animal across days
            same_animal = [
                other
                for other in self._e2e_series
                if other.patient.display_name.lower() == sd.patient.display_name.lower()
            ]
            timeline = build_longitudinal_timeline_from_series(same_animal, self._thresholds)
            self.patient_timeline_ready.emit(sd.patient, timeline)
            self.series_selected.emit(sd)

    # ------------------------------------------------------------------
    # Clean Thread Teardown
    # ------------------------------------------------------------------

    def _stop_scan_worker(self) -> None:
        if self._scan_worker is not None and self._scan_worker.isRunning():
            self._scan_worker.cancel()
            self._scan_worker.wait(2000)

    def shutdown_workers(self) -> None:
        self._stop_scan_worker()
        for worker in (self._series_list_worker, self._series_load_worker, self._e2e_load_worker):
            if worker is not None and worker.isRunning():
                worker.wait(2000)
