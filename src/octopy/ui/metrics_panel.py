"""Quantitative metrics panel: KPI cards, N-sector breakdown table, editable Custom ROIs & export bar."""

from __future__ import annotations

import math

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from octopy.core.models import CustomROI, RegionStats, SliceAnalysis, VolumeAnalysis


def _fmt_um(val: float) -> str:
    return "—" if math.isnan(val) else f"{val:.1f}"


def _fmt_mean_sd(mean: float, sd: float) -> str:
    if math.isnan(mean):
        return "—"
    if math.isnan(sd):
        return f"{mean:.1f} µm"
    return f"{mean:.1f} ± {sd:.1f} µm"


class _KpiCard(QFrame):
    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFrame")
        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(10, 6, 10, 6)
        vbox.setSpacing(2)

        self.lbl_title = QLabel(title)
        self.lbl_title.setObjectName("KpiTitle")
        self.lbl_value = QLabel("—")
        self.lbl_value.setObjectName("KpiValue")
        self.lbl_sub = QLabel("—")
        self.lbl_sub.setObjectName("MutedLabel")

        vbox.addWidget(self.lbl_title)
        vbox.addWidget(self.lbl_value)
        vbox.addWidget(self.lbl_sub)

    def set_metrics(self, value_text: str, sub_text: str) -> None:
        self.lbl_value.setText(value_text)
        self.lbl_sub.setText(sub_text)


class MetricsPanelWidget(QWidget):
    """Bottom quantitative readout panel with KPI cards, Sectors table, Custom ROIs table & exports."""

    roi_renamed = Signal(str, str)  # roi_id, new_name
    roi_deleted = Signal(str)  # roi_id
    roi_clicked = Signal(object)  # CustomROI
    export_csv_requested = Signal()
    export_xlsx_requested = Signal()
    export_annotated_png_requested = Signal()
    export_volume_images_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rois: list[CustomROI] = []
        self._populating_rois = False
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 4)
        root.setSpacing(6)

        # Row 1: KPI Cards + Export Action Buttons
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.kpi_volume = _KpiCard("Volume Summary")
        self.kpi_slice = _KpiCard("Active B-Scan")
        self.kpi_window = _KpiCard("Sliding Window")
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

        # Row 2: Tabbed Sectors & Custom ROIs Tables
        self.tables_tabs = QTabWidget()
        self.tables_tabs.setMinimumHeight(135)
        self.tables_tabs.setMaximumHeight(210)

        # Sectors table
        self.tbl_sectors = QTableWidget(0, 8)
        self.tbl_sectors.setHorizontalHeaderLabels(
            ["Sector", "X (px)", "Span (%)", "Mean (µm)", "SD (µm)", "Median (µm)", "Min–Max (µm)", "Valid %"]
        )
        self.tbl_sectors.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_sectors.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_sectors.setAlternatingRowColors(True)
        self.tbl_sectors.verticalHeader().setVisible(False)
        self.tbl_sectors.verticalHeader().setDefaultSectionSize(22)
        shdr = self.tbl_sectors.horizontalHeader()
        for col in range(8):
            shdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.tables_tabs.addTab(self.tbl_sectors, "Sectors (Active Slice)")

        # Custom ROIs table (single logical row per single-slice, range, or volumetric ROI)
        self.tbl_rois = QTableWidget(0, 8)
        self.tbl_rois.setHorizontalHeaderLabels(
            [
                "Scope",
                "ROI Name (double-click to edit)",
                "X Range (px / %)",
                "Mean ± SD",
                "Median (µm)",
                "Min–Max (µm)",
                "Slices",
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
        self.tbl_rois.itemChanged.connect(self._on_roi_item_changed)
        self.tbl_rois.cellClicked.connect(self._on_roi_cell_clicked)
        self.tables_tabs.addTab(self.tbl_rois, "Custom ROIs (0)")

        root.addWidget(self.tables_tabs)

    def set_export_enabled(self, enabled: bool) -> None:
        for btn in (
            self.btn_export_csv,
            self.btn_export_xlsx,
            self.btn_export_plot,
            self.btn_export_imgs,
        ):
            btn.setEnabled(enabled)

    def update_analysis(self, analysis: VolumeAnalysis | None, slice_idx: int) -> None:
        if analysis is None or not analysis.slices:
            self.set_export_enabled(False)
            self.kpi_volume.set_metrics("—", "No volume loaded")
            self.kpi_slice.set_metrics("—", "—")
            self.kpi_window.set_metrics("—", "—")
            self.tbl_sectors.setRowCount(0)
            self._populate_rois([], num_slices=0)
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

        sl: SliceAnalysis = analysis.slices[max(0, min(len(analysis.slices) - 1, slice_idx))]
        g = sl.global_stats
        self.kpi_slice.set_metrics(
            _fmt_mean_sd(g.mean_um, g.sd_um),
            f"Med: {_fmt_um(g.median_um)} µm · Min–Max: {_fmt_um(g.min_um)}–{_fmt_um(g.max_um)} · {g.valid_pct:.0f}%",
        )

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

        self._populate_rois(analysis.custom_rois, num_slices=len(analysis.slices))

    def update_window_stats(self, stats: RegionStats) -> None:
        self.kpi_window.set_metrics(
            _fmt_mean_sd(stats.mean_um, stats.sd_um),
            f"Med: {_fmt_um(stats.median_um)} µm · {stats.x_start_pct:.0f}–{stats.x_end_pct:.0f}% ({stats.valid_pct:.0f}% valid)",
        )

    def _populate_rois(self, rois: list[CustomROI], num_slices: int = 0) -> None:
        self._rois = list(rois)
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

                del_btn = QPushButton("Remove")
                del_btn.clicked.connect(lambda _checked=False, rid=roi.roi_id: self.roi_deleted.emit(rid))
                self.tbl_rois.setCellWidget(r, 7, del_btn)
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
        if col == 7 or not (0 <= row < len(self._rois)):
            return
        self.roi_clicked.emit(self._rois[row])
