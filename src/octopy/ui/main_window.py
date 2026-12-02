"""Main application window coordinating Sidebar, Interactive Viewer, Metrics Panel, Batch Tab, FAIR projects & Themes."""

from __future__ import annotations

import uuid
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from octopy import APP_NAME, __version__
from octopy.core.analysis import analyze_volume
from octopy.core.e2e_reader import load_e2e_file
from octopy.core.exporters import (
    ReadOnlySafetyError,
    export_longitudinal_csv,
    export_measurements_csv,
    export_measurements_xlsx,
    export_volume_images,
    sanitize_filename,
    validate_output_path_outside_sources,
)
from octopy.core.heyex_binary import list_canonical_files, load_sdb_series, parse_edb, parse_pdb
from octopy.core.models import (
    CustomROI,
    LongitudinalPoint,
    OCTSeriesData,
    PatientMetadata,
    QualityThresholds,
    VolumeAnalysis,
)
from octopy.core.nas_index import NASIndexCache
from octopy.core.project_io import (
    PROJECT_FILE_SUFFIX,
    apply_project_to_series,
    export_readonly_e2e_copy,
    load_project_json,
    resolve_series_source_file,
    save_project_json,
)
from octopy.ui.batch_tab import BatchTabWidget
from octopy.ui.branding import create_octopy_icon
from octopy.ui.dialogs import AboutDialog, SettingsDialog
from octopy.ui.longitudinal_widget import LongitudinalTimelineWidget
from octopy.ui.metrics_panel import MetricsPanelWidget
from octopy.ui.sidebar import SidebarWidget
from octopy.ui.themes import SUPPORTED_THEMES, get_stylesheet
from octopy.ui.viewer import OCTViewerWidget


