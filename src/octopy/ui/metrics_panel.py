"""Quantitative metrics panel: KPI cards, Final Measurement decision bar, Sectors & Custom ROIs tables & exports."""

from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from octopy.core.models import (
    MEASUREMENT_REASON_PRESETS,
    CustomROI,
    MeasurementVerification,
    RegionStats,
    SelectedMeasurement,
    SliceAnalysis,
    VolumeAnalysis,
)
from octopy.ui.themes import ThemePalette, get_palette


def _fmt_um(val: float) -> str:
    return "—" if math.isnan(val) else f"{val:.1f}"


def _fmt_mean_sd(mean: float, sd: float) -> str:
    if math.isnan(mean):
        return "—"
    if math.isnan(sd):
        return f"{mean:.1f} µm"
    return f"{mean:.1f} ± {sd:.1f} µm"


def _repolish(widget: QWidget) -> None:
    st = widget.style()
    if st is not None:
        st.unpolish(widget)
        st.polish(widget)
    widget.update()


class _KpiCard(QFrame):
    select_clicked = Signal()

    def __init__(self, title: str, select_tooltip: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFrame")
        self.setProperty("selected", False)
        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(10, 6, 10, 6)
        vbox.setSpacing(2)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(4)

        self.lbl_title = QLabel(title)
        self.lbl_title.setObjectName("KpiTitle")
        hdr.addWidget(self.lbl_title, stretch=1)

        self.btn_select = QPushButton("☆ Use")
        self.btn_select.setObjectName("SelectFinalButton")
        self.btn_select.setProperty("selected", False)
        self.btn_select.setEnabled(False)
        self.btn_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_select.setToolTip(
            select_tooltip or f"Select {title} as the official final measurement for this exam"
        )
        self.btn_select.clicked.connect(self.select_clicked.emit)
        hdr.addWidget(self.btn_select)

        self.lbl_value = QLabel("—")
        self.lbl_value.setObjectName("KpiValue")
        self.lbl_sub = QLabel("—")
        self.lbl_sub.setObjectName("MutedLabel")

        vbox.addLayout(hdr)
        vbox.addWidget(self.lbl_value)
        vbox.addWidget(self.lbl_sub)

    def set_metrics(self, value_text: str, sub_text: str) -> None:
        self.lbl_value.setText(value_text)
        self.lbl_sub.setText(sub_text)

    def set_select_enabled(self, enabled: bool) -> None:
        self.btn_select.setEnabled(enabled)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.btn_select.setProperty("selected", bool(selected))
        self.btn_select.setText("★ Final" if selected else "☆ Use")
        _repolish(self)
        _repolish(self.btn_select)


class MetricsPanelWidget(QWidget):
    """Bottom quantitative readout panel with KPI cards, Final Measurement bar, Sectors & ROIs tables & exports."""

    roi_renamed = Signal(str, str)  # roi_id, new_name
    roi_deleted = Signal(str)  # roi_id
    roi_clicked = Signal(object)  # CustomROI
    export_csv_requested = Signal()
    export_xlsx_requested = Signal()
    export_annotated_png_requested = Signal()
    export_volume_images_requested = Signal()

    # Official final measurement provenance signals (v3.1)
    select_volume_requested = Signal()
    select_slice_requested = Signal()
    select_window_requested = Signal()
    select_sector_requested = Signal(int)  # sector_idx (0-based on active slice)
    select_roi_requested = Signal(str)  # roi_id
    clear_selection_requested = Signal()
    selection_metadata_changed = Signal(str, str, str, str)  # metric, timepoint, reason, note
    focus_selection_requested = Signal()
    audit_selection_requested = Signal()
    save_project_requested = Signal()

    def __init__(self, theme: str = "light", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._palette: ThemePalette = get_palette(theme)
        self._rois: list[CustomROI] = []
        self._active_slice_idx: int = 0
        self._selected_measurement: SelectedMeasurement | None = None
        self._verification: MeasurementVerification = MeasurementVerification(status="none")
        self._has_unsaved_decision: bool = False
        self._populating_rois = False
        self._updating_selection_ui = False
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 4)
        root.setSpacing(5)

        # Row 1: KPI Cards + Export Action Buttons
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.kpi_volume = _KpiCard(
            "Volume Summary",
            "Use Volume Summary (all included B-scans) as the official final measurement",
        )
        self.kpi_volume.select_clicked.connect(self.select_volume_requested.emit)

        self.kpi_slice = _KpiCard(
            "Active B-Scan",
            "Use this single B-scan (full width) as the official final measurement",
        )
        self.kpi_slice.select_clicked.connect(self.select_slice_requested.emit)

        self.kpi_window = _KpiCard(
            "Sliding Window",
            "Auto-pin the current Sliding Window (with active Pin Scope) as a Custom ROI and set as Final Measurement",
        )
        self.kpi_window.select_clicked.connect(self.select_window_requested.emit)

        top_row.addWidget(self.kpi_volume, stretch=1)
        top_row.addWidget(self.kpi_slice, stretch=1)
        top_row.addWidget(self.kpi_window, stretch=1)

        # Compact export button stack
        exp_frame = QFrame()
        exp_frame.setObjectName("CardFrame")
        exp_layout = QVBoxLayout(exp_frame)
        exp_layout.setContentsMargins(8, 6, 8, 6)
        exp_layout.setSpacing(4)

        row_a = QHBoxLayout()
        row_a.setSpacing(6)
        self.btn_export_csv = QPushButton("Export CSV")
        self.btn_export_csv.setObjectName("PrimaryButton")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.clicked.connect(self.export_csv_requested.emit)
        row_a.addWidget(self.btn_export_csv)

        self.btn_export_xlsx = QPushButton("Export Excel (.xlsx)")
        self.btn_export_xlsx.setObjectName("AccentButton")
        self.btn_export_xlsx.setEnabled(False)
        self.btn_export_xlsx.clicked.connect(self.export_xlsx_requested.emit)
        row_a.addWidget(self.btn_export_xlsx)
        exp_layout.addLayout(row_a)

        row_b = QHBoxLayout()
        row_b.setSpacing(6)
        self.btn_export_plot = QPushButton("Save Annotated PNG")
        self.btn_export_plot.setEnabled(False)
        self.btn_export_plot.clicked.connect(self.export_annotated_png_requested.emit)
        row_b.addWidget(self.btn_export_plot)

        self.btn_export_imgs = QPushButton("Export PNG / TIFF")
        self.btn_export_imgs.setEnabled(False)
        self.btn_export_imgs.clicked.connect(self.export_volume_images_requested.emit)
        row_b.addWidget(self.btn_export_imgs)
        exp_layout.addLayout(row_b)

        top_row.addWidget(exp_frame)
        root.addLayout(top_row)

        # Row 2: Compact Official "Final Measurement" Provenance Bar
        self.selected_bar = QFrame()
        self.selected_bar.setObjectName("SelectedMeasurementBar")
        self.selected_bar.setProperty("active", False)
        sb_layout = QVBoxLayout(self.selected_bar)
        sb_layout.setContentsMargins(10, 5, 10, 5)
        sb_layout.setSpacing(4)

        self.lbl_sel_empty = QLabel(
            "☆ Final Measurement: None selected — click '☆ Use' on Volume, Active B-Scan, "
            "Sliding Window, Sector, or Custom ROI to record your reported value."
        )
        self.lbl_sel_empty.setObjectName("MutedLabel")
        sb_layout.addWidget(self.lbl_sel_empty)

        self.sel_active_box = QWidget()
        self.sel_active_box.setVisible(False)
        sa_layout = QVBoxLayout(self.sel_active_box)
        sa_layout.setContentsMargins(0, 0, 0, 0)
        sa_layout.setSpacing(4)

        # Line 1: Value + Source Chip + Provenance + Verification Pill + Actions
        sel_top = QHBoxLayout()
        sel_top.setSpacing(8)

        self.lbl_sel_value = QLabel("★ —")
        self.lbl_sel_value.setObjectName("SelectedValueLabel")
        sel_top.addWidget(self.lbl_sel_value)

        self.btn_sel_source_chip = QPushButton("Source")
        self.btn_sel_source_chip.setObjectName("SourceChipButton")
        self.btn_sel_source_chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sel_source_chip.setToolTip("Click to jump to and highlight this measurement in the viewer")
        self.btn_sel_source_chip.clicked.connect(self.focus_selection_requested.emit)
        sel_top.addWidget(self.btn_sel_source_chip)

        self.lbl_sel_prov_pill = QLabel("HEYEX")
        sel_top.addWidget(self.lbl_sel_prov_pill)

        self.lbl_sel_verif_pill = QLabel("")
        sel_top.addWidget(self.lbl_sel_verif_pill)

        sel_top.addStretch(1)

        self.btn_sel_audit = QPushButton("Audit...")
        self.btn_sel_audit.setToolTip("Inspect complete traceability and statistical snapshot")
        self.btn_sel_audit.clicked.connect(self.audit_selection_requested.emit)
        sel_top.addWidget(self.btn_sel_audit)

        self.btn_sel_save = QPushButton("Save .octopy.json")
        self.btn_sel_save.setObjectName("AccentButton")
        self.btn_sel_save.setToolTip("Save this final measurement decision & edits to an external .octopy.json")
        self.btn_sel_save.clicked.connect(self.save_project_requested.emit)
        sel_top.addWidget(self.btn_sel_save)

        self.btn_sel_clear = QPushButton("Clear")
        self.btn_sel_clear.setToolTip("Clear the selected final measurement")
        self.btn_sel_clear.clicked.connect(self.clear_selection_requested.emit)
        sel_top.addWidget(self.btn_sel_clear)
        sa_layout.addLayout(sel_top)

        # Line 2: Metric selector + Timepoint/Tag + Reason preset + Optional Note
        sel_meta = QHBoxLayout()
        sel_meta.setSpacing(6)

        lbl_m = QLabel("Metric:")
        lbl_m.setObjectName("MutedLabel")
        sel_meta.addWidget(lbl_m)

        self.combo_sel_metric = QComboBox()
        self.combo_sel_metric.addItem("Mean ± SD", "mean")
        self.combo_sel_metric.addItem("Median (IQR)", "median")
        self.combo_sel_metric.setFixedWidth(116)
        self.combo_sel_metric.currentIndexChanged.connect(self._on_selection_meta_edited)
        sel_meta.addWidget(self.combo_sel_metric)

        lbl_tp = QLabel("Tag:")
        lbl_tp.setObjectName("MutedLabel")
        sel_meta.addWidget(lbl_tp)

        self.edit_sel_timepoint = QLineEdit()
        self.edit_sel_timepoint.setPlaceholderText("e.g. D+6")
        self.edit_sel_timepoint.setFixedWidth(92)
        self.edit_sel_timepoint.setToolTip("Optional experimental timepoint or group label (e.g. D+6, Baseline)")
        self.edit_sel_timepoint.textEdited.connect(self._on_selection_meta_edited)
        sel_meta.addWidget(self.edit_sel_timepoint)

        lbl_rsn = QLabel("Reason:")
        lbl_rsn.setObjectName("MutedLabel")
        sel_meta.addWidget(lbl_rsn)

        self.combo_sel_reason = QComboBox()
        self.combo_sel_reason.setEditable(True)
        self.combo_sel_reason.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for preset in MEASUREMENT_REASON_PRESETS:
            self.combo_sel_reason.addItem(preset)
        if self.combo_sel_reason.lineEdit() is not None:
            self.combo_sel_reason.lineEdit().setPlaceholderText("Select or type reason...")
        self.combo_sel_reason.setMinimumWidth(195)
        self.combo_sel_reason.currentTextChanged.connect(self._on_selection_meta_edited)
        sel_meta.addWidget(self.combo_sel_reason)

        lbl_note = QLabel("Note:")
        lbl_note.setObjectName("MutedLabel")
        sel_meta.addWidget(lbl_note)

        self.edit_sel_note = QLineEdit()
        self.edit_sel_note.setPlaceholderText("Optional scientific justification...")
        self.edit_sel_note.textEdited.connect(self._on_selection_meta_edited)
        sel_meta.addWidget(self.edit_sel_note, stretch=1)

        sa_layout.addLayout(sel_meta)
        sb_layout.addWidget(self.sel_active_box)
        root.addWidget(self.selected_bar)

        # Row 3: Tabbed Sectors & Custom ROIs Tables
        self.tables_tabs = QTabWidget()
        self.tables_tabs.setMinimumHeight(115)
        self.tables_tabs.setMaximumHeight(195)

        # Sectors table
        self.tbl_sectors = QTableWidget(0, 9)
        self.tbl_sectors.setHorizontalHeaderLabels(
            [
                "Sector",
                "X (px)",
                "Span (%)",
                "Mean (µm)",
                "SD (µm)",
                "Median (µm)",
                "Min–Max (µm)",
                "Valid %",
                "Final",
            ]
        )
        self.tbl_sectors.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_sectors.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_sectors.setAlternatingRowColors(True)
        self.tbl_sectors.verticalHeader().setVisible(False)
        self.tbl_sectors.verticalHeader().setDefaultSectionSize(23)
        shdr = self.tbl_sectors.horizontalHeader()
        for col in range(8):
            shdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        shdr.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        self.tables_tabs.addTab(self.tbl_sectors, "Sectors (Active Slice)")

        # Custom ROIs table (single logical row per single-slice, range, or volumetric ROI)
        self.tbl_rois = QTableWidget(0, 9)
        self.tbl_rois.setHorizontalHeaderLabels(
            [
                "Scope",
                "ROI Name (double-click to edit)",
                "X Range (px / %)",
                "Mean ± SD",
                "Median (µm)",
                "Min–Max (µm)",
                "Slices",
                "Final",
                "Action",
            ]
        )
        self.tbl_rois.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_rois.setAlternatingRowColors(True)
        self.tbl_rois.verticalHeader().setVisible(False)
        self.tbl_rois.verticalHeader().setDefaultSectionSize(24)
        rhdr = self.tbl_rois.horizontalHeader()
        rhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        rhdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        rhdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        rhdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        rhdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        rhdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        rhdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        rhdr.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        rhdr.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_rois.itemChanged.connect(self._on_roi_item_changed)
        self.tbl_rois.cellClicked.connect(self._on_roi_cell_clicked)
        self.tables_tabs.addTab(self.tbl_rois, "Custom ROIs (0)")

        root.addWidget(self.tables_tabs)

    def apply_theme(self, theme: str) -> None:
        self._theme = "dark" if theme == "dark" else "light"
        self._palette = get_palette(self._theme)
        self._refresh_selection_pills()

    def set_export_enabled(self, enabled: bool) -> None:
        for btn in (
            self.btn_export_csv,
            self.btn_export_xlsx,
            self.btn_export_plot,
            self.btn_export_imgs,
        ):
            btn.setEnabled(enabled)
        self.kpi_volume.set_select_enabled(enabled)
        self.kpi_slice.set_select_enabled(enabled)
        self.kpi_window.set_select_enabled(enabled)

    def update_analysis(
        self,
        analysis: VolumeAnalysis | None,
        slice_idx: int,
        *,
        selected_measurement: SelectedMeasurement | None = None,
        verification: MeasurementVerification | None = None,
        has_unsaved_decision: bool = False,
    ) -> None:
        self._active_slice_idx = max(0, int(slice_idx))
        if selected_measurement is not None or analysis is None:
            self._selected_measurement = selected_measurement
        elif analysis is not None:
            self._selected_measurement = analysis.selected_measurement
        if verification is not None:
            self._verification = verification
        elif analysis is None:
            self._verification = MeasurementVerification(status="none")
        self._has_unsaved_decision = bool(has_unsaved_decision)

        if analysis is None or not analysis.slices:
            self.set_export_enabled(False)
            self.kpi_volume.set_metrics("—", "No volume loaded")
            self.kpi_slice.set_metrics("—", "—")
            self.kpi_window.set_metrics("—", "—")
            self.kpi_volume.set_selected(False)
            self.kpi_slice.set_selected(False)
            self.kpi_window.set_selected(False)
            self.tbl_sectors.setRowCount(0)
            self._populate_rois([], num_slices=0)
            self.update_selected_measurement(
                None,
                verification=MeasurementVerification(status="none"),
                has_unsaved=False,
            )
            return

        self.set_export_enabled(True)
        prov_note = (
            f" · Manual ({len(analysis.modified_slices)} sl)"
            if analysis.modified_slices
            else ""
        )
        self.kpi_volume.set_metrics(
            _fmt_mean_sd(analysis.mean_um, analysis.sd_um),
            f"Med: {_fmt_um(analysis.median_um)} µm · Valid: {analysis.valid_slices}/{len(analysis.slices)}{prov_note}",
        )

        clamped_idx = max(0, min(len(analysis.slices) - 1, slice_idx))
        self._active_slice_idx = clamped_idx
        sl: SliceAnalysis = analysis.slices[clamped_idx]
        g = sl.global_stats
        self.kpi_slice.set_metrics(
            _fmt_mean_sd(g.mean_um, g.sd_um),
            f"Med: {_fmt_um(g.median_um)} µm · Min–Max: {_fmt_um(g.min_um)}–{_fmt_um(g.max_um)} · {g.valid_pct:.0f}%",
        )

        sel = self._selected_measurement
        self.kpi_volume.set_selected(sel is not None and sel.source_type == "volume_summary")
        self.kpi_slice.set_selected(
            sel is not None
            and sel.source_type == "single_slice"
            and sel.slice_idx == clamped_idx
        )
        self.kpi_window.set_selected(False)

        self.tbl_sectors.clearContents()
        self.tbl_sectors.setRowCount(len(sl.sectors))
        for r, sec in enumerate(sl.sectors):
            vals = [
                sec.label,
                f"{sec.x_start_px}–{sec.x_end_px}",
                f"{sec.x_start_pct:.0f}–{sec.x_end_pct:.0f}%",
                _fmt_um(sec.mean_um),
                _fmt_um(sec.sd_um),
                _fmt_um(sec.median_um),
                f"{_fmt_um(sec.min_um)}–{_fmt_um(sec.max_um)}",
                f"{sec.valid_pct:.0f}%",
            ]
            for c, text in enumerate(vals):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_sectors.setItem(r, c, item)

            is_sec_sel = (
                sel is not None
                and sel.source_type == "sector"
                and sel.slice_idx == clamped_idx
                and sel.sector_idx == r
            )
            btn_sec = QPushButton("★ Final" if is_sec_sel else "☆ Use")
            btn_sec.setObjectName("SelectFinalButton")
            btn_sec.setProperty("selected", is_sec_sel)
            btn_sec.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_sec.clicked.connect(lambda _checked=False, idx=r: self.select_sector_requested.emit(idx))
            self.tbl_sectors.setCellWidget(r, 8, btn_sec)

        self._populate_rois(analysis.custom_rois, num_slices=len(analysis.slices))
        self.update_selected_measurement(
            sel,
            verification=self._verification,
            has_unsaved=self._has_unsaved_decision,
        )

    def update_selected_measurement(
        self,
        selected: SelectedMeasurement | None,
        *,
        verification: MeasurementVerification | None = None,
        has_unsaved: bool = False,
    ) -> None:
        """Refresh the compact Final Measurement bar without re-triggering user edit signals."""
        self._selected_measurement = selected
        if verification is not None:
            self._verification = verification
        self._has_unsaved_decision = bool(has_unsaved)

        is_active = selected is not None
        self.selected_bar.setProperty("active", is_active)
        _repolish(self.selected_bar)
        self.lbl_sel_empty.setVisible(not is_active)
        self.sel_active_box.setVisible(is_active)

        if selected is None:
            return

        self._updating_selection_ui = True
        try:
            tp_prefix = f"[{selected.timepoint_label}] " if selected.timepoint_label else ""
            self.lbl_sel_value.setText(f"★ {tp_prefix}{selected.formatted_primary()}")
            self.btn_sel_source_chip.setText(selected.source_label or selected.source_type)

            idx_metric = self.combo_sel_metric.findData(selected.primary_metric)
            if idx_metric >= 0 and self.combo_sel_metric.currentIndex() != idx_metric:
                self.combo_sel_metric.setCurrentIndex(idx_metric)

            if self.edit_sel_timepoint.text() != selected.timepoint_label:
                self.edit_sel_timepoint.setText(selected.timepoint_label)
            if self.combo_sel_reason.currentText() != selected.reason_tag:
                self.combo_sel_reason.setCurrentText(selected.reason_tag)
            if self.edit_sel_note.text() != selected.note:
                self.edit_sel_note.setText(selected.note)
        finally:
            self._updating_selection_ui = False

        self._refresh_selection_pills()

    def _refresh_selection_pills(self) -> None:
        sel = self._selected_measurement
        if sel is None:
            return
        p = self._palette

        # Segmentation provenance pill
        if sel.modified_slices_used:
            n_mod = len(sel.modified_slices_used)
            prov_txt = (
                f"Manual Corrected ({n_mod} sl)"
                if sel.segmentation_source == "manual_corrected"
                else f"Manual ({n_mod} sl)"
            )
            p_bg, p_fg = p.warn_bg, p.warn_fg
        elif sel.segmentation_source == "heyex":
            prov_txt = "HEYEX Original"
            p_bg, p_fg = p.ok_bg, p.ok_fg
        else:
            prov_txt = sel.segmentation_source.upper() or "NONE"
            p_bg, p_fg = p.muted_bg, p.muted_fg

        self.lbl_sel_prov_pill.setText(prov_txt)
        self.lbl_sel_prov_pill.setStyleSheet(
            f"background-color: {p_bg}; color: {p_fg}; border-radius: 10px; "
            f"padding: 2px 9px; font-size: 10px; font-weight: 700;"
        )

        # Verification / save-state pill
        v = self._verification
        if v.status == "verified" and not self._has_unsaved_decision:
            v_txt = f"✓ Verified ({v.recomputed_value_um:.1f} µm)" if not math.isnan(v.recomputed_value_um) else "✓ Verified"
            v_bg, v_fg = p.ok_bg, p.ok_fg
            v_tip = v.message
        elif v.status == "mismatch":
            v_txt = (
                f"⚠ Mismatch (Saved {v.saved_value_um:.1f} vs Live {v.recomputed_value_um:.1f} µm)"
                if (not math.isnan(v.saved_value_um) and not math.isnan(v.recomputed_value_um))
                else "⚠ Mismatch"
            )
            v_bg, v_fg = "#FEE2E2" if self._theme == "light" else "#7F1D1D", "#991B1B" if self._theme == "light" else "#FECACA"
            v_tip = v.message
        elif v.status == "missing_source":
            v_txt = "⚠ Target Missing"
            v_bg, v_fg = p.warn_bg, p.warn_fg
            v_tip = v.message
        elif self._has_unsaved_decision:
            v_txt = "● Unsaved decision"
            v_bg, v_fg = p.muted_bg, p.muted_fg
            v_tip = "Save as .octopy.json outside the NAS to persist this final measurement decision"
        else:
            v_txt = "✓ Saved"
            v_bg, v_fg = p.ok_bg, p.ok_fg
            v_tip = "Saved in .octopy.json"

        self.lbl_sel_verif_pill.setText(v_txt)
        self.lbl_sel_verif_pill.setToolTip(v_tip)
        self.lbl_sel_verif_pill.setStyleSheet(
            f"background-color: {v_bg}; color: {v_fg}; border-radius: 10px; "
            f"padding: 2px 9px; font-size: 10px; font-weight: 700;"
        )

    def _on_selection_meta_edited(self) -> None:
        if self._updating_selection_ui or self._selected_measurement is None:
            return
        metric = str(self.combo_sel_metric.currentData() or "mean")
        timepoint = self.edit_sel_timepoint.text().strip()
        reason = self.combo_sel_reason.currentText().strip()
        note = self.edit_sel_note.text().strip()
        self.selection_metadata_changed.emit(metric, timepoint, reason, note)

    def update_window_stats(self, stats: RegionStats) -> None:
        self.kpi_window.set_metrics(
            _fmt_mean_sd(stats.mean_um, stats.sd_um),
            f"Med: {_fmt_um(stats.median_um)} µm · {stats.x_start_pct:.0f}–{stats.x_end_pct:.0f}% ({stats.valid_pct:.0f}% valid)",
        )

    def _populate_rois(self, rois: list[CustomROI], num_slices: int = 0) -> None:
        self._rois = list(rois)
        sel = self._selected_measurement
        self._populating_rois = True
        try:
            self.tables_tabs.setTabText(1, f"Custom ROIs ({len(rois)})")
            self.tbl_rois.clearContents()
            self.tbl_rois.setRowCount(0)
            self.tbl_rois.setRowCount(len(rois))
            for r, roi in enumerate(rois):
                st = roi.stats
                it_scope = QTableWidgetItem(roi.slice_range_label(num_slices or None))
                it_scope.setFlags(it_scope.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it_scope.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                it_name = QTableWidgetItem(roi.name)
                it_name.setData(Qt.ItemDataRole.UserRole, roi.roi_id)

                rng_txt = (
                    f"{st.x_start_px}–{st.x_end_px} px ({st.x_start_pct:.0f}–{st.x_end_pct:.0f}%)"
                    if st
                    else f"{roi.x_start_px}–{roi.x_end_px} px"
                )
                it_rng = QTableWidgetItem(rng_txt)
                it_rng.setFlags(it_rng.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it_rng.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                it_mean = QTableWidgetItem(_fmt_mean_sd(st.mean_um, st.sd_um) if st else "—")
                it_mean.setFlags(it_mean.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it_mean.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                it_med = QTableWidgetItem(_fmt_um(st.median_um) if st else "—")
                it_med.setFlags(it_med.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it_med.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                it_mm = QTableWidgetItem(
                    f"{_fmt_um(st.min_um)}–{_fmt_um(st.max_um)}" if st else "—"
                )
                it_mm.setFlags(it_mm.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it_mm.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                sl_txt = f"{roi.n_slices_included}/{roi.n_slices_total}"
                if roi.n_slices_flagged > 0:
                    sl_txt += "*"
                it_sl_cnt = QTableWidgetItem(sl_txt)
                it_sl_cnt.setFlags(it_sl_cnt.flags() & ~Qt.ItemFlag.ItemIsEditable)
                it_sl_cnt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if roi.n_slices_flagged > 0:
                    it_sl_cnt.setToolTip(
                        f"{roi.n_slices_included} included / {roi.n_slices_total} total "
                        f"({roi.n_slices_flagged} flagged)"
                    )

                self.tbl_rois.setItem(r, 0, it_scope)
                self.tbl_rois.setItem(r, 1, it_name)
                self.tbl_rois.setItem(r, 2, it_rng)
                self.tbl_rois.setItem(r, 3, it_mean)
                self.tbl_rois.setItem(r, 4, it_med)
                self.tbl_rois.setItem(r, 5, it_mm)
                self.tbl_rois.setItem(r, 6, it_sl_cnt)

                is_roi_sel = (
                    sel is not None
                    and sel.source_type == "custom_roi"
                    and sel.roi_id == roi.roi_id
                )
                sel_btn = QPushButton("★ Final" if is_roi_sel else "☆ Use")
                sel_btn.setObjectName("SelectFinalButton")
                sel_btn.setProperty("selected", is_roi_sel)
                sel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                sel_btn.clicked.connect(
                    lambda _checked=False, rid=roi.roi_id: self.select_roi_requested.emit(rid)
                )
                self.tbl_rois.setCellWidget(r, 7, sel_btn)

                del_btn = QPushButton("Remove")
                del_btn.clicked.connect(lambda _checked=False, rid=roi.roi_id: self.roi_deleted.emit(rid))
                self.tbl_rois.setCellWidget(r, 8, del_btn)
        finally:
            self._populating_rois = False

    def _on_roi_item_changed(self, item: QTableWidgetItem) -> None:
        if self._populating_rois or item.column() != 1:
            return
        roi_id = item.data(Qt.ItemDataRole.UserRole)
        new_name = item.text().strip()
        if roi_id and new_name:
            self.roi_renamed.emit(str(roi_id), new_name)

    def _on_roi_cell_clicked(self, row: int, col: int) -> None:
        if col in (7, 8) or not (0 <= row < len(self._rois)):
            return
        self.roi_clicked.emit(self._rois[row])
