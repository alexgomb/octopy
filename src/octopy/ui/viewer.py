"""Interactive PyQtGraph OCT B-scan viewer with dual sliders, sectors, volumetric ROIs, manual ILM/BM editor & interactive SLO."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from octopy.core.analysis import compute_region_stats
from octopy.core.contour_edit import (
    ContourEditCommand,
    ContourUndoStack,
    apply_smooth_brush,
    evaluate_pchip_spline,
    sample_control_points,
)
from octopy.core.exporters import normalize_slice_uint8
from octopy.core.fundus_geometry import (
    Segment2D,
    compute_volume_slo_segments,
    find_nearest_slice_on_slo,
    project_interval_on_segment,
)
from octopy.core.models import (
    CustomROI,
    OCTSeriesData,
    RegionStats,
    SelectedMeasurement,
    SliceAnalysis,
    VolumeAnalysis,
)
from octopy.ui.themes import ThemePalette, get_palette

# Configure row-major images so standard (H, W) NumPy arrays map cleanly without transposing.
pg.setConfigOptions(antialias=True, imageAxisOrder="row-major")


class _InteractiveBScanPlotWidget(pg.PlotWidget):
    """PlotWidget with slice-stepping wheel and optional left-drag contour editing capture."""

    slice_step_requested = Signal(int)
    edit_mouse_pressed = Signal(float, float, int)  # x_px, y_px, qt_mouse_button_value
    edit_mouse_moved = Signal(float, float)
    edit_mouse_released = Signal(float, float)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._edit_mode = False
        self._dragging = False

    def set_edit_mode(self, enabled: bool) -> None:
        self._edit_mode = bool(enabled)
        self._dragging = False
        # Keep right-button zoom/pan disabled on left drag during contour editing
        self.plotItem.vb.setMouseEnabled(x=not self._edit_mode, y=not self._edit_mode)
        self.setCursor(
            Qt.CursorShape.CrossCursor if self._edit_mode else Qt.CursorShape.ArrowCursor
        )

    def _event_to_view_xy(self, ev) -> tuple[float, float] | None:
        pos = ev.position() if hasattr(ev, "position") else ev.pos()
        scene_pt = self.mapToScene(int(round(pos.x())), int(round(pos.y())))
        if not self.plotItem.vb.sceneBoundingRect().contains(scene_pt):
            return None
        view_pt = self.plotItem.vb.mapSceneToView(scene_pt)
        return float(view_pt.x()), float(view_pt.y())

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

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if self._edit_mode and ev.button() in (
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.RightButton,
        ):
            xy = self._event_to_view_xy(ev)
            if xy is not None:
                self._dragging = ev.button() == Qt.MouseButton.LeftButton
                btn_val = 1 if ev.button() == Qt.MouseButton.LeftButton else 2
                self.edit_mouse_pressed.emit(xy[0], xy[1], btn_val)
                ev.accept()
                return
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if self._edit_mode and self._dragging:
            xy = self._event_to_view_xy(ev)
            if xy is not None:
                self.edit_mouse_moved.emit(xy[0], xy[1])
                ev.accept()
                return
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if self._edit_mode and self._dragging and ev.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            xy = self._event_to_view_xy(ev)
            if xy is not None:
                self.edit_mouse_released.emit(xy[0], xy[1])
            else:
                self.edit_mouse_released.emit(float("nan"), float("nan"))
            ev.accept()
            return
        super().mouseReleaseEvent(ev)


class OCTViewerWidget(QWidget):
    """Central visualization canvas: B-scan + ILM/BM editor + sectors + volumetric ROIs + profile + interactive Fundus."""

    slice_changed = Signal(int)
    window_changed = Signal(object)  # RegionStats
    pin_roi_requested = Signal(str, int, int, int, int)  # scope, slice_start, slice_end, x_start, x_end
    contours_edited = Signal(int)  # slice_idx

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
        self._show_scan_lines = True
        self._anatomical_scale = False
        self._window_width_pct = 15
        self._syncing_window = False

        # Manual contour editing state (OFF by default)
        self._edit_mode = False
        self._edit_layer = "ilm"  # "ilm" | "bm"
        self._edit_tool = "brush"  # "brush" | "points"
        self._operator_id = ""
        self._undo_stack = ContourUndoStack(max_depth=100)
        self._brush_xs: list[float] = []
        self._brush_ys: list[float] = []
        self._control_points: list[tuple[float, float]] = []
        self._dragging_knot_idx: int | None = None
        self._knots_before_drag: np.ndarray | None = None

        # Precomputed Fundus (SLO) scan-line segments
        self._slo_segments: list[Segment2D | None] = []
        self._fundus_shape: tuple[int, int] = (0, 0)

        # Dynamic plot overlays kept for clean teardown
        self._sector_items: list = []
        self._sector_labels: list = []
        self._profile_sector_items: list = []
        self._roi_items: list = []
        self._selected_measurement: SelectedMeasurement | None = None
        self._selected_bscan_items: list = []
        self._selected_profile_items: list = []

        self._build_ui()
        self.apply_theme(theme)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(6)

        # Left column: B-scan stacked directly over X-linked Thickness Profile
        self.bscan_plot = _InteractiveBScanPlotWidget()
        self.bscan_plot.setMenuEnabled(False)
        self.bscan_plot.invertY(True)
        self.bscan_plot.setLabel("left", "Axial Depth (px)")
        self.bscan_plot.setLabel("bottom", "Horizontal Position (px)")
        self.bscan_plot.getAxis("left").enableAutoSIPrefix(False)
        self.bscan_plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.bscan_plot.getAxis("left").setWidth(52)
        self.bscan_plot.showGrid(x=False, y=False)
        self.bscan_plot.slice_step_requested.connect(self.step_slice)
        self.bscan_plot.edit_mouse_pressed.connect(self._on_edit_mouse_pressed)
        self.bscan_plot.edit_mouse_moved.connect(self._on_edit_mouse_moved)
        self.bscan_plot.edit_mouse_released.connect(self._on_edit_mouse_released)

        self.bscan_image = pg.ImageItem()
        self.bscan_plot.addItem(self.bscan_image)

        self.ilm_curve = pg.PlotCurveItem(connect="finite")
        self.bm_curve = pg.PlotCurveItem(connect="finite")
        self.ilm_curve.setZValue(20)
        self.bm_curve.setZValue(20)
        self.bscan_plot.addItem(self.ilm_curve)
        self.bscan_plot.addItem(self.bm_curve)

        # Live editing overlays (brush preview + draggable control points)
        self.edit_preview_curve = pg.PlotCurveItem(connect="finite")
        self.edit_preview_curve.setZValue(40)
        self.edit_preview_curve.setVisible(False)
        self.bscan_plot.addItem(self.edit_preview_curve)

        self.edit_knots_scatter = pg.ScatterPlotItem(size=10, pxMode=True)
        self.edit_knots_scatter.setZValue(45)
        self.edit_knots_scatter.setVisible(False)
        self.bscan_plot.addItem(self.edit_knots_scatter)

        # Draggable horizontal sliding window on B-scan
        self.bscan_window = pg.LinearRegionItem(values=(0, 50), orientation="vertical", movable=True)
        self.bscan_window.setZValue(30)
        self.bscan_window.sigRegionChanged.connect(self._on_bscan_window_dragged)
        self.bscan_plot.addItem(self.bscan_window)

        # Bottom X-Linked Retinal Thickness Profile Plot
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

        # Right side: Interactive Fundus (SLO) panel with scan lines & ROI projection
        self.fundus_frame = QFrame()
        self.fundus_frame.setObjectName("CardFrame")
        self.fundus_frame.setMinimumWidth(215)
        self.fundus_frame.setMaximumWidth(350)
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
        self.fundus_plot.setCursor(Qt.CursorShape.PointingHandCursor)

        self.fundus_image = pg.ImageItem()
        self.fundus_plot.addItem(self.fundus_image)

        # Interactive SLO scan-line & ROI overlay layers
        self.slo_all_lines = pg.PlotCurveItem(connect="pairs")
        self.slo_all_lines.setZValue(10)
        self.fundus_plot.addItem(self.slo_all_lines)

        self.slo_roi_lines = pg.PlotCurveItem(connect="pairs")
        self.slo_roi_lines.setZValue(15)
        self.fundus_plot.addItem(self.slo_roi_lines)

        self.slo_active_line = pg.PlotCurveItem()
        self.slo_active_line.setZValue(20)
        self.fundus_plot.addItem(self.slo_active_line)

        self.slo_active_start_dot = pg.ScatterPlotItem(size=7, pxMode=True)
        self.slo_active_start_dot.setZValue(22)
        self.fundus_plot.addItem(self.slo_active_start_dot)

        self.slo_window_line = pg.PlotCurveItem()
        self.slo_window_line.setZValue(25)
        self.fundus_plot.addItem(self.slo_window_line)

        self.slo_selected_lines = pg.PlotCurveItem(connect="pairs")
        self.slo_selected_lines.setZValue(28)
        self.fundus_plot.addItem(self.slo_selected_lines)

        self.fundus_plot.scene().sigMouseClicked.connect(self._on_fundus_clicked)
        f_layout.addWidget(self.fundus_plot, stretch=1)

        self.lbl_fundus_hint = QLabel("Click any scan line to jump")
        self.lbl_fundus_hint.setObjectName("MutedLabel")
        self.lbl_fundus_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f_layout.addWidget(self.lbl_fundus_hint)

        self.fundus_frame.setVisible(False)

        self.top_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.top_splitter.addWidget(self.vert_splitter)
        self.top_splitter.addWidget(self.fundus_frame)
        self.top_splitter.setStretchFactor(0, 4)
        self.top_splitter.setStretchFactor(1, 1)

        # Dual-Slider + ROI + Optional Contour Editing Control Bar
        ctrl_frame = QFrame()
        ctrl_frame.setObjectName("CardFrame")
        ctrl_vbox = QVBoxLayout(ctrl_frame)
        ctrl_vbox.setContentsMargins(10, 6, 10, 6)
        ctrl_vbox.setSpacing(5)

        # Row 1: Volume Slice Slider + Quality Pill + Optional Edit Mode Toggle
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
        self.lbl_slice_counter.setMinimumWidth(62)
        self.lbl_slice_counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        slice_row.addWidget(self.lbl_slice_counter)

        self.lbl_quality_pill = QLabel("NO DATA")
        self.lbl_quality_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_quality_pill.setMinimumWidth(98)
        slice_row.addWidget(self.lbl_quality_pill)

        self.btn_edit_mode = QPushButton("Edit ILM/BM")
        self.btn_edit_mode.setCheckable(True)
        self.btn_edit_mode.setEnabled(False)
        self.btn_edit_mode.setToolTip(
            "Optional manual segmentation adjustment (OFF by default; never modifies original .e2e/.sdb)"
        )
        self.btn_edit_mode.toggled.connect(self._on_edit_mode_toggled)
        slice_row.addWidget(self.btn_edit_mode)

        ctrl_vbox.addLayout(slice_row)

        # Row 1b (collapsible): Manual ILM/BM Contour Editing Bar (visible ONLY when Edit Mode is ON)
        self.edit_bar = QFrame()
        self.edit_bar.setObjectName("CardFrame")
        edit_row = QHBoxLayout(self.edit_bar)
        edit_row.setContentsMargins(8, 4, 8, 4)
        edit_row.setSpacing(6)

        edit_row.addWidget(QLabel("Layer:"))
        self.combo_edit_layer = QComboBox()
        self.combo_edit_layer.addItem("ILM (Upper)", "ilm")
        self.combo_edit_layer.addItem("BM (Lower)", "bm")
        self.combo_edit_layer.currentIndexChanged.connect(self._on_edit_layer_changed)
        edit_row.addWidget(self.combo_edit_layer)

        edit_row.addWidget(QLabel("Tool:"))
        self.combo_edit_tool = QComboBox()
        self.combo_edit_tool.addItem("Smooth Brush", "brush")
        self.combo_edit_tool.addItem("Control Points (Spline)", "points")
        self.combo_edit_tool.currentIndexChanged.connect(self._on_edit_tool_changed)
        edit_row.addWidget(self.combo_edit_tool)

        self.btn_undo = QPushButton("Undo")
        self.btn_undo.setToolTip("Undo last contour edit (Ctrl+Z)")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self.undo_contour_edit)
        edit_row.addWidget(self.btn_undo)

        self.btn_redo = QPushButton("Redo")
        self.btn_redo.setToolTip("Redo contour edit (Ctrl+Y)")
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self.redo_contour_edit)
        edit_row.addWidget(self.btn_redo)

        self.btn_restore_heyex = QPushButton("Restore HEYEX (Slice)")
        self.btn_restore_heyex.setToolTip(
            "Restore original read-only Heidelberg HEYEX ILM/BM segmentation on this slice"
        )
        self.btn_restore_heyex.clicked.connect(self.restore_current_slice_heyex)
        edit_row.addWidget(self.btn_restore_heyex)

        edit_row.addStretch(1)
        self.lbl_edit_hint = QLabel("Drag on B-scan to adjust · Read-only source")
        self.lbl_edit_hint.setObjectName("MutedLabel")
        edit_row.addWidget(self.lbl_edit_hint)

        self.lbl_provenance_pill = QLabel("HEYEX Original")
        self.lbl_provenance_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        edit_row.addWidget(self.lbl_provenance_pill)

        self.edit_bar.setVisible(False)
        ctrl_vbox.addWidget(self.edit_bar)

        # Row 2: Horizontal Window Slider + Volumetric/Range Pin ROI Selector
        win_row = QHBoxLayout()
        win_row.setSpacing(6)
        win_row.addWidget(QLabel("Window X:"))

        self.slider_window = QSlider(Qt.Orientation.Horizontal)
        self.slider_window.setRange(0, 1000)
        self.slider_window.setValue(425)
        self.slider_window.setEnabled(False)
        self.slider_window.valueChanged.connect(self._on_window_slider_changed)
        win_row.addWidget(self.slider_window, stretch=1)

        self.lbl_window_pos = QLabel("X: —")
        self.lbl_window_pos.setObjectName("MutedLabel")
        self.lbl_window_pos.setMinimumWidth(135)
        win_row.addWidget(self.lbl_window_pos)

        self.combo_pin_scope = QComboBox()
        self.combo_pin_scope.addItem("Active Slice", "slice")
        self.combo_pin_scope.addItem("All Slices (Volume)", "volume")
        self.combo_pin_scope.addItem("Slice Range...", "range")
        self.combo_pin_scope.setToolTip(
            "Choose whether Pin ROI applies to the active B-scan, all slices in the volume, or a slice range"
        )
        self.combo_pin_scope.setEnabled(False)
        self.combo_pin_scope.currentIndexChanged.connect(self._on_pin_scope_changed)
        win_row.addWidget(self.combo_pin_scope)

        self.lbl_roi_range = QLabel("Sl:")
        self.lbl_roi_range.setVisible(False)
        win_row.addWidget(self.lbl_roi_range)

        self.spin_roi_start = QSpinBox()
        self.spin_roi_start.setRange(1, 1)
        self.spin_roi_start.setFixedWidth(54)
        self.spin_roi_start.setVisible(False)
        win_row.addWidget(self.spin_roi_start)

        self.lbl_roi_dash = QLabel("–")
        self.lbl_roi_dash.setVisible(False)
        win_row.addWidget(self.lbl_roi_dash)

        self.spin_roi_end = QSpinBox()
        self.spin_roi_end.setRange(1, 1)
        self.spin_roi_end.setFixedWidth(54)
        self.spin_roi_end.setVisible(False)
        win_row.addWidget(self.spin_roi_end)

        self.btn_pin_roi = QPushButton("Pin ROI (R)")
        self.btn_pin_roi.setObjectName("AccentButton")
        self.btn_pin_roi.setEnabled(False)
        self.btn_pin_roi.setToolTip(
            "Pin current horizontal window as a named ROI on the selected slice scope (Shortcut: R)"
        )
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

        # SLO overlay pens
        self.slo_all_lines.setPen(pg.mkPen(34, 197, 94, 130, width=1.1))
        self.slo_roi_lines.setPen(pg.mkPen(245, 158, 11, 210, width=2.8))
        self.slo_active_line.setPen(pg.mkPen("#00E5FF", width=2.3))
        self.slo_active_start_dot.setBrush(pg.mkBrush("#00E5FF"))
        self.slo_active_start_dot.setPen(pg.mkPen("#0F172A", width=1.2))
        self.slo_window_line.setPen(pg.mkPen("#A855F7", width=4.2))
        self.slo_selected_lines.setPen(pg.mkPen(250, 204, 21, 185, width=2.4))

        self._update_edit_preview_style()
        self._redraw_current_slice()

    # ------------------------------------------------------------------
    # Public Data & Settings API
    # ------------------------------------------------------------------

    def set_operator_id(self, operator_id: str) -> None:
        self._operator_id = operator_id.strip()

    @property
    def is_edit_mode(self) -> bool:
        return self._edit_mode

    def set_edit_mode(self, enabled: bool) -> None:
        if self._series is None:
            enabled = False
        if self.btn_edit_mode.isChecked() != enabled:
            self.btn_edit_mode.setChecked(enabled)
        else:
            self._on_edit_mode_toggled(enabled)

    def set_edit_layer(self, layer: str) -> None:
        idx = self.combo_edit_layer.findData(layer)
        if idx >= 0:
            self.combo_edit_layer.setCurrentIndex(idx)

    def set_edit_tool(self, tool: str) -> None:
        idx = self.combo_edit_tool.findData(tool)
        if idx >= 0:
            self.combo_edit_tool.setCurrentIndex(idx)

    def set_data(
        self,
        series: OCTSeriesData | None,
        analysis: VolumeAnalysis | None,
        slice_idx: int | None = None,
    ) -> None:
        is_new_series = series is not self._series
        self._series = series
        self._analysis = analysis

        if is_new_series:
            self._undo_stack.clear()
            self._control_points.clear()
            self._dragging_knot_idx = None
            if self._edit_mode:
                self.btn_edit_mode.setChecked(False)

        if series is None or analysis is None or series.num_slices == 0:
            self._width_px = 0
            self._height_px = 0
            self._slo_segments = []
            self._fundus_shape = (0, 0)
            self.bscan_image.clear()
            self.ilm_curve.setData([], [])
            self.bm_curve.setData([], [])
            self.profile_curve.setData([], [])
            self.fundus_frame.setVisible(False)
            self.slider_slice.setEnabled(False)
            self.slider_window.setEnabled(False)
            self.btn_pin_roi.setEnabled(False)
            self.combo_pin_scope.setEnabled(False)
            self.btn_edit_mode.setEnabled(False)
            self.lbl_slice_counter.setText("0 / 0")
            self._set_quality_badge("UNSEGMENTED", "No series loaded")
            self._update_edit_buttons()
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

        # Configure range spinboxes cleanly on new series
        self.spin_roi_start.blockSignals(True)
        self.spin_roi_end.blockSignals(True)
        self.spin_roi_start.setRange(1, max(1, n))
        self.spin_roi_end.setRange(1, max(1, n))
        if is_new_series:
            self.spin_roi_start.setValue(1)
            self.spin_roi_end.setValue(max(1, n))
        self.spin_roi_start.blockSignals(False)
        self.spin_roi_end.blockSignals(False)

        self.slider_window.setEnabled(True)
        self.btn_pin_roi.setEnabled(True)
        self.combo_pin_scope.setEnabled(True)
        self.btn_edit_mode.setEnabled(True)

        # Update Fundus panel & precompute B-scan scan-line segments in SLO pixels
        if series.fundus_image is not None:
            f_u8 = normalize_slice_uint8(series.fundus_image)
            self._fundus_shape = (int(f_u8.shape[0]), int(f_u8.shape[1]))
            self._slo_segments = compute_volume_slo_segments(
                series.bscan_positions, self._fundus_shape
            )
            if is_new_series:
                self.fundus_image.setImage(f_u8, autoLevels=True)
                self.fundus_plot.autoRange()
            self.fundus_frame.setVisible(self._show_fundus)
        else:
            self._fundus_shape = (0, 0)
            self._slo_segments = []
            self.fundus_frame.setVisible(False)

        self._height_px, self._width_px = series.slices[self._slice_idx].shape[:2]
        if is_new_series:
            self._reset_window_to_center()

        if self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()

        self._redraw_current_slice(auto_range=is_new_series)
        self._update_edit_buttons()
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
        show_scan_lines: bool = True,
    ) -> None:
        width_changed = window_width_pct != self._window_width_pct
        scale_changed = anatomical_scale != self._anatomical_scale
        self._show_contours = show_contours
        self._show_sectors = show_sectors
        self._show_window = show_window
        self._show_fundus = show_fundus
        self._show_scan_lines = show_scan_lines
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
        if self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()
        self._redraw_current_slice()
        self._update_edit_buttons()
        self.slice_changed.emit(clamped)

    def step_slice(self, delta: int) -> None:
        if self._series is not None:
            self.set_slice(self._slice_idx + delta)

    def jump_to_roi(self, roi: CustomROI) -> None:
        """Jump to a custom ROI (staying on current slice if already covered) and align sliding window."""
        if self._series is None:
            return
        if not roi.covers_slice(self._slice_idx, self._series.num_slices):
            s0, _s1 = roi.effective_slice_range(self._series.num_slices)
            self.set_slice(s0)
        self._set_window_bounds(roi.x_start_px, roi.x_end_px)

    def set_selected_measurement(self, selected: SelectedMeasurement | None) -> None:
        """Set or clear the visually highlighted official Final Measurement in B-scan, profile, and SLO."""
        self._selected_measurement = selected
        self._redraw_current_slice()

    def focus_selected_measurement(self, selected: SelectedMeasurement | None) -> None:
        """Navigate directly to the exact slice and horizontal span of *selected* for visual audit."""
        if self._series is None or selected is None or self._series.num_slices <= 0:
            return
        n = self._series.num_slices
        st = selected.source_type
        if st in ("single_slice", "sector") and selected.slice_idx is not None:
            self.set_slice(max(0, min(n - 1, int(selected.slice_idx))))
            if (
                st == "sector"
                and selected.x_start_px is not None
                and selected.x_end_px is not None
                and selected.x_end_px > selected.x_start_px
            ):
                self._set_window_bounds(selected.x_start_px, selected.x_end_px)
        elif st == "custom_roi":
            roi = (
                next((r for r in self._analysis.custom_rois if r.roi_id == selected.roi_id), None)
                if self._analysis is not None
                else None
            )
            if roi is not None:
                s0, s1 = roi.effective_slice_range(n)
                target = s0 if (roi.scope == "slice" or s0 == s1) else (s0 + s1) // 2
                self.set_slice(target)
                self._set_window_bounds(roi.x_start_px, roi.x_end_px)
            elif selected.slice_idx is not None:
                self.set_slice(max(0, min(n - 1, int(selected.slice_idx))))
                if (
                    selected.x_start_px is not None
                    and selected.x_end_px is not None
                    and selected.x_end_px > selected.x_start_px
                ):
                    self._set_window_bounds(selected.x_start_px, selected.x_end_px)
        elif st == "volume_summary":
            if selected.slice_indices:
                mid_idx = selected.slice_indices[len(selected.slice_indices) // 2]
                self.set_slice(max(0, min(n - 1, int(mid_idx))))
            else:
                self.set_slice(n // 2)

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

    def get_active_pin_spec(self) -> tuple[str, int, int, int, int] | None:
        """Return ``(scope, slice_start, slice_end, x_start, x_end)`` for the current sliding window."""
        if self._series is None or self._width_px <= 0:
            return None
        xs, xe = self.current_window_bounds()
        scope = str(self.combo_pin_scope.currentData() or "slice")
        n = self._series.num_slices
        if scope == "volume":
            s_start, s_end = 0, max(0, n - 1)
        elif scope == "range":
            v0 = self.spin_roi_start.value() - 1
            v1 = self.spin_roi_end.value() - 1
            s_start = max(0, min(n - 1, min(v0, v1)))
            s_end = max(s_start, min(n - 1, max(v0, v1)))
        else:
            s_start = s_end = self._slice_idx
        return scope, s_start, s_end, xs, xe

    def pin_current_window_as_roi(self) -> None:
        spec = self.get_active_pin_spec()
        if spec is None:
            return
        scope, s_start, s_end, xs, xe = spec
        self.pin_roi_requested.emit(scope, s_start, s_end, xs, xe)

    def reset_view(self) -> None:
        if self._series is None or self._width_px <= 0:
            return
        self._apply_aspect_mode()
        self.bscan_plot.setXRange(0, self._width_px, padding=0.01)
        self.bscan_plot.setYRange(0, self._height_px, padding=0.02)
        self._autorange_profile_y()

    def export_annotated_png(self, output_path: str | Path) -> Path:
        """Render the complete viewer widget (B-scan, overlays, profile) to a crisp PNG."""
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        pixmap = self.vert_splitter.grab()
        pixmap.save(str(target), "PNG")
        return target

    def click_fundus_at(self, x_px: float, y_px: float) -> int | None:
        """Programmatic helper matching Fundus SLO click-to-navigate behavior."""
        if self._series is None or not self._slo_segments:
            return None
        w = self._fundus_shape[1] if len(self._fundus_shape) >= 2 else 768
        tol = max(16.0, 0.03 * float(w))
        nearest = find_nearest_slice_on_slo(x_px, y_px, self._slo_segments, max_distance_px=tol)
        if nearest is not None:
            self.set_slice(nearest)
        return nearest

    # ------------------------------------------------------------------
    # Manual ILM/BM Contour Editing + Undo/Redo + Restore HEYEX
    # ------------------------------------------------------------------

    def _on_pin_scope_changed(self) -> None:
        is_range = str(self.combo_pin_scope.currentData() or "slice") == "range"
        self.lbl_roi_range.setVisible(is_range)
        self.spin_roi_start.setVisible(is_range)
        self.lbl_roi_dash.setVisible(is_range)
        self.spin_roi_end.setVisible(is_range)

    def _on_edit_mode_toggled(self, checked: bool) -> None:
        if self._series is None:
            checked = False
        self._edit_mode = bool(checked)
        self.edit_bar.setVisible(self._edit_mode)
        self.bscan_plot.set_edit_mode(self._edit_mode)
        self.bscan_window.setMovable(not self._edit_mode)

        if self._edit_mode:
            # Force contours visible while editing so edits are always seen live
            self._show_contours = True
            if self._edit_tool == "points":
                self._refresh_control_points_from_active_layer()
            self._update_edit_preview_style()
        else:
            self.edit_preview_curve.setVisible(False)
            self.edit_knots_scatter.setVisible(False)
            self._dragging_knot_idx = None

        self._update_edit_buttons()
        self._redraw_current_slice()

    def _on_edit_layer_changed(self) -> None:
        self._edit_layer = str(self.combo_edit_layer.currentData() or "ilm")
        self._update_edit_preview_style()
        if self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()
            self._draw_control_points()

    def _on_edit_tool_changed(self) -> None:
        self._edit_tool = str(self.combo_edit_tool.currentData() or "brush")
        if self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()
            self._draw_control_points()
            self.lbl_edit_hint.setText("Drag knots · Click: + · Right-click: −")
            self.lbl_edit_hint.setToolTip(
                "Drag control knots to reshape · Left-click adds knot · Right-click knot removes"
            )
        else:
            self.edit_knots_scatter.setVisible(False)
            self.lbl_edit_hint.setText("Drag on B-scan to adjust · Read-only source")
            self.lbl_edit_hint.setToolTip(
                "Drag smoothly along the B-scan to reshape the active contour; original HEYEX/.e2e files remain strictly read-only"
            )

    def _update_edit_preview_style(self) -> None:
        p = self._palette
        color = p.ilm_color if self._edit_layer == "ilm" else p.bm_color
        self.edit_preview_curve.setPen(pg.mkPen(color, width=2.8, style=Qt.PenStyle.DashLine))
        self.edit_knots_scatter.setBrush(pg.mkBrush("#FFFFFF"))
        self.edit_knots_scatter.setPen(pg.mkPen(color, width=2.2))

    def _active_layer_array(self) -> np.ndarray | None:
        if self._series is None:
            return None
        arr_list = (
            self._series.contours.ilm if self._edit_layer == "ilm" else self._series.contours.bm
        )
        if 0 <= self._slice_idx < len(arr_list):
            arr = arr_list[self._slice_idx]
            return None if arr is None else np.asarray(arr, dtype=np.float32).copy()
        return None

    def _refresh_control_points_from_active_layer(self) -> None:
        if self._series is None or self._width_px <= 0 or self._height_px <= 0:
            self._control_points = []
            return
        curve = self._active_layer_array()
        default_frac = 0.38 if self._edit_layer == "ilm" else 0.54
        self._control_points = sample_control_points(
            curve,
            self._width_px,
            self._height_px,
            num_knots=9,
            default_y_frac=default_frac,
        )

    def _draw_control_points(self) -> None:
        if not self._edit_mode or self._edit_tool != "points" or not self._control_points:
            self.edit_knots_scatter.setVisible(False)
            return
        xs = [pt[0] for pt in self._control_points]
        ys = [pt[1] for pt in self._control_points]
        self.edit_knots_scatter.setData(xs, ys)
        self.edit_knots_scatter.setVisible(True)

    def _commit_layer_edit(self, layer: str, before: np.ndarray | None, after: np.ndarray | None) -> None:
        if self._series is None:
            return
        was_mod = self._series.contours.is_slice_modified(self._slice_idx)
        self._series.contours.set_slice_contour(
            self._slice_idx,
            layer,
            after,
            operator_id=self._operator_id,
        )
        self._series.summary.has_contours = self._series.contours.has_valid_retinal_bounds()
        self._undo_stack.push(
            ContourEditCommand(
                slice_idx=self._slice_idx,
                layer=layer,
                before=None if before is None else before.copy(),
                after=None if after is None else after.copy(),
                was_modified_before=was_mod,
            )
        )
        self._update_edit_buttons()
        self.contours_edited.emit(self._slice_idx)

    def _on_edit_mouse_pressed(self, x_px: float, y_px: float, button: int) -> None:
        if not self._edit_mode or self._series is None or self._width_px <= 0:
            return
        cx = float(np.clip(x_px, 0.0, self._width_px - 1))
        cy = float(np.clip(y_px, 0.0, self._height_px - 1))

        if self._edit_tool == "brush":
            if button != 1:
                return
            self._brush_xs = [cx]
            self._brush_ys = [cy]
            self.edit_preview_curve.setData([cx], [cy])
            self.edit_preview_curve.setVisible(True)
            return

        # Control Points (PCHIP Spline) tool
        if not self._control_points:
            self._refresh_control_points_from_active_layer()

        # Find closest knot using view-relative hit radius
        xr, yr = self.bscan_plot.viewRange()
        rx = max(12.0, 0.025 * abs(xr[1] - xr[0]))
        ry = max(12.0, 0.04 * abs(yr[1] - yr[0]))
        hit_idx: int | None = None
        best_norm = 1.0
        for idx, (kx, ky) in enumerate(self._control_points):
            d_norm = math.hypot((cx - kx) / rx, (cy - ky) / ry)
            if d_norm <= best_norm:
                best_norm = d_norm
                hit_idx = idx

        if button == 2:
            # Right-click deletes a control knot (minimum 3 knots preserved)
            if hit_idx is not None and len(self._control_points) > 3:
                before = self._active_layer_array()
                self._control_points.pop(hit_idx)
                new_curve = evaluate_pchip_spline(
                    self._control_points, self._width_px, self._height_px
                )
                self._draw_control_points()
                self._commit_layer_edit(self._edit_layer, before, new_curve)
            return

        self._knots_before_drag = self._active_layer_array()
        if hit_idx is not None:
            self._dragging_knot_idx = hit_idx
            self._control_points[hit_idx] = (cx, cy)
        else:
            # Add new knot at clicked position and drag it immediately
            self._control_points.append((cx, cy))
            self._control_points.sort(key=lambda pt: pt[0])
            self._dragging_knot_idx = next(
                (i for i, pt in enumerate(self._control_points) if pt == (cx, cy)),
                len(self._control_points) - 1,
            )
        self._preview_spline_from_knots()

    def _on_edit_mouse_moved(self, x_px: float, y_px: float) -> None:
        if not self._edit_mode or self._series is None or self._width_px <= 0:
            return
        cx = float(np.clip(x_px, 0.0, self._width_px - 1))
        cy = float(np.clip(y_px, 0.0, self._height_px - 1))

        if self._edit_tool == "brush":
            self._brush_xs.append(cx)
            self._brush_ys.append(cy)
            self.edit_preview_curve.setData(self._brush_xs, self._brush_ys)
            return

        if self._dragging_knot_idx is not None and 0 <= self._dragging_knot_idx < len(
            self._control_points
        ):
            self._control_points[self._dragging_knot_idx] = (cx, cy)
            self._preview_spline_from_knots()

    def _on_edit_mouse_released(self, x_px: float, y_px: float) -> None:
        if not self._edit_mode or self._series is None or self._width_px <= 0:
            return

        if self._edit_tool == "brush":
            if math.isfinite(x_px) and math.isfinite(y_px):
                self._brush_xs.append(float(np.clip(x_px, 0.0, self._width_px - 1)))
                self._brush_ys.append(float(np.clip(y_px, 0.0, self._height_px - 1)))
            self.edit_preview_curve.setVisible(False)
            if not self._brush_xs:
                return
            before = self._active_layer_array()
            updated = apply_smooth_brush(
                before,
                self._brush_xs,
                self._brush_ys,
                self._width_px,
                self._height_px,
            )
            self._brush_xs.clear()
            self._brush_ys.clear()
            self._commit_layer_edit(self._edit_layer, before, updated)
            return

        if self._dragging_knot_idx is not None:
            self._dragging_knot_idx = None
            self.edit_preview_curve.setVisible(False)
            self._control_points.sort(key=lambda pt: pt[0])
            new_curve = evaluate_pchip_spline(
                self._control_points, self._width_px, self._height_px
            )
            before = self._knots_before_drag
            self._knots_before_drag = None
            self._draw_control_points()
            self._commit_layer_edit(self._edit_layer, before, new_curve)

    def _preview_spline_from_knots(self) -> None:
        self._draw_control_points()
        preview = evaluate_pchip_spline(self._control_points, self._width_px, self._height_px)
        self.edit_preview_curve.setData(np.arange(self._width_px, dtype=np.float64), preview)
        self.edit_preview_curve.setVisible(True)

    def undo_contour_edit(self) -> bool:
        """Undo the most recent manual ILM/BM edit (`Ctrl+Z`)."""
        if self._series is None or not self._undo_stack.can_undo:
            return False
        cmd = self._undo_stack.pop_undo()
        if cmd is None:
            return False
        self._series.contours.set_slice_contour(
            cmd.slice_idx,
            cmd.layer,
            cmd.before,
            operator_id=self._operator_id,
        )
        self._series.summary.has_contours = self._series.contours.has_valid_retinal_bounds()
        if cmd.slice_idx != self._slice_idx:
            self.set_slice(cmd.slice_idx)
        elif self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()
        self._update_edit_buttons()
        self.contours_edited.emit(cmd.slice_idx)
        return True

    def redo_contour_edit(self) -> bool:
        """Redo a previously undone manual ILM/BM edit (`Ctrl+Y`)."""
        if self._series is None or not self._undo_stack.can_redo:
            return False
        cmd = self._undo_stack.pop_redo()
        if cmd is None:
            return False
        self._series.contours.set_slice_contour(
            cmd.slice_idx,
            cmd.layer,
            cmd.after,
            operator_id=self._operator_id,
        )
        self._series.summary.has_contours = self._series.contours.has_valid_retinal_bounds()
        if cmd.slice_idx != self._slice_idx:
            self.set_slice(cmd.slice_idx)
        elif self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()
        self._update_edit_buttons()
        self.contours_edited.emit(cmd.slice_idx)
        return True

    def restore_current_slice_heyex(self) -> bool:
        """Restore the active slice back to its original read-only HEYEX segmentation."""
        if self._series is None:
            return False
        s_idx = self._slice_idx
        cset = self._series.contours
        if not cset.is_slice_modified(s_idx):
            return False

        old_ilm = None if (s_idx >= len(cset.ilm) or cset.ilm[s_idx] is None) else cset.ilm[s_idx].copy()
        old_bm = None if (s_idx >= len(cset.bm) or cset.bm[s_idx] is None) else cset.bm[s_idx].copy()
        cset.restore_slice(s_idx)
        new_ilm = None if (s_idx >= len(cset.ilm) or cset.ilm[s_idx] is None) else cset.ilm[s_idx].copy()
        new_bm = None if (s_idx >= len(cset.bm) or cset.bm[s_idx] is None) else cset.bm[s_idx].copy()

        # Record undoable commands for whichever layer changed
        if not (old_ilm is None and new_ilm is None):
            self._undo_stack.push(ContourEditCommand(s_idx, "ilm", old_ilm, new_ilm, True))
        if not (old_bm is None and new_bm is None):
            self._undo_stack.push(ContourEditCommand(s_idx, "bm", old_bm, new_bm, True))

        self._series.summary.has_contours = cset.has_valid_retinal_bounds()
        if self._edit_mode and self._edit_tool == "points":
            self._refresh_control_points_from_active_layer()
        self._update_edit_buttons()
        self.contours_edited.emit(s_idx)
        return True

    def _update_edit_buttons(self) -> None:
        self.btn_undo.setEnabled(self._undo_stack.can_undo)
        self.btn_redo.setEnabled(self._undo_stack.can_redo)
        if self._series is None:
            self.btn_restore_heyex.setEnabled(False)
            self.lbl_provenance_pill.setText("No Data")
            return

        cset = self._series.contours
        is_curr_mod = cset.is_slice_modified(self._slice_idx)
        self.btn_restore_heyex.setEnabled(is_curr_mod)

        p = self._palette
        n_mod = len(cset.modified_slices)
        if n_mod > 0:
            self.lbl_provenance_pill.setText(
                f"Manual Corrected ({n_mod} sl)" if cset.original_source == "heyex" else f"Manual ({n_mod} sl)"
            )
            self.lbl_provenance_pill.setStyleSheet(
                f"background-color: {p.warn_bg}; color: {p.warn_fg}; border-radius: 10px; "
                f"padding: 2px 10px; font-size: 10px; font-weight: 700;"
            )
        else:
            lbl = "HEYEX Original" if cset.has_valid_retinal_bounds() else "Unsegmented"
            self.lbl_provenance_pill.setText(lbl)
            self.lbl_provenance_pill.setStyleSheet(
                f"background-color: {p.ok_bg}; color: {p.ok_fg}; border-radius: 10px; "
                f"padding: 2px 10px; font-size: 10px; font-weight: 700;"
            )

    # ------------------------------------------------------------------
    # Interactive Fundus (SLO) Overlay & Click-to-Navigate
    # ------------------------------------------------------------------

    def _on_fundus_clicked(self, ev) -> None:
        if (
            self._series is None
            or not self._slo_segments
            or ev.button() != Qt.MouseButton.LeftButton
        ):
            return
        scene_pt = ev.scenePos()
        if not self.fundus_plot.plotItem.vb.sceneBoundingRect().contains(scene_pt):
            return
        view_pt = self.fundus_plot.plotItem.vb.mapSceneToView(scene_pt)
        self.click_fundus_at(float(view_pt.x()), float(view_pt.y()))

    def _redraw_fundus_overlays(self) -> None:
        if (
            self._series is None
            or self._series.fundus_image is None
            or not self._show_scan_lines
            or not self._slo_segments
        ):
            self.slo_all_lines.setData([], [])
            self.slo_roi_lines.setData([], [])
            self.slo_active_line.setData([], [])
            self.slo_active_start_dot.setData([], [])
            self.slo_window_line.setData([], [])
            self.slo_selected_lines.setData([], [])
            self.lbl_fundus_hint.setVisible(False)
            return

        # 1. All volume B-scan lines (single batched connect='pairs' curve)
        all_x: list[float] = []
        all_y: list[float] = []
        valid_count = 0
        for seg in self._slo_segments:
            if seg is None:
                continue
            valid_count += 1
            all_x.extend([seg[0][0], seg[1][0]])
            all_y.extend([seg[0][1], seg[1][1]])
        self.slo_all_lines.setData(all_x, all_y)
        self.lbl_fundus_hint.setVisible(valid_count > 1)

        # 2. Pinned Custom ROI projections across every covered slice
        roi_x: list[float] = []
        roi_y: list[float] = []
        sel = self._selected_measurement
        if self._analysis is not None and self._width_px > 0:
            for roi in self._analysis.custom_rois:
                if sel is not None and sel.source_type == "custom_roi" and sel.roi_id == roi.roi_id:
                    continue
                s0, s1 = roi.effective_slice_range(self._series.num_slices)
                for s_idx in range(s0, s1 + 1):
                    if 0 <= s_idx < len(self._slo_segments):
                        seg = self._slo_segments[s_idx]
                        if seg is None:
                            continue
                        p0, p1 = project_interval_on_segment(
                            seg, roi.x_start_px, roi.x_end_px, self._width_px
                        )
                        roi_x.extend([p0[0], p1[0]])
                        roi_y.extend([p0[1], p1[1]])
        self.slo_roi_lines.setData(roi_x, roi_y)

        # 3. Highlighted active B-scan + start orientation dot (x=0 -> x=W) + sliding window span
        active_seg = (
            self._slo_segments[self._slice_idx]
            if 0 <= self._slice_idx < len(self._slo_segments)
            else None
        )
        if active_seg is not None:
            self.slo_active_line.setData(
                [active_seg[0][0], active_seg[1][0]],
                [active_seg[0][1], active_seg[1][1]],
            )
            self.slo_active_start_dot.setData([active_seg[0][0]], [active_seg[0][1]])
            if self._show_window and self._width_px > 0:
                xs, xe = self.current_window_bounds()
                w0, w1 = project_interval_on_segment(active_seg, xs, xe, self._width_px)
                self.slo_window_line.setData([w0[0], w1[0]], [w0[1], w1[1]])
            else:
                self.slo_window_line.setData([], [])
        else:
            self.slo_active_line.setData([], [])
            self.slo_active_start_dot.setData([], [])
            self.slo_window_line.setData([], [])

        # 4. Gold highlight for official SelectedMeasurement source on Fundus SLO
        sel_x: list[float] = []
        sel_y: list[float] = []
        sel = self._selected_measurement
        if sel is not None and self._width_px > 0:
            if sel.source_type == "single_slice" and sel.slice_idx is not None:
                if 0 <= sel.slice_idx < len(self._slo_segments):
                    seg = self._slo_segments[sel.slice_idx]
                    if seg is not None:
                        sel_x.extend([seg[0][0], seg[1][0]])
                        sel_y.extend([seg[0][1], seg[1][1]])
            elif sel.source_type == "sector" and sel.slice_idx is not None:
                if (
                    0 <= sel.slice_idx < len(self._slo_segments)
                    and sel.x_start_px is not None
                    and sel.x_end_px is not None
                ):
                    seg = self._slo_segments[sel.slice_idx]
                    if seg is not None:
                        p0, p1 = project_interval_on_segment(
                            seg, sel.x_start_px, sel.x_end_px, self._width_px
                        )
                        sel_x.extend([p0[0], p1[0]])
                        sel_y.extend([p0[1], p1[1]])
            elif sel.source_type == "custom_roi":
                if sel.x_start_px is not None and sel.x_end_px is not None:
                    slices_to_draw = list(sel.slice_indices)
                    if not slices_to_draw and self._analysis is not None:
                        matched = next(
                            (r for r in self._analysis.custom_rois if r.roi_id == sel.roi_id),
                            None,
                        )
                        if matched is not None:
                            s0, s1 = matched.effective_slice_range(self._series.num_slices)
                            slices_to_draw = list(range(s0, s1 + 1))
                    for s_idx in slices_to_draw:
                        if 0 <= s_idx < len(self._slo_segments):
                            seg = self._slo_segments[s_idx]
                            if seg is None:
                                continue
                            p0, p1 = project_interval_on_segment(
                                seg, sel.x_start_px, sel.x_end_px, self._width_px
                            )
                            sel_x.extend([p0[0], p1[0]])
                            sel_y.extend([p0[1], p1[1]])
        self.slo_selected_lines.setData(sel_x, sel_y)

    # ------------------------------------------------------------------
    # Internal Drawing & Synchronization
    # ------------------------------------------------------------------

    def _apply_aspect_mode(self) -> None:
        if self._series is not None and self._anatomical_scale:
            ps = self._series.pixel_spacing
            if ps and len(ps) >= 2 and ps[0] > 0 and ps[1] > 0:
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
        for item in self._selected_bscan_items:
            self.bscan_plot.removeItem(item)
        for item in self._selected_profile_items:
            self.profile_plot.removeItem(item)
        self._sector_items.clear()
        self._sector_labels.clear()
        self._profile_sector_items.clear()
        self._roi_items.clear()
        self._selected_bscan_items.clear()
        self._selected_profile_items.clear()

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

        # Control points overlay when active
        if self._edit_mode and self._edit_tool == "points":
            self._draw_control_points()
        else:
            self.edit_knots_scatter.setVisible(False)

        # Sectors Overlay on both B-scan and Thickness Profile
        p = self._palette
        sel = self._selected_measurement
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

        # Pinned Custom ROIs covering the active slice (single-slice, range, or full volume)
        for roi in self._analysis.custom_rois:
            if not roi.covers_slice(s_idx, self._series.num_slices):
                continue
            is_final_roi = (
                sel is not None
                and sel.source_type == "custom_roi"
                and sel.roi_id == roi.roi_id
            )
            r_pen = (
                pg.mkPen("#FACC15", width=2.8, style=Qt.PenStyle.SolidLine)
                if is_final_roi
                else pg.mkPen(p.roi_border, width=1.6, style=Qt.PenStyle.DashLine)
            )
            r_brush = pg.mkBrush(*p.selected_fill) if is_final_roi else pg.mkBrush(*p.roi_fill)
            r_band = pg.LinearRegionItem(
                values=(roi.x_start_px, roi.x_end_px),
                orientation="vertical",
                movable=False,
                brush=r_brush,
                pen=r_pen,
            )
            r_band.setZValue(22 if is_final_roi else 18)
            self.bscan_plot.addItem(r_band)
            self._roi_items.append(r_band)

            if is_final_roi:
                p_roi_band = pg.LinearRegionItem(
                    values=(roi.x_start_px, roi.x_end_px),
                    orientation="vertical",
                    movable=False,
                    brush=pg.mkBrush(*p.selected_fill),
                    pen=pg.mkPen("#FACC15", width=2.2, style=Qt.PenStyle.SolidLine),
                )
                p_roi_band.setZValue(14)
                self.profile_plot.addItem(p_roi_band)
                self._selected_profile_items.append(p_roi_band)

            sl_st = roi.slice_stats.get(s_idx) or roi.stats
            val_s = (
                f"{sl_st.mean_um:.0f} µm"
                if sl_st and not math.isnan(sl_st.mean_um)
                else "—"
            )
            scope_tag = " [Vol]" if roi.scope == "volume" else (" [Rng]" if roi.scope == "range" else "")
            star_prefix = "★ " if is_final_roi else ""
            r_lbl = pg.TextItem(
                text=f"{star_prefix}{roi.name}{scope_tag}: {val_s}",
                color="#FFFBEB" if is_final_roi else "#FEF3C7",
                fill=pg.mkBrush(217, 119, 6, 235) if is_final_roi else pg.mkBrush(180, 83, 9, 210),
                anchor=(0.5, 1.0),
            )
            r_lbl.setPos((roi.x_start_px + roi.x_end_px) / 2.0, self._height_px - 8.0)
            r_lbl.setZValue(38 if is_final_roi else 36)
            self.bscan_plot.addItem(r_lbl)
            self._roi_items.append(r_lbl)

        # Official SelectedMeasurement gold highlight for Sector, Single B-Scan, or Volume Summary
        if sel is not None:
            badge_font = QFont()
            badge_font.setPointSize(8)
            badge_font.setBold(True)
            if (
                sel.source_type == "sector"
                and sel.slice_idx == s_idx
                and sel.x_start_px is not None
                and sel.x_end_px is not None
            ):
                s_band = pg.LinearRegionItem(
                    values=(sel.x_start_px, sel.x_end_px),
                    orientation="vertical",
                    movable=False,
                    brush=pg.mkBrush(*p.selected_fill),
                    pen=pg.mkPen("#FACC15", width=2.8, style=Qt.PenStyle.SolidLine),
                )
                s_band.setZValue(24)
                self.bscan_plot.addItem(s_band)
                self._selected_bscan_items.append(s_band)

                ps_band = pg.LinearRegionItem(
                    values=(sel.x_start_px, sel.x_end_px),
                    orientation="vertical",
                    movable=False,
                    brush=pg.mkBrush(*p.selected_fill),
                    pen=pg.mkPen("#FACC15", width=2.2, style=Qt.PenStyle.SolidLine),
                )
                ps_band.setZValue(14)
                self.profile_plot.addItem(ps_band)
                self._selected_profile_items.append(ps_band)

                s_lbl = pg.TextItem(
                    text=f"★ Final S{(sel.sector_idx or 0) + 1}: {sel.formatted_primary()}",
                    color="#FFFBEB",
                    fill=pg.mkBrush(217, 119, 6, 235),
                    anchor=(0.5, 1.0),
                )
                s_lbl.setFont(badge_font)
                s_lbl.setPos((sel.x_start_px + sel.x_end_px) / 2.0, self._height_px - 8.0)
                s_lbl.setZValue(39)
                self.bscan_plot.addItem(s_lbl)
                self._selected_bscan_items.append(s_lbl)

            elif sel.source_type == "single_slice" and sel.slice_idx == s_idx:
                pill = pg.TextItem(
                    text=f"★ FINAL B-SCAN #{s_idx + 1}: {sel.formatted_primary()}",
                    color="#FFFBEB",
                    fill=pg.mkBrush(217, 119, 6, 235),
                    anchor=(0.0, 1.0),
                )
                pill.setFont(badge_font)
                pill.setPos(8.0, self._height_px - 8.0)
                pill.setZValue(39)
                self.bscan_plot.addItem(pill)
                self._selected_bscan_items.append(pill)

            elif sel.source_type == "volume_summary":
                pill = pg.TextItem(
                    text=f"★ FINAL VOLUME: {sel.formatted_primary()}",
                    color="#FFFBEB",
                    fill=pg.mkBrush(217, 119, 6, 225),
                    anchor=(0.0, 1.0),
                )
                pill.setFont(badge_font)
                pill.setPos(8.0, self._height_px - 8.0)
                pill.setZValue(39)
                self.bscan_plot.addItem(pill)
                self._selected_bscan_items.append(pill)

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

        self._redraw_fundus_overlays()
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
        self._redraw_fundus_overlays()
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
