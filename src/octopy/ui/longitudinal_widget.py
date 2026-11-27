"""Interactive longitudinal multi-day retinal thickness progression chart (PyQtGraph)."""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from octopy.core.analysis import has_multiple_days
from octopy.core.models import LongitudinalPoint, PatientMetadata
from octopy.ui.themes import get_palette


class LongitudinalTimelineWidget(QFrame):
    """Auto-showing multi-day retinal thickness line chart highlighting the active timepoint."""

    timepoint_selected = Signal(str)  # volume_key clicked by user
    export_timeline_requested = Signal()

    def __init__(self, theme: str = "light", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("CardFrame")
        self._theme = theme
        self._patient: PatientMetadata | None = None
        self._points: list[LongitudinalPoint] = []
        self._active_volume_key: str = ""
        self._collapsed = False

        self._build_ui()
        self.apply_theme(theme)
        self.setVisible(False)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 5, 8, 6)
        root.setSpacing(4)

        # Header row
        hdr = QHBoxLayout()
        hdr.setSpacing(8)

        self.lbl_title = QLabel("Longitudinal Progression")
        self.lbl_title.setObjectName("SectionHeading")
        hdr.addWidget(self.lbl_title)

        self.lbl_legend = QLabel("")
        self.lbl_legend.setObjectName("MutedLabel")
        hdr.addWidget(self.lbl_legend, stretch=1)

        self.btn_export = QPushButton("Timeline CSV")
        self.btn_export.setToolTip("Export longitudinal progression table to CSV")
        self.btn_export.setFixedHeight(24)
        self.btn_export.clicked.connect(self.export_timeline_requested.emit)
        hdr.addWidget(self.btn_export)

        self.btn_collapse = QPushButton("Hide")
        self.btn_collapse.setFixedHeight(24)
        self.btn_collapse.setFixedWidth(54)
        self.btn_collapse.clicked.connect(self._toggle_collapse)
        hdr.addWidget(self.btn_collapse)
        root.addLayout(hdr)

        # PyQtGraph line chart
        self.plot = pg.PlotWidget()
        self.plot.setMenuEnabled(False)
        self.plot.setMinimumHeight(96)
        self.plot.setMaximumHeight(124)
        self.plot.setLabel("left", "Mean (µm)")
        self.plot.getAxis("left").enableAutoSIPrefix(False)
        self.plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.plot.getAxis("left").setWidth(52)
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        root.addWidget(self.plot)

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.plot.setVisible(not self._collapsed)
        self.btn_collapse.setText("Show" if self._collapsed else "Hide")

    def apply_theme(self, theme: str) -> None:
        self._theme = theme
        p = get_palette(theme)
        self.plot.setBackground(p.plot_bg)
        for side in ("left", "bottom"):
            ax = self.plot.getAxis(side)
            ax.setPen(pg.mkPen(p.axis))
            ax.setTextPen(pg.mkPen(p.axis))
        self._redraw()

    def set_timeline(
        self,
        patient: PatientMetadata | None,
        points: list[LongitudinalPoint],
        active_volume_key: str = "",
    ) -> None:
        """Update timeline data; automatically visible only when ≥ 2 distinct exam days exist."""
        self._patient = patient
        self._points = list(points)
        self._active_volume_key = active_volume_key

        show_panel = patient is not None and has_multiple_days(self._points)
        self.setVisible(show_panel)
        if not show_panel:
            self.plot.clear()
            return

        distinct_days = len({pt.exam_date.date() for pt in self._points})
        span_days = max((pt.day_offset for pt in self._points), default=0.0)
        self.lbl_title.setText(
            f"Longitudinal — {patient.display_name} "
            f"({distinct_days} days · {len(self._points)} scans · +{span_days:.0f}d)"
        )
        self.lbl_title.setToolTip(
            f"Longitudinal thickness progression for {patient.display_name} "
            f"({distinct_days} distinct days, {len(self._points)} OCT scans, Day 0 to +{span_days:.0f}d)"
        )
        self._redraw()

    def set_active_volume(self, volume_key: str) -> None:
        """Highlight the currently active series/timepoint on the progression line chart."""
        self._active_volume_key = volume_key
        if self.isVisible():
            self._redraw()

    @property
    def points(self) -> list[LongitudinalPoint]:
        return list(self._points)

    @property
    def patient(self) -> PatientMetadata | None:
        return self._patient

    def _redraw(self) -> None:
        self.plot.clear()
        if not self._points:
            return

        is_dark = self._theme == "dark"
        eye_styles = {
            "L": {
                "name": "OS (Left)",
                "color": "#38BDF8" if is_dark else "#1D4ED8",
                "symbol": "o",
            },
            "R": {
                "name": "OD (Right)",
                "color": "#34D399" if is_dark else "#0F766E",
                "symbol": "d",
            },
            "": {
                "name": "Eye N/A",
                "color": "#C084FC" if is_dark else "#7C3AED",
                "symbol": "t",
            },
        }
        active_color = "#FBBF24" if is_dark else "#D97706"
        unseg_color = "#64748B"

        # Determine Y range across finite values
        finite_ys = [pt.mean_um for pt in self._points if not math.isnan(pt.mean_um)]
        if finite_ys:
            y_min = max(0.0, min(finite_ys) - 28.0)
            y_max = max(y_min + 50.0, max(finite_ys) + 32.0)
        else:
            y_min, y_max = 0.0, 300.0
        baseline_y = y_min + (y_max - y_min) * 0.08

        # Build custom X-axis date ticks (deduplicated per calendar day)
        ticks_by_day: dict[str, tuple[float, str]] = {}
        for pt in self._points:
            dstr = pt.date_str
            if dstr not in ticks_by_day:
                ticks_by_day[dstr] = (pt.day_offset, f"{dstr} (D+{int(round(pt.day_offset))})")
        tick_list = [(x, lbl) for x, lbl in sorted(ticks_by_day.values(), key=lambda t: t[0])]
        # If there are many timepoints, thin labels slightly to avoid overlap
        if len(tick_list) > 8:
            step = max(1, len(tick_list) // 7)
            thinned = [tick_list[i] for i in range(0, len(tick_list), step)]
            if tick_list[-1] not in thinned:
                thinned.append(tick_list[-1])
            tick_list = thinned
        self.plot.getAxis("bottom").setTicks([tick_list])

        # Group points by laterality for clean line series
        by_eye: dict[str, list[LongitudinalPoint]] = {}
        for pt in self._points:
            key = pt.laterality if pt.laterality in ("L", "R") else ""
            by_eye.setdefault(key, []).append(pt)

        legend_parts: list[str] = []
        clickable_spots: list[dict] = []

        for eye_key, eye_pts in by_eye.items():
            st = eye_styles[eye_key]
            seg_pts = [pt for pt in eye_pts if not math.isnan(pt.mean_um)]
            unseg_pts = [pt for pt in eye_pts if math.isnan(pt.mean_um)]
            legend_parts.append(
                f"<span style='color:{st['color']}; font-weight:700;'>● {st['name']}</span>"
            )

            if seg_pts:
                xs = np.array([pt.day_offset for pt in seg_pts], dtype=np.float64)
                ys = np.array([pt.mean_um for pt in seg_pts], dtype=np.float64)
                sds = np.array(
                    [0.0 if math.isnan(pt.sd_um) else pt.sd_um for pt in seg_pts],
                    dtype=np.float64,
                )

                # Connecting progression line
                line = pg.PlotCurveItem(
                    x=xs,
                    y=ys,
                    pen=pg.mkPen(st["color"], width=2.3),
                )
                line.setZValue(10)
                self.plot.addItem(line)

                # Subtle ±SD error bars
                if np.any(sds > 0):
                    err = pg.ErrorBarItem(
                        x=xs,
                        y=ys,
                        top=sds,
                        bottom=sds,
                        beam=max(0.15, (max(xs) - min(xs)) * 0.015) if len(xs) > 1 else 0.2,
                        pen=pg.mkPen(st["color"], width=1.1),
                    )
                    err.setZValue(9)
                    self.plot.addItem(err)

                for pt in seg_pts:
                    clickable_spots.append(
                        {
                            "pos": (pt.day_offset, pt.mean_um),
                            "data": pt.volume_key,
                            "symbol": st["symbol"],
                            "size": 9,
                            "brush": pg.mkBrush(st["color"]),
                            "pen": pg.mkPen("#0F172A" if is_dark else "#FFFFFF", width=1.4),
                        }
                    )

            for pt in unseg_pts:
                clickable_spots.append(
                    {
                        "pos": (pt.day_offset, baseline_y),
                        "data": pt.volume_key,
                        "symbol": "o",
                        "size": 8,
                        "brush": pg.mkBrush(0, 0, 0, 0),
                        "pen": pg.mkPen(unseg_color, width=1.6),
                    }
                )

        if clickable_spots:
            scatter = pg.ScatterPlotItem(spots=clickable_spots, hoverable=True)
            scatter.setZValue(20)
            scatter.sigClicked.connect(self._on_scatter_clicked)
            self.plot.addItem(scatter)

        all_xs = [pt.day_offset for pt in self._points]
        x_lo, x_hi = min(all_xs), max(all_xs)
        x_span = max(1e-6, x_hi - x_lo)
        y_span = max(1e-6, y_max - y_min)

        # Highlight active timepoint unmistakably!
        active_pt = next(
            (pt for pt in self._points if pt.volume_key == self._active_volume_key), None
        )
        if active_pt is not None:
            ax_x = active_pt.day_offset
            ax_y = baseline_y if math.isnan(active_pt.mean_um) else active_pt.mean_um

            vline = pg.InfiniteLine(
                pos=ax_x,
                angle=90,
                movable=False,
                pen=pg.mkPen(active_color, width=1.6, style=Qt.PenStyle.DashLine),
            )
            vline.setZValue(15)
            self.plot.addItem(vline)

            halo = pg.ScatterPlotItem(
                x=[ax_x],
                y=[ax_y],
                symbol="o",
                size=18,
                brush=pg.mkBrush(251, 191, 36, 65),
                pen=pg.mkPen(active_color, width=2.4),
            )
            halo.setZValue(28)
            self.plot.addItem(halo)

            star = pg.ScatterPlotItem(
                x=[ax_x],
                y=[ax_y],
                symbol="star",
                size=13,
                brush=pg.mkBrush(active_color),
                pen=pg.mkPen("#0F172A", width=1.0),
            )
            star.setZValue(30)
            self.plot.addItem(star)

            val_txt = (
                "Unsegmented"
                if math.isnan(active_pt.mean_um)
                else f"{active_pt.mean_um:.1f} µm"
            )
            eye_tag = f" {active_pt.laterality}" if active_pt.laterality else ""

            rel_x = (ax_x - x_lo) / x_span
            if rel_x < 0.22:
                anchor_x = 0.05
            elif rel_x > 0.78:
                anchor_x = 0.95
            else:
                anchor_x = 0.5

            rel_y = (ax_y - y_min) / y_span
            if rel_y > 0.68:
                anchor_y = 0.0
                callout_y = max(y_min + 2.0, ax_y - y_span * 0.13)
            else:
                anchor_y = 1.0
                callout_y = min(y_max - 2.0, ax_y + y_span * 0.13)

            callout = pg.TextItem(
                text=f"Current ({active_pt.date_str}{eye_tag}): {val_txt}",
                color="#0F172A" if not is_dark else "#FEF3C7",
                fill=pg.mkBrush(254, 243, 199, 230) if not is_dark else pg.mkBrush(146, 64, 14, 225),
                anchor=(anchor_x, anchor_y),
            )
            f = QFont()
            f.setPointSize(8)
            f.setBold(True)
            callout.setFont(f)
            callout.setPos(ax_x, callout_y)
            callout.setZValue(35)
            self.plot.addItem(callout)

        legend_parts.append(
            f"<span style='color:{active_color}; font-weight:700;'>★ Active</span>"
            "  <span style='opacity:0.75;'>(click point)</span>"
        )
        self.lbl_legend.setText(" · ".join(legend_parts))

        # Comfortable axis padding
        x_pad = max(0.8, x_span * 0.08)
        self.plot.setXRange(x_lo - x_pad, x_hi + x_pad, padding=0.0)
        self.plot.setYRange(y_min, y_max, padding=0.02)

    def _on_scatter_clicked(self, _plot_item, points) -> None:
        if not points:
            return
        vkey = points[0].data()
        if vkey:
            self.timepoint_selected.emit(str(vkey))