class MainWindow(QMainWindow):
    """Unified OCToPy v3 desktop main window."""

    def __init__(
        self,
        cache: NASIndexCache | None = None,
        settings: QSettings | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings or QSettings("nBio-UMH", "OCToPy")
        self._cache = cache or NASIndexCache()

        # Persisted preferences
        saved_theme = str(self._settings.value("ui/theme", "light"))
        self._theme = saved_theme if saved_theme in SUPPORTED_THEMES else "light"
        self._thresholds = QualityThresholds(
            min_valid_pct=float(self._settings.value("quality/min_valid_pct", 50.0)),
            min_median_um=float(self._settings.value("quality/min_median_um", 30.0)),
            max_median_um=float(self._settings.value("quality/max_median_um", 400.0)),
            exclude_flagged_from_summary=str(
                self._settings.value("quality/exclude_flagged", "true")
            ).lower()
            == "true",
        )
        default_sectors = int(self._settings.value("measure/sectors", 5))
        default_window_pct = int(self._settings.value("measure/window_pct", 15))
        default_days_limit = int(self._settings.value("nas/days_limit", 30))
        self._operator_id = str(self._settings.value("provenance/operator_id", "") or "").strip()

        # Active state
        self._series: OCTSeriesData | None = None
        self._analysis: VolumeAnalysis | None = None
        self._custom_rois: list[CustomROI] = []
        self._roi_counter: int = 0
        self._has_unsaved_edits: bool = False
        self._last_project_path: Path | None = None

        self.setWindowTitle(f"{APP_NAME} v{__version__} — OCT & HEYEX Retinal Thickness Analyzer")
        self.resize(1400, 890)
        self.setMinimumSize(1024, 680)

        self._build_ui(default_sectors, default_window_pct, default_days_limit)
        self._build_menus_and_toolbar()
        self._bind_shortcuts()
        self.apply_theme(self._theme)

        # Remember last connected NAS path visually (without auto-connecting until user clicks)
        last_nas = str(self._settings.value("paths/last_nas", "") or "")
        if last_nas:
            self.sidebar.lbl_nas_path.setText(f"Last NAS: {last_nas} (click Connect NAS to load)")

    def _build_ui(
        self,
        default_sectors: int,
        default_window_pct: int,
        default_days_limit: int = 30,
    ) -> None:
        self.main_tabs = QTabWidget()
        self.setCentralWidget(self.main_tabs)

        # --- Tab 1: Interactive Analysis Workspace ---
        workspace = QWidget()
        ws_layout = QVBoxLayout(workspace)
        ws_layout.setContentsMargins(6, 6, 6, 6)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)

        self.sidebar = SidebarWidget(
            cache=self._cache,
            dark_mode=(self._theme == "dark"),
            default_days_limit=default_days_limit,
            parent=self,
        )
        self.sidebar.set_thresholds(self._thresholds)
        self.sidebar.spin_sectors.setValue(default_sectors)
        self.sidebar.spin_window_pct.setValue(default_window_pct)
        self.sidebar.chk_exclude_flagged.setChecked(self._thresholds.exclude_flagged_from_summary)
        self.sidebar.series_selected.connect(self.load_series)
        self.sidebar.patient_timeline_ready.connect(self._on_patient_timeline_ready)
        self.sidebar.controls_changed.connect(self._on_controls_changed)
        self.sidebar.status_message.connect(self.show_status)
        self.sidebar.nas_folder_connected.connect(self._on_nas_connected)
        self.sidebar.nas_days_filter_changed.connect(self._on_nas_days_filter_changed)

        # Right side: Longitudinal strip + Viewer + Metrics
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(4)

        self.longitudinal_widget = LongitudinalTimelineWidget(theme=self._theme, parent=self)
        self.longitudinal_widget.timepoint_selected.connect(
            self.sidebar.open_series_by_volume_key
        )
        self.longitudinal_widget.export_timeline_requested.connect(
            self.export_timeline_csv_dialog
        )
        right_layout.addWidget(self.longitudinal_widget, stretch=0)

        self.viewer = OCTViewerWidget(theme=self._theme, parent=self)
        self.viewer.set_operator_id(self._operator_id)
        self.viewer.slice_changed.connect(self._on_slice_changed)
        self.viewer.window_changed.connect(self._on_window_changed)
        self.viewer.pin_roi_requested.connect(self._on_pin_roi)
        self.viewer.contours_edited.connect(self._on_contours_edited)

        self.metrics_panel = MetricsPanelWidget(parent=self)
        self.metrics_panel.roi_renamed.connect(self._on_roi_renamed)
        self.metrics_panel.roi_deleted.connect(self._on_roi_deleted)
        self.metrics_panel.roi_clicked.connect(self.viewer.jump_to_roi)
        self.metrics_panel.export_csv_requested.connect(self.export_csv_dialog)
        self.metrics_panel.export_xlsx_requested.connect(self.export_xlsx_dialog)
        self.metrics_panel.export_annotated_png_requested.connect(self.export_annotated_png_dialog)
        self.metrics_panel.export_volume_images_requested.connect(self.export_volume_images_dialog)

        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.addWidget(self.viewer)
        self.right_splitter.addWidget(self.metrics_panel)
        self.right_splitter.setStretchFactor(0, 3)
        self.right_splitter.setStretchFactor(1, 1)
        right_layout.addWidget(self.right_splitter, stretch=1)

        self.main_splitter.addWidget(self.sidebar)
        self.main_splitter.addWidget(right_panel)
        self.main_splitter.setStretchFactor(0, 0)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([335, 1040])
        ws_layout.addWidget(self.main_splitter)

        self.main_tabs.addTab(workspace, "Interactive Analysis")

        # --- Tab 2: Batch Processing ---
        self.batch_tab = BatchTabWidget(parent=self)
        self.batch_tab.set_thresholds(self._thresholds, default_sectors)
        self.main_tabs.addTab(self.batch_tab, "Batch Processing")

        # Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.show_status("Ready — open an .e2e file, a .octopy.json project, or connect a read-only HEYEX patients/ folder.")

    def _build_menus_and_toolbar(self) -> None:
        menubar = self.menuBar()

        # File Menu
        file_menu = menubar.addMenu("&File")
        self.act_open_e2e = QAction("Open .e2e File(s)...", self)
        self.act_open_e2e.setIconText("Open .e2e")
        self.act_open_e2e.setToolTip("Open standalone Heidelberg .e2e file(s) (Ctrl+O)")
        self.act_open_e2e.setShortcut(QKeySequence("Ctrl+O"))
        self.act_open_e2e.triggered.connect(self.sidebar.prompt_open_e2e)
        file_menu.addAction(self.act_open_e2e)

        self.act_connect_nas = QAction("Connect HEYEX NAS Folder (Read-Only)...", self)
        self.act_connect_nas.setIconText("Connect NAS")
        self.act_connect_nas.setToolTip("Connect read-only HEYEX patients/ directory (Ctrl+Shift+O)")
        self.act_connect_nas.setShortcut(QKeySequence("Ctrl+Shift+O"))
        self.act_connect_nas.triggered.connect(self.sidebar.prompt_connect_nas)
        file_menu.addAction(self.act_connect_nas)

        file_menu.addSeparator()
        self.act_save_project = QAction("Save Project / Annotations (.octopy.json)...", self)
        self.act_save_project.setIconText("Save Project")
        self.act_save_project.setToolTip("Save external FAIR .octopy.json project & edits outside NAS (Ctrl+S)")
        self.act_save_project.setShortcut(QKeySequence("Ctrl+S"))
        self.act_save_project.triggered.connect(self.save_project_dialog)
        file_menu.addAction(self.act_save_project)

        self.act_open_project = QAction("Open Project / Annotations (.octopy.json)...", self)
        self.act_open_project.setIconText("Open Project")
        self.act_open_project.setToolTip("Open an external .octopy.json project and auto-relink read-only source (Ctrl+P)")
        self.act_open_project.setShortcut(QKeySequence("Ctrl+P"))
        self.act_open_project.triggered.connect(self.open_project_dialog)
        file_menu.addAction(self.act_open_project)

        self.act_apply_project = QAction("Apply Annotations to Active Series...", self)
        self.act_apply_project.triggered.connect(self.apply_project_dialog)
        file_menu.addAction(self.act_apply_project)

        self.act_export_e2e_copy = QAction("Export Unmodified .e2e Copy (Outside NAS)...", self)
        self.act_export_e2e_copy.triggered.connect(self.export_e2e_copy_dialog)
        file_menu.addAction(self.act_export_e2e_copy)

        file_menu.addSeparator()
        self.act_export_csv = QAction("Export Measurements (CSV)...", self)
        self.act_export_csv.setIconText("Export CSV")
        self.act_export_csv.setToolTip("Export summary, slices/sectors, and volumetric ROIs to CSV (Ctrl+E)")
        self.act_export_csv.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export_csv.triggered.connect(self.export_csv_dialog)
        file_menu.addAction(self.act_export_csv)

        self.act_export_xlsx = QAction("Export Measurements (Excel .xlsx)...", self)
        self.act_export_xlsx.setIconText("Export Excel")
        self.act_export_xlsx.setToolTip("Export formatted multi-sheet Excel workbook (Ctrl+Shift+E)")
        self.act_export_xlsx.setShortcut(QKeySequence("Ctrl+Shift+E"))
        self.act_export_xlsx.triggered.connect(self.export_xlsx_dialog)
        file_menu.addAction(self.act_export_xlsx)

        file_menu.addSeparator()
        act_settings = QAction("Settings...", self)
        act_settings.setIconText("Settings")
        act_settings.triggered.connect(self.open_settings_dialog)
        file_menu.addAction(act_settings)

        act_exit = QAction("Exit", self)
        act_exit.setShortcut(QKeySequence("Ctrl+Q"))
        act_exit.triggered.connect(self.close)
        file_menu.addAction(act_exit)

        # Edit Menu (contour editing actions)
        edit_menu = menubar.addMenu("&Edit")
        self.act_undo = QAction("Undo Contour Edit", self)
        self.act_undo.setShortcut(QKeySequence("Ctrl+Z"))
        self.act_undo.triggered.connect(self._on_undo_shortcut)
        edit_menu.addAction(self.act_undo)

        self.act_redo = QAction("Redo Contour Edit", self)
        self.act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        self.act_redo.triggered.connect(self._on_redo_shortcut)
        edit_menu.addAction(self.act_redo)

        edit_menu.addSeparator()
        self.act_restore_heyex = QAction("Restore HEYEX Segmentation (Active Slice)", self)
        self.act_restore_heyex.triggered.connect(self.viewer.restore_current_slice_heyex)
        edit_menu.addAction(self.act_restore_heyex)

        # View Menu
        view_menu = menubar.addMenu("&View")
        self.act_toggle_theme = QAction("Switch to Dark Mode", self)
        self.act_toggle_theme.setIconText("Dark Mode")
        self.act_toggle_theme.setShortcut(QKeySequence("T"))
        self.act_toggle_theme.triggered.connect(self.toggle_theme)
        view_menu.addAction(self.act_toggle_theme)

        act_reset_view = QAction("Reset B-Scan View", self)
        act_reset_view.setShortcut(QKeySequence("0"))
        act_reset_view.triggered.connect(self.viewer.reset_view)
        view_menu.addAction(act_reset_view)

        # Help Menu
        help_menu = menubar.addMenu("&Help")
        act_about = QAction(f"About {APP_NAME}...", self)
        act_about.setIconText("About")
        act_about.triggered.connect(self.open_about_dialog)
        help_menu.addAction(act_about)

        # Compact Top Toolbar
        toolbar = QToolBar("Main Toolbar")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        toolbar.addAction(self.act_open_e2e)
        toolbar.addAction(self.act_connect_nas)
        toolbar.addSeparator()
        toolbar.addAction(self.act_save_project)
        toolbar.addAction(self.act_open_project)
        toolbar.addSeparator()
        toolbar.addAction(self.act_export_csv)
        toolbar.addAction(self.act_export_xlsx)
        toolbar.addSeparator()
        toolbar.addAction(self.act_toggle_theme)
        toolbar.addAction(act_settings)
        toolbar.addAction(act_about)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, activated=lambda: self.viewer.step_slice(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, activated=lambda: self.viewer.step_slice(1))
        QShortcut(QKeySequence("R"), self, activated=self.viewer.pin_current_window_as_roi)
        QShortcut(QKeySequence("L"), self, activated=self.sidebar.chk_contours.toggle)
        QShortcut(QKeySequence("S"), self, activated=self.sidebar.chk_sectors.toggle)
        QShortcut(QKeySequence("W"), self, activated=self.sidebar.chk_window.toggle)
        QShortcut(QKeySequence("I"), self, activated=self._select_ilm_if_editing)
        QShortcut(QKeySequence("B"), self, activated=self._select_bm_if_editing)

    def _select_ilm_if_editing(self) -> None:
        if self.viewer.is_edit_mode:
            self.viewer.set_edit_layer("ilm")

    def _select_bm_if_editing(self) -> None:
        if self.viewer.is_edit_mode:
            self.viewer.set_edit_layer("bm")

    def _on_undo_shortcut(self) -> None:
        if self.viewer.undo_contour_edit():
            self.show_status("Undid contour edit.")

    def _on_redo_shortcut(self) -> None:
        if self.viewer.redo_contour_edit():
            self.show_status("Redid contour edit.")

    # ------------------------------------------------------------------
    # Centralized Read-Only Safety Guard Helpers
    # ------------------------------------------------------------------

    def _forbidden_output_roots(self) -> list[Path]:
        """Collect all protected read-only source directories (NAS root, active patient, .e2e dir)."""
        roots: list[Path] = []
        if self.sidebar.nas_root is not None:
            roots.append(self.sidebar.nas_root)
        last_nas = str(self._settings.value("paths/last_nas", "") or "").strip()
        if last_nas:
            p_last = Path(last_nas)
            if p_last.exists():
                roots.append(p_last)
        if self._series is not None:
            src_f = resolve_series_source_file(self._series)
            if src_f is not None:
                roots.append(src_f)
            if self._series.summary.sdb_path is not None:
                roots.append(self._series.summary.sdb_path)
            if self._series.summary.edb_path is not None:
                roots.append(self._series.summary.edb_path)
            if self._series.patient.source_path:
                roots.append(Path(self._series.patient.source_path))
        return roots

    def _show_safety_blocked(self, err: ReadOnlySafetyError) -> None:
        QMessageBox.critical(self, "Read-Only Safety Guard", str(err))
        self.show_status("Blocked write inside protected HEYEX NAS / source folder.")

    # ------------------------------------------------------------------
    # Theme Management
    # ------------------------------------------------------------------

    @property
    def current_theme(self) -> str:
        return self._theme

    def apply_theme(self, theme: str) -> None:
        self._theme = "dark" if theme == "dark" else "light"
        self._settings.setValue("ui/theme", self._theme)
        is_dark = self._theme == "dark"

        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(get_stylesheet(self._theme))
            icon = create_octopy_icon(dark_mode=is_dark)
            app.setWindowIcon(icon)
            self.setWindowIcon(icon)

        self.sidebar.set_dark_mode(is_dark)
        self.viewer.apply_theme(self._theme)
        self.longitudinal_widget.apply_theme(self._theme)
        self.act_toggle_theme.setText("Switch to Light Mode" if is_dark else "Switch to Dark Mode")
        self.act_toggle_theme.setIconText("Light Mode" if is_dark else "Dark Mode")

    def toggle_theme(self) -> None:
        self.apply_theme("light" if self._theme == "dark" else "dark")

    # ------------------------------------------------------------------
    # Data Loading & Reactive Re-Analysis
    # ------------------------------------------------------------------

    @staticmethod
    def _same_patient(a: PatientMetadata | None, b: PatientMetadata | None) -> bool:
        if a is None or b is None:
            return False
        if a.pat_folder and b.pat_folder:
            return a.pat_folder == b.pat_folder
        return a.display_name.lower() == b.display_name.lower()

    def show_status(self, message: str) -> None:
        self.status_bar.showMessage(message)

    def _on_nas_connected(self, path_str: str) -> None:
        self._settings.setValue("paths/last_nas", path_str)

    def _on_nas_days_filter_changed(self, days: int) -> None:
        self._settings.setValue("nas/days_limit", int(days))

    def _on_patient_timeline_ready(
        self,
        patient: PatientMetadata | None,
        points: list[LongitudinalPoint],
    ) -> None:
        active_vkey = ""
        if self._series is not None and self._same_patient(self._series.patient, patient):
            active_vkey = self._series.summary.volume_key
        self.longitudinal_widget.set_timeline(patient, points, active_volume_key=active_vkey)

    def _confirm_discard_unsaved_edits(self) -> bool:
        if not self._has_unsaved_edits:
            return True
        reply = QMessageBox.question(
            self,
            "Unsaved Manual Edits",
            "The current series has unsaved manual ILM/BM edits or ROIs.\n"
            "Do you want to save a .octopy.json project before continuing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Cancel:
            return False
        if reply == QMessageBox.StandardButton.Save:
            return self.save_project_dialog()
        return True

    def load_series(self, series: OCTSeriesData, *, check_unsaved: bool = False) -> None:
        """Set active OCT series, reset custom ROIs, run analysis, and refresh viewer & metrics."""
        if check_unsaved and not self._confirm_discard_unsaved_edits():
            return
        self._series = series
        self._custom_rois = []
        self._roi_counter = 0
        self._has_unsaved_edits = False
        self._last_project_path = None
        if self._operator_id and not series.contours.operator_id:
            series.contours.operator_id = self._operator_id
        self.sidebar.update_metadata_card(series)
        if self._same_patient(self.longitudinal_widget.patient, series.patient):
            self.longitudinal_widget.set_active_volume(series.summary.volume_key)
        self._recompute_analysis(reset_slice=True)
        self.show_status(
            f"Loaded {series.patient.display_name} · {series.summary.source_label} "
            f"({series.num_slices} slices, {series.summary.status_badge})"
        )

    def _recompute_analysis(self, reset_slice: bool = False) -> None:
        if self._series is None:
            self._analysis = None
            self.viewer.set_data(None, None)
            self.metrics_panel.update_analysis(None, 0)
            return

        self._thresholds.exclude_flagged_from_summary = self.sidebar.chk_exclude_flagged.isChecked()
        num_sectors = self.sidebar.spin_sectors.value()
        self._analysis = analyze_volume(
            self._series,
            num_sectors=num_sectors,
            thresholds=self._thresholds,
            custom_rois=self._custom_rois,
        )
        self._custom_rois = list(self._analysis.custom_rois)

        target_slice = None if reset_slice else self.viewer.current_slice_index
        self.viewer.set_display_options(
            show_contours=self.sidebar.chk_contours.isChecked(),
            show_sectors=self.sidebar.chk_sectors.isChecked(),
            show_window=self.sidebar.chk_window.isChecked(),
            show_fundus=self.sidebar.chk_fundus.isChecked(),
            anatomical_scale=self.sidebar.chk_scale.isChecked(),
            window_width_pct=self.sidebar.spin_window_pct.value(),
            show_scan_lines=self.sidebar.chk_scan_lines.isChecked(),
        )
        self.viewer.set_data(self._series, self._analysis, slice_idx=target_slice)
        self.metrics_panel.update_analysis(self._analysis, self.viewer.current_slice_index)
        self.sidebar.update_metadata_card(self._series)

    def _on_controls_changed(self) -> None:
        prev_exclude = self._thresholds.exclude_flagged_from_summary
        new_exclude = self.sidebar.chk_exclude_flagged.isChecked()
        self._thresholds.exclude_flagged_from_summary = new_exclude
        self._settings.setValue("measure/sectors", self.sidebar.spin_sectors.value())
        self._settings.setValue("measure/window_pct", self.sidebar.spin_window_pct.value())
        self._settings.setValue(
            "quality/exclude_flagged",
            "true" if new_exclude else "false",
        )
        if prev_exclude != new_exclude:
            self.sidebar.set_thresholds(self._thresholds)
        self._recompute_analysis(reset_slice=False)

    def _on_slice_changed(self, slice_idx: int) -> None:
        if self._analysis is not None:
            self.metrics_panel.update_analysis(self._analysis, slice_idx)

    def _on_window_changed(self, stats) -> None:
        self.metrics_panel.update_window_stats(stats)

    def _on_contours_edited(self, slice_idx: int) -> None:
        if self._series is None:
            return
        self._has_unsaved_edits = bool(self._series.contours.modified_slices)
        self._recompute_analysis(reset_slice=False)
        n_mod = len(self._series.contours.modified_slices)
        if n_mod > 0:
            self.show_status(
                f"Updated ILM/BM on slice #{slice_idx + 1} ({n_mod} modified slice(s)) — "
                "save as .octopy.json outside the NAS to keep edits."
            )
        else:
            self.show_status(f"Restored slice #{slice_idx + 1} to original HEYEX segmentation.")

    # ------------------------------------------------------------------
    # Custom ROIs (single-slice, slice-range, or full-volume)
    # ------------------------------------------------------------------

    def _on_pin_roi(
        self, scope: str, slice_start: int, slice_end: int, x_start: int, x_end: int
    ) -> None:
        if self._series is None:
            return
        self._roi_counter += 1
        roi = CustomROI(
            roi_id=str(uuid.uuid4())[:8],
            slice_idx=slice_start,
            name=f"ROI {self._roi_counter}",
            x_start_px=x_start,
            x_end_px=x_end,
            scope=scope,
            slice_start=slice_start,
            slice_end=slice_end,
        )
        self._custom_rois.append(roi)
        self._recompute_analysis(reset_slice=False)
        self.metrics_panel.tables_tabs.setCurrentIndex(1)
        scope_txt = roi.slice_range_label(self._series.num_slices)
        self.show_status(f"Pinned {roi.name} ({scope_txt}, X: {x_start}–{x_end} px).")

    def _on_roi_renamed(self, roi_id: str, new_name: str) -> None:
        for roi in self._custom_rois:
            if roi.roi_id == roi_id:
                roi.name = new_name
                break
        self._recompute_analysis(reset_slice=False)

    def _on_roi_deleted(self, roi_id: str) -> None:
        self._custom_rois = [r for r in self._custom_rois if r.roi_id != roi_id]
        self._recompute_analysis(reset_slice=False)

    # ------------------------------------------------------------------
    # External Open FAIR Project (.octopy.json) & Read-Only .e2e Copy
    # ------------------------------------------------------------------

    def save_project_dialog(self) -> bool:
        """Save manual contour edits, ROIs, thresholds & provenance to .octopy.json outside the NAS."""
        if self._series is None:
            QMessageBox.information(
                self, "No Series Loaded", "Load an OCT series before saving a project."
            )
            return False

        default_dir = (
            str(self._last_project_path.parent)
            if self._last_project_path is not None
            else str(Path.home())
        )
        default_file = str(Path(default_dir) / f"{self._default_export_prefix()}{PROJECT_FILE_SUFFIX}")
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Save OCToPy Project / Annotations (Always Outside NAS)",
            default_file,
            f"OCToPy Project (*{PROJECT_FILE_SUFFIX});;JSON Files (*.json)",
        )
        if not target:
            return False

        try:
            saved = save_project_json(
                target,
                self._series,
                self._analysis,
                custom_rois=self._custom_rois,
                thresholds=self._thresholds,
                num_sectors=self.sidebar.spin_sectors.value(),
                window_width_pct=self.sidebar.spin_window_pct.value(),
                operator_id=self._operator_id,
                forbidden_roots=self._forbidden_output_roots(),
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return False
        except Exception as exc:
            QMessageBox.critical(self, "Save Project Error", f"Failed to save project:\n{exc}")
            return False

        self._has_unsaved_edits = False
        self._last_project_path = saved
        QMessageBox.information(
            self,
            "Project Saved",
            f"Saved open FAIR annotation project (original files untouched):\n{saved}",
        )
        self.show_status(f"Saved project: {saved.name}")
        return True

    def _load_source_series_for_project(self, source_path: Path, expected_vkey: str) -> OCTSeriesData | None:
        """Load a read-only .e2e or HEYEX .sdb file to re-link a saved .octopy.json project."""
        suffix = source_path.suffix.lower()
        if suffix == ".e2e":
            vols = load_e2e_file(source_path)
            if not vols:
                return None
            if expected_vkey:
                for v in vols:
                    if v.summary.volume_key == expected_vkey:
                        return v
            return vols[0]

        if suffix == ".sdb":
            pat_dir = source_path.parent
            pdbs, edbs, _sdbs = list_canonical_files(pat_dir)
            patient = (
                parse_pdb(pdbs[0], pat_folder=pat_dir.name)
                if pdbs
                else PatientMetadata(
                    pat_folder=pat_dir.name,
                    source_type="heyex_nas",
                    source_path=str(pat_dir),
                )
            )
            matched_edb = None
            for edb_p in edbs:
                ed = parse_edb(edb_p)
                if expected_vkey and (
                    expected_vkey in ed.bscan_meta
                    or expected_vkey in ed.contours
                    or expected_vkey in ed.laterality
                ):
                    matched_edb = ed
                    break
            return load_sdb_series(source_path, matched_edb, patient)

        return None

    def open_project_dialog(self) -> None:
        """Open a .octopy.json project, auto-relinking its read-only source (.e2e or .sdb)."""
        if not self._confirm_discard_unsaved_edits():
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Open OCToPy Project / Annotations",
            str(Path.home()),
            f"OCToPy Project (*{PROJECT_FILE_SUFFIX} *.json)",
        )
        if not path_str:
            return
        self.open_project_file(Path(path_str))

    def open_project_file(self, project_path: Path) -> bool:
        """Programmatic/UI loader for .octopy.json with read-only auto-relinking & relocation fallback."""
        try:
            proj = load_project_json(project_path)
        except Exception as exc:
            QMessageBox.critical(self, "Invalid Project File", f"Could not read project:\n{exc}")
            return False

        fp = proj.source_fingerprint
        hint_str = str(fp.get("source_path_hint", "") or "")
        expected_vkey = str(fp.get("volume_key", "") or "")
        src_path = Path(hint_str) if hint_str else None

        if src_path is None or not src_path.is_file():
            # Try locating inside connected NAS root if pat_folder & source_filename are known
            pat_folder = str(fp.get("pat_folder", "") or "")
            src_name = str(fp.get("source_filename", "") or "")
            if self.sidebar.nas_root is not None and pat_folder and src_name:
                candidate = self.sidebar.nas_root / pat_folder / src_name
                if candidate.is_file():
                    src_path = candidate

        if src_path is None or not src_path.is_file():
            QMessageBox.information(
                self,
                "Locate Read-Only Source File",
                f"The original read-only OCT file could not be found at:\n{hint_str or '(unknown)'}\n\n"
                f"Please locate '{fp.get('source_filename', 'source file')}' (.e2e or .sdb) to re-link this project.",
            )
            located, _ = QFileDialog.getOpenFileName(
                self,
                "Locate Original OCT Source File (Read-Only)",
                str(self.sidebar.nas_root or Path.home()),
                "Heidelberg OCT Files (*.e2e *.sdb);;All Files (*)",
            )
            if not located:
                return False
            src_path = Path(located)

        try:
            series = self._load_source_series_for_project(src_path, expected_vkey)
            if series is None:
                raise ValueError(f"No readable OCT volume found inside {src_path.name}.")
            restored_rois, warnings = apply_project_to_series(proj, series)
        except Exception as exc:
            QMessageBox.critical(self, "Project Re-Link Failed", str(exc))
            return False

        # Restore analysis settings & load series cleanly
        self._thresholds = proj.thresholds
        self.sidebar.spin_sectors.blockSignals(True)
        self.sidebar.spin_window_pct.blockSignals(True)
        self.sidebar.chk_exclude_flagged.blockSignals(True)
        self.sidebar.spin_sectors.setValue(max(2, min(10, proj.num_sectors)))
        self.sidebar.spin_window_pct.setValue(max(5, min(50, proj.window_width_pct)))
        self.sidebar.chk_exclude_flagged.setChecked(proj.thresholds.exclude_flagged_from_summary)
        self.sidebar.spin_sectors.blockSignals(False)
        self.sidebar.spin_window_pct.blockSignals(False)
        self.sidebar.chk_exclude_flagged.blockSignals(False)

        self._series = series
        self._custom_rois = restored_rois
        self._roi_counter = len(restored_rois)
        self._has_unsaved_edits = False
        self._last_project_path = project_path
        self._recompute_analysis(reset_slice=True)

        if warnings:
            QMessageBox.warning(
                self,
                "Project Loaded With Warnings",
                "The project was loaded in read-only mode with the following note(s):\n\n• "
                + "\n• ".join(warnings),
            )
        self.show_status(
            f"Loaded project {project_path.name} ({len(series.contours.modified_slices)} edited slice(s), "
            f"{len(restored_rois)} ROI(s))."
        )
        return True

    def apply_project_dialog(self) -> None:
        """Apply a saved .octopy.json file onto the currently loaded read-only series."""
        if self._series is None:
            QMessageBox.information(
                self, "No Series Loaded", "Open an OCT series first before applying annotations."
            )
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Apply OCToPy Annotations (.octopy.json)",
            str(Path.home()),
            f"OCToPy Project (*{PROJECT_FILE_SUFFIX} *.json)",
        )
        if not path_str:
            return
        try:
            proj = load_project_json(path_str)
            restored_rois, warnings = apply_project_to_series(proj, self._series)
        except Exception as exc:
            QMessageBox.critical(self, "Apply Annotations Failed", str(exc))
            return

        self._thresholds = proj.thresholds
        self._custom_rois = restored_rois
        self._roi_counter = len(restored_rois)
        self._has_unsaved_edits = False
        self._last_project_path = Path(path_str)
        self._recompute_analysis(reset_slice=False)
        if warnings:
            QMessageBox.warning(
                self, "Annotations Applied With Warnings", "• " + "\n• ".join(warnings)
            )
        self.show_status(f"Applied annotations from {Path(path_str).name}.")

    def export_e2e_copy_dialog(self) -> None:
        """Save an unmodified byte-for-byte copy of the active .e2e file strictly outside the NAS/source."""
        if self._series is None:
            QMessageBox.information(self, "No Series Loaded", "Open a standalone .e2e file first.")
            return
        src_file = resolve_series_source_file(self._series)
        if src_file is None or src_file.suffix.lower() != ".e2e":
            QMessageBox.information(
                self,
                "Standalone .e2e Only",
                "Unmodified .e2e copy export is available when viewing a standalone .e2e file.\n"
                "For HEYEX NAS series, use 'Save Project / Annotations (.octopy.json)...' outside the NAS.",
            )
            return

        default_file = str(Path.home() / src_file.name)
        target, _ = QFileDialog.getSaveFileName(
            self,
            "Export Unmodified .e2e Copy (Always Outside NAS & Source Folder)",
            default_file,
            "Heidelberg E2E (*.e2e)",
        )
        if not target:
            return
        if not target.lower().endswith(".e2e"):
            target += ".e2e"
        try:
            copied, sha = export_readonly_e2e_copy(
                src_file, target, forbidden_roots=self._forbidden_output_roots()
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return
        except Exception as exc:
            QMessageBox.critical(self, "Copy Failed", f"Could not export .e2e copy:\n{exc}")
            return

        QMessageBox.information(
            self,
            "Read-Only .e2e Copy Saved",
            f"Saved unmodified byte-for-byte copy outside source folder:\n{copied}\n\nSHA-256 verified:\n{sha}",
        )
        self.show_status(f"Exported unmodified .e2e copy: {copied.name}")

    # ------------------------------------------------------------------
    # Export Dialogs (all protected by centralized read-only safety guard)
    # ------------------------------------------------------------------

    def _default_export_prefix(self) -> str:
        if self._series is None:
            return "octopy_export"
        p = self._series.patient
        s = self._series.summary
        return sanitize_filename(f"{p.display_name}_{s.volume_key}_{s.laterality or 'U'}")

    def export_csv_dialog(self) -> None:
        if self._analysis is None:
            QMessageBox.information(self, "No Data", "Load an OCT series before exporting CSVs.")
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Select Output Directory for CSV Files (Outside NAS)", str(Path.home())
        )
        if not folder:
            return
        try:
            created = export_measurements_csv(
                self._analysis,
                folder,
                self._default_export_prefix(),
                forbidden_roots=self._forbidden_output_roots(),
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return
        names = "\n".join(f"• {p.name}" for p in created)
        QMessageBox.information(self, "CSV Export Complete", f"Saved files in {folder}:\n\n{names}")
        self.show_status(f"Exported {len(created)} CSV file(s) to {folder}.")

    def export_xlsx_dialog(self) -> None:
        if self._analysis is None:
            QMessageBox.information(self, "No Data", "Load an OCT series before exporting Excel.")
            return
        default_file = str(Path.home() / f"{self._default_export_prefix()}_thickness.xlsx")
        target, _ = QFileDialog.getSaveFileName(
            self, "Save Excel Thickness Report (Outside NAS)", default_file, "Excel Workbook (*.xlsx)"
        )
        if not target:
            return
        if not target.lower().endswith(".xlsx"):
            target += ".xlsx"
        try:
            out = export_measurements_xlsx(
                self._analysis,
                target,
                forbidden_roots=self._forbidden_output_roots(),
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return
        QMessageBox.information(self, "Excel Export Complete", f"Saved workbook:\n{out}")
        self.show_status(f"Exported Excel workbook: {out.name}")

    def export_annotated_png_dialog(self) -> None:
        if self._series is None:
            return
        default_file = str(
            Path.home()
            / f"{self._default_export_prefix()}_slice_{self.viewer.current_slice_index:03d}.png"
        )
        target, _ = QFileDialog.getSaveFileName(
            self, "Save Annotated B-Scan & Profile PNG (Outside NAS)", default_file, "PNG Image (*.png)"
        )
        if not target:
            return
        try:
            safe_target = validate_output_path_outside_sources(
                target, forbidden_roots=self._forbidden_output_roots()
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return
        out = self.viewer.export_annotated_png(safe_target)
        self.show_status(f"Saved annotated PNG: {out.name}")

    def export_volume_images_dialog(self) -> None:
        if self._series is None:
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Select Destination Folder for PNG / TIFF / Fundus Export (Outside NAS)", str(Path.home())
        )
        if not folder:
            return
        try:
            created = export_volume_images(
                self._series,
                folder,
                self._default_export_prefix(),
                formats=["png", "tiff", "fundus"],
                draw_contours=self.sidebar.chk_contours.isChecked(),
                apply_anatomical_scale=True,
                forbidden_roots=self._forbidden_output_roots(),
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return
        QMessageBox.information(
            self,
            "Image Export Complete",
            f"Exported {len(created)} image file(s) (PNG slices, multi-page TIFF, and Fundus if present) to:\n{folder}",
        )
        self.show_status(f"Exported {len(created)} image file(s) to {folder}.")

    def export_timeline_csv_dialog(self) -> None:
        patient = self.longitudinal_widget.patient
        points = self.longitudinal_widget.points
        if patient is None or not points:
            return
        prefix = sanitize_filename(f"{patient.display_name}_longitudinal")
        default_file = str(Path.home() / f"{prefix}.csv")
        target, _ = QFileDialog.getSaveFileName(
            self, "Save Longitudinal Progression CSV (Outside NAS)", default_file, "CSV Files (*.csv)"
        )
        if not target:
            return
        if not target.lower().endswith(".csv"):
            target += ".csv"
        try:
            out = export_longitudinal_csv(
                patient,
                points,
                target,
                forbidden_roots=self._forbidden_output_roots(),
            )
        except ReadOnlySafetyError as exc:
            self._show_safety_blocked(exc)
            return
        QMessageBox.information(
            self, "Timeline Export Complete", f"Saved longitudinal progression CSV:\n{out}"
        )
        self.show_status(f"Exported longitudinal CSV: {out.name}")

    # ------------------------------------------------------------------
    # Dialogs & Clean Shutdown
    # ------------------------------------------------------------------

    def open_settings_dialog(self) -> None:
        dlg = SettingsDialog(
            thresholds=self._thresholds,
            default_sectors=self.sidebar.spin_sectors.value(),
            default_window_pct=self.sidebar.spin_window_pct.value(),
            cache=self._cache,
            operator_id=self._operator_id,
            parent=self,
        )
        if dlg.exec():
            cfg, sectors, win_pct = dlg.get_values()
            self._operator_id = dlg.get_operator_id()
            self.viewer.set_operator_id(self._operator_id)
            if self._series is not None:
                self._series.contours.operator_id = self._operator_id
            self._thresholds = cfg
            self._settings.setValue("quality/min_valid_pct", cfg.min_valid_pct)
            self._settings.setValue("quality/min_median_um", cfg.min_median_um)
            self._settings.setValue("quality/max_median_um", cfg.max_median_um)
            self._settings.setValue(
                "quality/exclude_flagged",
                "true" if cfg.exclude_flagged_from_summary else "false",
            )
            self._settings.setValue("provenance/operator_id", self._operator_id)
            self.sidebar.spin_sectors.setValue(sectors)
            self.sidebar.spin_window_pct.setValue(win_pct)
            self.sidebar.chk_exclude_flagged.setChecked(cfg.exclude_flagged_from_summary)
            self.sidebar.set_thresholds(cfg)
            self.batch_tab.set_thresholds(cfg, sectors)
            self._recompute_analysis(reset_slice=False)

    def open_about_dialog(self) -> None:
        dlg = AboutDialog(theme=self._theme, parent=self)
        dlg.exec()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._confirm_discard_unsaved_edits():
            event.ignore()
            return
        self.sidebar.shutdown_workers()
        self.batch_tab.shutdown_worker()
        super().closeEvent(event)
