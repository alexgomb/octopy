"""Interactive PyQtGraph OCT B-scan viewer with dual sliders, sectors, ROIs, and synced thickness profile."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from octopy.core.analysis import compute_region_stats
from octopy.core.exporters import normalize_slice_uint8
from octopy.core.models import (
    CustomROI,
    OCTSeriesData,
    RegionStats,
    SliceAnalysis,
    VolumeAnalysis,
)
from octopy.ui.themes import ThemePalette, get_palette

# Configure row-major images so standard (H, W) NumPy arrays map cleanly without transposing.
pg.setConfigOptions(antialias=True, imageAxisOrder="row-major")


class _SliceWheelPlotWidget(pg.PlotWidget):
    """PlotWidget where plain mouse wheel steps slices and Ctrl+Wheel zooms."""

    slice_step_requested = Signal(int)

    def wheelEvent(self, ev) -> None:  # noqa: N802
        if ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(ev)
        else:
            delta = ev.angleDelta().y()
            if delta > 0:
                self.slice_step_requested.emit(-1)
            elif delta < 0:
                self.slice_step_requested.emit(1)
            ev.accept()


class OCTViewerWidget(QWidget):
    """Central visualization canvas: B-scan + ILM/BM + N sectors + sliding window + X-linked profile + Fundus."""

    slice_changed = Signal(int)
    window_changed = Signal(object)  # RegionStats
    pin_roi_requested = Signal(int, int, int)  # slice_idx, x_start_px, x_end_px

    def __init__(self, theme: str = "light", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._palette: ThemePalette = get_palette(theme)
        self._series: OCTSeriesData | None = None
        self._analysis: VolumeAnalysis | None = None
        self._slice_idx: int = 0
        self._width_px: int = 0
        self._height_px: int = 0

        # Overlay flags
        self._show_contours = True
        self._show_sectors = True
        self._show_window = True
        self._show_fundus = True
        self._anatomical_scale = False
        self._window_width_pct = 15
        self._syncing_window = False

        # Dynamic plot overlays kept for clean teardown
        self._sector_items: list = []
        self._sector_labels: list = []
        self._profile_sector_items: list = []
        self._roi_items: list = []

        self._build_ui()
        self.apply_theme(theme)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        # Left column: B-scan stacked directly over X-linked Thickness Profile (exact horizontal alignment)
        self.bscan_plot = _SliceWheelPlotWidget()
        self.bscan_plot.setMenuEnabled(False)
        self.bscan_plot.invertY(True)
        self.bscan_plot.setLabel("left", "Axial Depth (px)")
        self.bscan_plot.setLabel("bottom", "Horizontal Position (px)")
        self.bscan_plot.getAxis("left").enableAutoSIPrefix(False)
        self.bscan_plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.bscan_plot.getAxis("left").setWidth(52)
        self.bscan_plot.showGrid(x=False, y=False)
        self.bscan_plot.slice_step_requested.connect(self.step_slice)

        self.bscan_image = pg.ImageItem()
        self.bscan_plot.addItem(self.bscan_image)

        self.ilm_curve = pg.PlotCurveItem(connect="finite")
        self.bm_curve = pg.PlotCurveItem(connect="finite")
        self.ilm_curve.setZValue(20)
        self.bm_curve.setZValue(20)
        self.bscan_plot.addItem(self.ilm_curve)
        self.bscan_plot.addItem(self.bm_curve)

        # Draggable horizontal sliding window on B-scan
        self.bscan_window = pg.LinearRegionItem(values=(0, 50), orientation="vertical", movable=True)
        self.bscan_window.setZValue(30)
        self.bscan_window.sigRegionChanged.connect(self._on_bscan_window_dragged)
        self.bscan_plot.addItem(self.bscan_window)

        # Bottom X-Linked Retinal Thickness Profile Plot (exact same X width & left axis width as B-scan)
        self.profile_plot = pg.PlotWidget()
        self.profile_plot.setMenuEnabled(False)
        self.profile_plot.setMaximumHeight(195)
        self.profile_plot.setMinimumHeight(125)
        self.profile_plot.setLabel("left", "Thickness (µm)")
        self.profile_plot.setLabel("bottom", "Horizontal Position — synced with B-Scan (px)")
        self.profile_plot.getAxis("left").enableAutoSIPrefix(False)
        self.profile_plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.profile_plot.getAxis("left").setWidth(52)
        self.profile_plot.showGrid(x=True, y=True, alpha=0.25)
        self.profile_plot.setXLink(self.bscan_plot)

        self.profile_curve = pg.PlotCurveItem(connect="finite")
        self.profile_curve.setZValue(20)
        self.profile_plot.addItem(self.profile_curve)

        self.mean_ref_line = pg.InfiniteLine(angle=0, movable=False)
        self.mean_ref_line.setZValue(15)
        self.profile_plot.addItem(self.mean_ref_line)

        self.profile_window = pg.LinearRegionItem(values=(0, 50), orientation="vertical", movable=True)
        self.profile_window.setZValue(25)
        self.profile_window.sigRegionChanged.connect(self._on_profile_window_dragged)
        self.profile_plot.addItem(self.profile_window)

        # Stack B-scan + Profile vertically so their X axes align 1:1
        self.vert_splitter = QSplitter(Qt.Orientation.Vertical)
        self.vert_splitter.addWidget(self.bscan_plot)
        self.vert_splitter.addWidget(self.profile_plot)
        self.vert_splitter.setStretchFactor(0, 3)
        self.vert_splitter.setStretchFactor(1, 1)

        # Optional side Fundus (SLO) preview positioned to the right of the aligned B-scan+Profile column
        self.fundus_frame = QFrame()
        self.fundus_frame.setObjectName("CardFrame")
        self.fundus_frame.setMinimumWidth(190)
        self.fundus_frame.setMaximumWidth(275)
        f_layout = QVBoxLayout(self.fundus_frame)
        f_layout.setContentsMargins(6, 6, 6, 6)
        f_layout.setSpacing(4)
        lbl_f = QLabel("Fundus (SLO)")
        lbl_f.setObjectName("SectionHeading")
        lbl_f.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f_layout.addWidget(lbl_f)

        self.fundus_plot = pg.PlotWidget()
        self.fundus_plot.setMenuEnabled(False)
        self.fundus_plot.invertY(True)
        self.fundus_plot.setAspectLocked(True)
        self.fundus_plot.hideAxis("left")
        self.fundus_plot.hideAxis("bottom")
        self.fundus_image = pg.ImageItem()
        self.fundus_plot.addItem(self.fundus_image)
        f_layout.addWidget(self.fundus_plot, stretch=1)
        self.fundus_frame.setVisible(False)

        self.top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.top_splitter.addWidget(self.vert_splitter)
        self.top_splitter.addWidget(self.fundus_frame)
        self.top_splitter.setStretchFactor(0, 4)
        self.top_splitter.setStretchFactor(1, 1)

        # Dual-Slider Control Bar
        ctrl_frame = QFrame()
        ctrl_frame.setObjectName("CardFrame")
        ctrl_vbox = QVBoxLayout(ctrl_frame)
        ctrl_vbox.setContentsMargins(10, 6, 10, 6)
        ctrl_vbox.setSpacing(5)

        # Row 1: Volume Slice Slider
        slice_row = QHBoxLayout()
        slice_row.setSpacing(8)
        slice_row.addWidget(QLabel("Slice:"))

        self.btn_prev_slice = QPushButton("◀")
        self.btn_prev_slice.setFixedWidth(30)
        self.btn_prev_slice.clicked.connect(lambda: self.step_slice(-1))
        slice_row.addWidget(self.btn_prev_slice)

        self.slider_slice = QSlider(Qt.Orientation.Horizontal)
        self.slider_slice.setRange(0, 0)
        self.slider_slice.setEnabled(False)
        self.slider_slice.valueChanged.connect(self._on_slice_slider_changed)
        slice_row.addWidget(self.slider_slice, stretch=1)

        self.btn_next_slice = QPushButton("▶")
        self.btn_next_slice.setFixedWidth(30)
        self.btn_next_slice.clicked.connect(lambda: self.step_slice(1))
        slice_row.addWidget(self.btn_next_slice)

        self.lbl_slice_counter = QLabel("0 / 0")
        self.lbl_slice_counter.setMinimumWidth(68)
        self.lbl_slice_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        slice_row.addWidget(self.lbl_slice_counter)

        self.lbl_quality_pill = QLabel("NO DATA")
        self.lbl_quality_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_quality_pill.setMinimumWidth(104)
        slice_row.addWidget(self.lbl_quality_pill)
        ctrl_vbox.addLayout(slice_row)

        # Row 2: Horizontal Window Slider along the active B-scan
        win_row = QHBoxLayout()
        win_row.setSpacing(8)
        win_row.addWidget(QLabel("Window X:"))

        self.slider_window = QSlider(Qt.Orientation.Horizontal)
        self.slider_window.setRange(0, 1000)
        self.slider_window.setValue(425)
        self.slider_window.setEnabled(False)
        self.slider_window.valueChanged.connect(self._on_window_slider_changed)
        win_row.addWidget(self.slider_window, stretch=1)

        self.lbl_window_pos = QLabel("X: —")
        self.lbl_window_pos.setObjectName("MutedLabel")
        self.lbl_window_pos.setMinimumWidth(145)
        win_row.addWidget(self.lbl_window_pos)

        self.btn_pin_roi = QPushButton("Pin ROI (R)")
        self.btn_pin_roi.setObjectName("AccentButton")
        self.btn_pin_roi.setEnabled(False)
        self.btn_pin_roi.setToolTip("Save current horizontal window as a named custom ROI on this slice")
        self.btn_pin_roi.clicked.connect(self.pin_current_window_as_roi)
        win_row.addWidget(self.btn_pin_roi)

        self.btn_reset_view = QPushButton("Reset View")
        self.btn_reset_view.setToolTip("Reset zoom and pan (Shortcut: 0)")
        self.btn_reset_view.clicked.connect(self.reset_view)
        win_row.addWidget(self.btn_reset_view)
        ctrl_vbox.addLayout(win_row)

        root.addWidget(self.top_splitter, stretch=1)
        root.addWidget(ctrl_frame)

    # ------------------------------------------------------------------
    # Theme Styling
    # ------------------------------------------------------------------

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        p = get_palette(theme)
        self._palette = p

        self.bscan_plot.setBackground(p.bscan_bg)
        self.fundus_plot.setBackground(p.bscan_bg)
        self.profile_plot.setBackground(p.plot_bg)

        for plot, axis_color in (
            (self.bscan_plot, "#94A3B8"),
            (self.profile_plot, p.axis),
        ):
            for side in ("left", "bottom"):
                ax = plot.getAxis(side)
                ax.setPen(pg.mkPen(axis_color))
                ax.setTextPen(pg.mkPen(axis_color))

        self.ilm_curve.setPen(pg.mkPen(p.ilm_color, width=2.2))
        self.bm_curve.setPen(pg.mkPen(p.bm_color, width=2.2))
        self.profile_curve.setPen(pg.mkPen(p.profile_line, width=2.2))
        self.mean_ref_line.setPen(
            pg.mkPen(p.mean_line, width=1.4, style=Qt.PenStyle.DashLine)
        )

        for win in (self.bscan_window, self.profile_window):
            win.setBrush(pg.mkBrush(*p.window_fill))
            win.setHoverBrush(pg.mkBrush(p.window_fill[0], p.window_fill[1], p.window_fill[2], 80))
            for line in win.lines:
                line.setPen(pg.mkPen(p.window_border, width=2.0))

        self._redraw_current_slice()

    # ------------------------------------------------------------------
    # Public Data & Settings API
    # ------------------------------------------------------------------

    def set_data(
        self,
        series: OCTSeriesData | None,
        analysis: VolumeAnalysis | None,
        slice_idx: int | None = None,
    ) -> None:
        is_new_series = series is not self._series
        self._series = series
        self._analysis = analysis

        if series is None or analysis is None or series.num_slices == 0:
            self._width_px = 0
            self._height_px = 0
            self.bscan_image.clear()
            self.ilm_curve.setData([], [])
            self.bm_curve.setData([], [])
            self.profile_curve.setData([], [])
            self.fundus_frame.setVisible(False)
            self.slider_slice.setEnabled(False)
            self.slider_window.setEnabled(False)
            self.btn_pin_roi.setEnabled(False)
            self.lbl_slice_counter.setText("0 / 0")
            self._set_quality_badge("UNSEGMENTED", "No series loaded")
            return

        n = series.num_slices
        if slice_idx is not None:
            self._slice_idx = max(0, min(n - 1, slice_idx))
        elif is_new_series:
            self._slice_idx = n // 2
        else:
            self._slice_idx = max(0, min(n - 1, self._slice_idx))

        self.slider_slice.blockSignals(True)
        self.slider_slice.setRange(0, max(0, n - 1))
        self.slider_slice.setValue(self._slice_idx)
        self.slider_slice.setEnabled(n > 1)
        self.slider_slice.blockSignals(False)

        self.slider_window.setEnabled(True)
        self.btn_pin_roi.setEnabled(True)

        # Update Fundus panel
        if series.fundus_image is not None and self._show_fundus:
            f_u8 = normalize_slice_uint8(series.fundus_image)
            self.fundus_image.setImage(f_u8, autoLevels=True)
            self.fundus_plot.autoRange()
            self.fundus_frame.setVisible(True)
        else:
            self.fundus_frame.setVisible(False)

        self._height_px, self._width_px = series.slices[self._slice_idx].shape[:2]
        if is_new_series:
            self._reset_window_to_center()

        self._redraw_current_slice(auto_range=is_new_series)
        self.slice_changed.emit(self._slice_idx)

    def set_display_options(
        self,
        *,
        show_contours: bool,
        show_sectors: bool,
        show_window: bool,
        show_fundus: bool,
        anatomical_scale: bool,
        window_width_pct: int,
    ) -> None:
        width_changed = window_width_pct != self._window_width_pct
        scale_changed = anatomical_scale != self._anatomical_scale
        self._show_contours = show_contours
        self._show_sectors = show_sectors
        self._show_window = show_window
        self._show_fundus = show_fundus
        self._anatomical_scale = anatomical_scale
        self._window_width_pct = max(5, min(50, int(window_width_pct)))

        if self._series is not None:
            self.fundus_frame.setVisible(show_fundus and self._series.fundus_image is not None)

        if width_changed and self._width_px > 0:
            self._apply_window_width_keeping_center()

        self._redraw_current_slice(auto_range=scale_changed)

    def set_slice(self, slice_idx: int) -> None:
        if self._series is None:
            return
        clamped = max(0, min(self._series.num_slices - 1, int(slice_idx)))
        if clamped == self._slice_idx:
            return
        self._slice_idx = clamped
        self.slider_slice.blockSignals(True)
        self.slider_slice.setValue(clamped)
        self.slider_slice.blockSignals(False)
        self._redraw_current_slice()
        self.slice_changed.emit(clamped)

    def step_slice(self, delta: int) -> None:
        if self._series is not None:
            self.set_slice(self._slice_idx + delta)

    def jump_to_roi(self, roi: CustomROI) -> None:
        """Jump to a custom ROI's slice and align the sliding window to its horizontal span."""
        if self._series is None:
            return
        self.set_slice(roi.slice_idx)
        self._set_window_bounds(roi.x_start_px, roi.x_end_px)

    @property
    def current_slice_index(self) -> int:
        return self._slice_idx

    def current_window_bounds(self) -> tuple[int, int]:
        lo, hi = self.bscan_window.getRegion()
        if self._width_px <= 0:
            return 0, 0
        xs = max(0, min(self._width_px - 1, int(round(min(lo, hi)))))
        xe = max(xs + 1, min(self._width_px, int(round(max(lo, hi)))))
        return xs, xe

    def pin_current_window_as_roi(self) -> None:
        if self._series is None or self._width_px <= 0:
            return
        xs, xe = self.current_window_bounds()
        self.pin_roi_requested.emit(self._slice_idx, xs, xe)

    def reset_view(self) -> None:
        if self._series is None or self._width_px <= 0:
            return
        self._apply_aspect_mode()
        self.bscan_plot.setXRange(0, self._width_px, padding=0.01)
        self.bscan_plot.setYRange(0, self._height_px, padding=0.02)
        self._autorange_profile_y()

    def export_annotated_png(self, output_path: str | Path) -> Path:
        """Render the complete viewer widget (B-scan, overlays, sliders, profile) to a crisp PNG."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        pixmap = self.vert_splitter.grab()
        pixmap.save(str(target), "PNG")
        return target

    # ------------------------------------------------------------------
    # Internal Drawing & Synchronization
    # ------------------------------------------------------------------

    def _apply_aspect_mode(self) -> None:
        if self._series is not None and self._anatomical_scale:
            ps = self._series.pixel_spacing
            if ps and len(ps) >= 2 and ps[0] > 0 and ps[1] > 0:
                # PyQtGraph ratio = y_unit / x_unit -> stretching X by spacing_x / spacing_z
                self.bscan_plot.setAspectLocked(True, ratio=ps[1] / ps[0])
                return
        self.bscan_plot.setAspectLocked(False)

    def _clear_dynamic_overlays(self) -> None:
        for item in self._sector_items:
            self.bscan_plot.removeItem(item)
        for item in self._sector_labels:
            self.bscan_plot.removeItem(item)
        for item in self._profile_sector_items:
            self.profile_plot.removeItem(item)
        for item in self._roi_items:
            self.bscan_plot.removeItem(item)
        self._sector_items.clear()
        self._sector_labels.clear()
        self._profile_sector_items.clear()
        self._roi_items.clear()

    def _redraw_current_slice(self, auto_range: bool = False) -> None:
        self._clear_dynamic_overlays()
        if self._series is None or self._analysis is None:
            return

        s_idx = self._slice_idx
        img_raw = self._series.slices[s_idx]
        self._height_px, self._width_px = img_raw.shape[:2]
        img_u8 = normalize_slice_uint8(img_raw)
        self.bscan_image.setImage(img_u8, autoLevels=False, levels=(0, 255))

        self.lbl_slice_counter.setText(f"{s_idx + 1} / {self._series.num_slices}")
        self.btn_prev_slice.setEnabled(s_idx > 0)
        self.btn_next_slice.setEnabled(s_idx < self._series.num_slices - 1)

        sl_analysis: SliceAnalysis = self._analysis.slices[s_idx]
        self._set_quality_badge(sl_analysis.quality_flag, sl_analysis.quality_reason)

        # Contours (ILM & BM)
        ilm = self._series.contours.ilm[s_idx] if s_idx < len(self._series.contours.ilm) else None
        bm = self._series.contours.bm[s_idx] if s_idx < len(self._series.contours.bm) else None
        if self._show_contours and ilm is not None:
            self.ilm_curve.setData(np.arange(len(ilm), dtype=np.float64), ilm)
            self.ilm_curve.setVisible(True)
        else:
            self.ilm_curve.setData([], [])
            self.ilm_curve.setVisible(False)

        if self._show_contours and bm is not None:
            self.bm_curve.setData(np.arange(len(bm), dtype=np.float64), bm)
            self.bm_curve.setVisible(True)
        else:
            self.bm_curve.setData([], [])
            self.bm_curve.setVisible(False)

        # Sectors Overlay on both B-scan and Thickness Profile
        p = self._palette
        if self._show_sectors and sl_analysis.sectors:
            label_font = QFont()
            label_font.setPointSize(8)
            label_font.setBold(True)
            for idx, sec in enumerate(sl_analysis.sectors):
                rgba = p.sector_fills[idx % len(p.sector_fills)]
                band = pg.LinearRegionItem(
                    values=(sec.x_start_px, sec.x_end_px),
                    orientation="vertical",
                    movable=False,
                    brush=pg.mkBrush(*rgba),
                    pen=pg.mkPen(rgba[0], rgba[1], rgba[2], 120, width=1),
                )
                band.setZValue(5)
                self.bscan_plot.addItem(band)
                self._sector_items.append(band)

                p_band = pg.LinearRegionItem(
                    values=(sec.x_start_px, sec.x_end_px),
                    orientation="vertical",
                    movable=False,
                    brush=pg.mkBrush(*rgba),
                    pen=pg.mkPen(rgba[0], rgba[1], rgba[2], 80, width=1),
                )
                p_band.setZValue(2)
                self.profile_plot.addItem(p_band)
                self._profile_sector_items.append(p_band)

                val_str = "—" if math.isnan(sec.mean_um) else f"{sec.mean_um:.0f} µm"
                txt = pg.TextItem(
                    text=f"S{idx + 1}: {val_str}",
                    color=p.sector_text,
                    fill=pg.mkBrush(*p.sector_label_bg),
                    anchor=(0.5, 0.0),
                )
                txt.setFont(label_font)
                txt.setPos((sec.x_start_px + sec.x_end_px) / 2.0, 6.0)
                txt.setZValue(35)
                self.bscan_plot.addItem(txt)
                self._sector_labels.append(txt)

        # Pinned Custom ROIs on the active slice
        for roi in self._analysis.custom_rois:
            if roi.slice_idx != s_idx:
                continue
            r_band = pg.LinearRegionItem(
                values=(roi.x_start_px, roi.x_end_px),
                orientation="vertical",
                movable=False,
                brush=pg.mkBrush(*p.roi_fill),
                pen=pg.mkPen(p.roi_border, width=1.6, style=Qt.PenStyle.DashLine),
            )
            r_band.setZValue(18)
            self.bscan_plot.addItem(r_band)
            self._roi_items.append(r_band)

            val_s = (
                f"{roi.stats.mean_um:.0f} µm"
                if roi.stats and not math.isnan(roi.stats.mean_um)
                else "—"
            )
            r_lbl = pg.TextItem(
                text=f"{roi.name}: {val_s}",
                color="#FEF3C7",
                fill=pg.mkBrush(180, 83, 9, 210),
                anchor=(0.5, 1.0),
            )
            r_lbl.setPos((roi.x_start_px + roi.x_end_px) / 2.0, self._height_px - 8.0)
            r_lbl.setZValue(36)
            self.bscan_plot.addItem(r_lbl)
            self._roi_items.append(r_lbl)

        # Sliding Window Bounds & Visibility
        self.bscan_window.setBounds((0, self._width_px))
        self.profile_window.setBounds((0, self._width_px))
        self.bscan_window.setVisible(self._show_window)
        self.profile_window.setVisible(self._show_window)

        # Thickness Profile Curve
        xs_arr = np.arange(self._width_px, dtype=np.float64)
        self.profile_curve.setData(xs_arr, sl_analysis.thickness_um)
        mean_val = sl_analysis.global_stats.mean_um
        if not math.isnan(mean_val):
            self.mean_ref_line.setValue(mean_val)
            self.mean_ref_line.setVisible(True)
        else:
            self.mean_ref_line.setVisible(False)

        self._autorange_profile_y()
        self._apply_aspect_mode()
        if auto_range:
            self.bscan_plot.setXRange(0, self._width_px, padding=0.01)
            self.bscan_plot.setYRange(0, self._height_px, padding=0.02)

        self._emit_window_stats()

    def _autorange_profile_y(self) -> None:
        if self._analysis is None or not (0 <= self._slice_idx < len(self._analysis.slices)):
            return
        prof = self._analysis.slices[self._slice_idx].thickness_um
        valid = prof[~np.isnan(prof)]
        if valid.size > 0:
            lo = max(0.0, float(np.min(valid)) - 20.0)
            hi = max(lo + 40.0, float(np.max(valid)) + 25.0)
            self.profile_plot.setYRange(lo, hi, padding=0.05)
        else:
            self.profile_plot.setYRange(0.0, 350.0, padding=0.05)

    def _set_quality_badge(self, flag: str, reason: str) -> None:
        p = self._palette
        if flag == "OK":
            bg, fg, label = p.ok_bg, p.ok_fg, "OK"
        elif flag == "UNSEGMENTED":
            bg, fg, label = p.muted_bg, p.muted_fg, "UNSEGMENTED"
        else:
            bg, fg, label = p.warn_bg, p.warn_fg, f"⚠ {flag.replace('_', ' ')}"
        self.lbl_quality_pill.setText(label)
        self.lbl_quality_pill.setToolTip(reason)
        self.lbl_quality_pill.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border-radius: 10px; "
            f"padding: 2px 10px; font-size: 10px; font-weight: 700;"
        )

    def _reset_window_to_center(self) -> None:
        if self._width_px <= 0:
            return
        win_w = max(8, int(round(self._width_px * self._window_width_pct / 100.0)))
        start = max(0, (self._width_px - win_w) // 2)
        self._set_window_bounds(start, start + win_w)

    def _apply_window_width_keeping_center(self) -> None:
        if self._width_px <= 0:
            return
        xs, xe = self.current_window_bounds()
        center = (xs + xe) / 2.0
        win_w = max(8, int(round(self._width_px * self._window_width_pct / 100.0)))
        new_start = int(round(center - win_w / 2.0))
        new_start = max(0, min(self._width_px - win_w, new_start))
        self._set_window_bounds(new_start, new_start + win_w)

    def _set_window_bounds(self, xs: int, xe: int) -> None:
        if self._width_px <= 0:
            return
        xs = max(0, min(self._width_px - 2, int(xs)))
        xe = max(xs + 2, min(self._width_px, int(xe)))
        self._syncing_window = True
        try:
            self.bscan_window.setRegion((xs, xe))
            self.profile_window.setRegion((xs, xe))
            span = xe - xs
            avail = max(1, self._width_px - span)
            slider_val = int(round(1000.0 * xs / avail))
            self.slider_window.blockSignals(True)
            self.slider_window.setValue(max(0, min(1000, slider_val)))
            self.slider_window.blockSignals(False)
        finally:
            self._syncing_window = False
        self._emit_window_stats()

    def _on_slice_slider_changed(self, value: int) -> None:
        self.set_slice(value)

    def _on_window_slider_changed(self, slider_val: int) -> None:
        if self._syncing_window or self._width_px <= 0:
            return
        xs_cur, xe_cur = self.current_window_bounds()
        span = max(8, xe_cur - xs_cur)
        if span >= self._width_px:
            span = max(8, int(round(self._width_px * self._window_width_pct / 100.0)))
        avail = max(1, self._width_px - span)
        new_start = int(round((slider_val / 1000.0) * avail))
        self._set_window_bounds(new_start, new_start + span)

    def _on_bscan_window_dragged(self) -> None:
        if self._syncing_window or self._width_px <= 0:
            return
        xs, xe = self.current_window_bounds()
        self._set_window_bounds(xs, xe)

    def _on_profile_window_dragged(self) -> None:
        if self._syncing_window or self._width_px <= 0:
            return
        lo, hi = self.profile_window.getRegion()
        self._set_window_bounds(int(round(min(lo, hi))), int(round(max(lo, hi))))

    def _emit_window_stats(self) -> None:
        if self._analysis is None or self._width_px <= 0:
            self.lbl_window_pos.setText("X: —")
            return
        xs, xe = self.current_window_bounds()
        sl = self._analysis.slices[self._slice_idx]
        stats: RegionStats = compute_region_stats(sl.thickness_um, xs, xe, label="Sliding Window")
        self.lbl_window_pos.setText(
            f"X: {stats.x_start_px}–{stats.x_end_px} px ({stats.x_start_pct:.0f}–{stats.x_end_pct:.0f}%)"
        )
        self.window_changed.emit(stats)
