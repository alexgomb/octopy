"""Settings and About dialogs for OCToPy."""

from __future__ import annotations

import math
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)

from octopy import (
    APP_NAME,
    APP_SUBTITLE,
    AUTHOR_GITHUB_URL,
    AUTHOR_LINKEDIN_URL,
    INSTITUTION_NAME,
    INSTITUTION_URL,
    REPO_URL,
    __license__,
    __version__,
)
from octopy.core.models import (
    MeasurementVerification,
    QualityThresholds,
    SelectedMeasurement,
)
from octopy.core.nas_index import NASIndexCache
from octopy.core.project_io import OCTProjectData
from octopy.core.updater import (
    UpdateCheckResult,
    build_linux_update_command,
    detect_git_checkout_dir,
)
from octopy.ui.branding import (
    create_social_icon,
    render_octopy_pixmap,
    render_umh_nbio_pixmap,
)
from octopy.ui.themes import get_palette


class SettingsDialog(QDialog):
    """Configure physiological quality thresholds, defaults, optional operator provenance, and local NAS cache."""

    def __init__(
        self,
        thresholds: QualityThresholds,
        default_sectors: int,
        default_window_pct: int,
        cache: NASIndexCache,
        operator_id: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._cache = cache
        self.setWindowTitle("OCToPy — Settings")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        # Quality thresholds group
        q_group = QGroupBox("Segmentation Quality & Anomaly Flagging")
        q_form = QFormLayout(q_group)
        q_form.setSpacing(8)

        self.spin_min_cov = QDoubleSpinBox()
        self.spin_min_cov.setRange(0.0, 100.0)
        self.spin_min_cov.setSuffix(" %")
        self.spin_min_cov.setDecimals(1)
        self.spin_min_cov.setValue(thresholds.min_valid_pct)
        q_form.addRow("Minimum valid column coverage:", self.spin_min_cov)

        self.spin_min_um = QDoubleSpinBox()
        self.spin_min_um.setRange(0.0, 500.0)
        self.spin_min_um.setSuffix(" µm")
        self.spin_min_um.setDecimals(1)
        self.spin_min_um.setValue(thresholds.min_median_um)
        q_form.addRow("Minimum median thickness:", self.spin_min_um)

        self.spin_max_um = QDoubleSpinBox()
        self.spin_max_um.setRange(50.0, 1500.0)
        self.spin_max_um.setSuffix(" µm")
        self.spin_max_um.setDecimals(1)
        self.spin_max_um.setValue(thresholds.max_median_um)
        q_form.addRow("Maximum median thickness:", self.spin_max_um)

        self.chk_exclude = QCheckBox("Exclude flagged slices from volume averages")
        self.chk_exclude.setChecked(thresholds.exclude_flagged_from_summary)
        q_form.addRow("", self.chk_exclude)
        layout.addWidget(q_group)

        # Measurement defaults & optional provenance group
        m_group = QGroupBox("Default Measurement Parameters & Provenance")
        m_form = QFormLayout(m_group)
        m_form.setSpacing(8)

        self.spin_sectors = QSpinBox()
        self.spin_sectors.setRange(2, 10)
        self.spin_sectors.setValue(default_sectors)
        m_form.addRow("Default number of sectors (N):", self.spin_sectors)

        self.spin_window = QSpinBox()
        self.spin_window.setRange(5, 50)
        self.spin_window.setSuffix(" %")
        self.spin_window.setValue(default_window_pct)
        m_form.addRow("Default sliding window width:", self.spin_window)

        self.edit_operator_id = QLineEdit()
        self.edit_operator_id.setPlaceholderText("Optional (e.g. initials or ORCID) — leave blank if unused")
        self.edit_operator_id.setText(operator_id or "")
        self.edit_operator_id.setClearButtonEnabled(True)
        m_form.addRow("Operator ID (optional):", self.edit_operator_id)
        layout.addWidget(m_group)

        # Local NAS cache group
        c_group = QGroupBox("Local NAS Metadata Cache (Read-Only NAS Safety)")
        c_layout = QVBoxLayout(c_group)
        cache_lbl = QLabel(
            f"Cache file (stored strictly on this local machine, never on the NAS):\n"
            f"{Path(cache.db_path)}"
        )
        cache_lbl.setObjectName("MutedLabel")
        cache_lbl.setWordWrap(True)
        c_layout.addWidget(cache_lbl)

        clear_btn = QPushButton("Clear Local NAS Index Cache")
        clear_btn.clicked.connect(self._on_clear_cache)
        c_layout.addWidget(clear_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(c_group)

        # Action buttons
        btn_row = QHBoxLayout()
        restore_btn = QPushButton("Restore Defaults")
        restore_btn.clicked.connect(self._restore_defaults)
        btn_row.addWidget(restore_btn)
        btn_row.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        apply_btn = QPushButton("Apply")
        apply_btn.setObjectName("PrimaryButton")
        apply_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(apply_btn)
        layout.addLayout(btn_row)

    def _restore_defaults(self) -> None:
        defaults = QualityThresholds()
        self.spin_min_cov.setValue(defaults.min_valid_pct)
        self.spin_min_um.setValue(defaults.min_median_um)
        self.spin_max_um.setValue(defaults.max_median_um)
        self.chk_exclude.setChecked(defaults.exclude_flagged_from_summary)
        self.spin_sectors.setValue(5)
        self.spin_window.setValue(15)
        self.edit_operator_id.clear()

    def _on_clear_cache(self) -> None:
        self._cache.clear_root(None)
        QMessageBox.information(
            self,
            "Cache Cleared",
            "The local NAS metadata cache was cleared. Re-refresh the NAS folder to rebuild it.",
        )

    def get_operator_id(self) -> str:
        return self.edit_operator_id.text().strip()

    def get_values(self) -> tuple[QualityThresholds, int, int]:
        lo = min(self.spin_min_um.value(), self.spin_max_um.value())
        hi = max(self.spin_min_um.value(), self.spin_max_um.value())
        cfg = QualityThresholds(
            min_valid_pct=self.spin_min_cov.value(),
            min_median_um=lo,
            max_median_um=hi,
            exclude_flagged_from_summary=self.chk_exclude.isChecked(),
        )
        return cfg, self.spin_sectors.value(), self.spin_window.value()


class AboutDialog(QDialog):
    """About dialog with SVG OCToPy logo, UMH · nBio banner, institutional affiliation, and social links."""

    def __init__(
        self,
        theme: str = "light",
        on_check_updates: Callable[[], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"About {APP_NAME}")
        self.setMinimumWidth(510)

        is_dark = theme == "dark"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)

        # App SVG emblem + Title header
        header = QHBoxLayout()
        header.setSpacing(14)
        logo = QLabel()
        logo.setPixmap(render_octopy_pixmap(60, dark_mode=is_dark))
        header.addWidget(logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_lbl = QLabel(APP_NAME)
        title_lbl.setObjectName("AppBrandTitle")
        subtitle_lbl = QLabel(APP_SUBTITLE)
        subtitle_lbl.setObjectName("MutedLabel")
        title_col.addWidget(title_lbl)
        title_col.addWidget(subtitle_lbl)
        header.addLayout(title_col, stretch=1)
        layout.addLayout(header)

        # Crisp adaptive vector UMH · nBio institutional banner
        banner_lbl = QLabel()
        banner_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        banner_lbl.setPixmap(render_umh_nbio_pixmap(width=400, dark_mode=is_dark))
        layout.addWidget(banner_lbl)

        desc = QLabel(
            "Desktop scientific workstation for reading, visualizing, measuring, and exporting "
            "Heidelberg Spectralis OCT volumes from standalone .e2e files and read-only HEYEX NAS "
            "databases (*.pat / .pdb / .edb / .sdb). Built for preclinical and clinical vision-science workflows."
        )
        desc.setWordWrap(True)
        layout.addWidget(desc)

        info_form = QFormLayout()
        info_form.setVerticalSpacing(5)

        group_lbl = QLabel(INSTITUTION_NAME)
        group_lbl.setWordWrap(True)
        info_form.addRow("Research Group:", group_lbl)

        link_color = "#38BDF8" if is_dark else "#1D4ED8"
        web_lbl = QLabel(
            f"<a href='{INSTITUTION_URL}' style='color:{link_color};'>{INSTITUTION_URL}</a>"
        )
        web_lbl.setOpenExternalLinks(True)
        info_form.addRow("Website:", web_lbl)

        info_form.addRow("Version:", QLabel(f"v{__version__}"))
        info_form.addRow("License:", QLabel(__license__))

        repo_lbl = QLabel(f"<a href='{REPO_URL}' style='color:{link_color};'>{REPO_URL}</a>")
        repo_lbl.setOpenExternalLinks(True)
        info_form.addRow("Repository:", repo_lbl)
        layout.addLayout(info_form)

        # Social links (GitHub & LinkedIn) with crisp vector icons
        social_row = QHBoxLayout()
        social_row.setSpacing(10)
        pill_bg = "#1E293B" if is_dark else "#F8FAFC"
        pill_border = "#334155" if is_dark else "#CBD5E1"
        pill_text = "#F1F5F9" if is_dark else "#0F172A"
        pill_hover_gh = "#334155" if is_dark else "#EFF6FF"
        pill_hover_li = "#0C4A6E" if is_dark else "#EBF5FF"
        pill_border_li = "#38BDF8" if is_dark else "#0A66C2"

        self.github_btn = QPushButton("  GitHub")
        self.github_btn.setObjectName("AboutGitHubButton")
        self.github_btn.setIcon(create_social_icon("github", size=17, dark_mode=is_dark))
        self.github_btn.setIconSize(QSize(17, 17))
        self.github_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.github_btn.setToolTip(AUTHOR_GITHUB_URL)
        self.github_btn.setStyleSheet(
            f"QPushButton {{ background: {pill_bg}; color: {pill_text}; "
            f"border: 1px solid {pill_border}; border-radius: 16px; "
            f"padding: 6px 14px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {pill_hover_gh}; border-color: {link_color}; }}"
        )
        self.github_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AUTHOR_GITHUB_URL)))

        self.linkedin_btn = QPushButton("  LinkedIn")
        self.linkedin_btn.setObjectName("AboutLinkedInButton")
        self.linkedin_btn.setIcon(create_social_icon("linkedin", size=17, dark_mode=is_dark))
        self.linkedin_btn.setIconSize(QSize(17, 17))
        self.linkedin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.linkedin_btn.setToolTip(AUTHOR_LINKEDIN_URL)
        self.linkedin_btn.setStyleSheet(
            f"QPushButton {{ background: {pill_bg}; color: {pill_text}; "
            f"border: 1px solid {pill_border}; border-radius: 16px; "
            f"padding: 6px 14px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {pill_hover_li}; border-color: {pill_border_li}; }}"
        )
        self.linkedin_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(AUTHOR_LINKEDIN_URL))
        )

        social_row.addWidget(self.github_btn)
        social_row.addWidget(self.linkedin_btn)
        social_row.addStretch(1)
        layout.addLayout(social_row)

        btn_row = QHBoxLayout()
        self.btn_check_updates = QPushButton("Check for Updates...")
        self.btn_check_updates.setToolTip("Check GitHub Releases for a newer version of OCToPy")
        if on_check_updates is not None:
            def _trigger_updates() -> None:
                self.accept()
                on_check_updates()

            self.btn_check_updates.clicked.connect(_trigger_updates)
            btn_row.addWidget(self.btn_check_updates)
        else:
            self.btn_check_updates.setVisible(False)
        btn_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)


def _fmt_opt_um(val: float | None) -> str:
    if val is None or math.isnan(val):
        return "—"
    return f"{val:.2f} µm"


class MeasurementAuditDialog(QDialog):
    """Structured provenance & reproducibility audit viewer (supports both live and offline read-only inspection)."""

    def __init__(
        self,
        *,
        project: OCTProjectData | None = None,
        selected: SelectedMeasurement | None = None,
        verification: MeasurementVerification | None = None,
        subject_info: dict | None = None,
        source_fingerprint: dict | None = None,
        offline_mode: bool = False,
        theme: str = "light",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._project = project
        self._selected = selected or (project.selected_measurement if project is not None else None)
        self._verification = verification or MeasurementVerification(status="none")
        self._subject = dict(subject_info or (project.subject_metadata if project is not None else {}))
        self._fp = dict(source_fingerprint or (project.source_fingerprint if project is not None else {}))
        self._offline_mode = bool(offline_mode)
        self._palette = get_palette(theme)
        self._theme = theme

        self.setWindowTitle(
            f"{APP_NAME} — Measurement Audit (Read-Only Offline)"
            if self._offline_mode
            else f"{APP_NAME} — Measurement Provenance & Audit"
        )
        self.setMinimumWidth(680)
        self._build_ui()

    def _selectable_label(self, text: str, *, wrap: bool = False) -> QLabel:
        lbl = QLabel(text or "—")
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lbl.setWordWrap(wrap)
        return lbl

    def _build_ui(self) -> None:
        p = self._palette
        sel = self._selected
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        # Header banner
        banner = QFrame()
        banner.setObjectName("SelectedMeasurementBar")
        banner.setProperty("active", sel is not None)
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(12, 10, 12, 10)
        b_lay.setSpacing(10)

        val_col = QVBoxLayout()
        val_col.setSpacing(2)
        if sel is not None:
            tp = f"[{sel.timepoint_label}] " if sel.timepoint_label else ""
            lbl_val = QLabel(f"★ {tp}{sel.formatted_primary()}")
            lbl_val.setObjectName("SelectedValueLabel")
            lbl_sub = QLabel(sel.source_label or sel.source_type)
            lbl_sub.setObjectName("MutedLabel")
        else:
            lbl_val = QLabel("No Official Final Measurement Recorded")
            lbl_val.setObjectName("SectionHeading")
            lbl_sub = QLabel("This project file contains workspace edits/ROIs without a designated final value.")
            lbl_sub.setObjectName("MutedLabel")
        val_col.addWidget(lbl_val)
        val_col.addWidget(lbl_sub)
        b_lay.addLayout(val_col, stretch=1)

        # Verification / Offline badge
        if self._offline_mode:
            st_txt = "Read-Only Audit (No Raw OCT)"
            st_bg, st_fg = p.warn_bg, p.warn_fg
        elif self._verification.status == "verified":
            st_txt = "✓ Verified Live"
            st_bg, st_fg = p.ok_bg, p.ok_fg
        elif self._verification.status == "mismatch":
            st_txt = "⚠ Value Mismatch"
            st_bg = "#FEE2E2" if self._theme == "light" else "#7F1D1D"
            st_fg = "#991B1B" if self._theme == "light" else "#FECACA"
        elif self._verification.status == "missing_source":
            st_txt = "⚠ Target Missing"
            st_bg, st_fg = p.warn_bg, p.warn_fg
        else:
            st_txt = "Live Session"
            st_bg, st_fg = p.muted_bg, p.muted_fg

        self.lbl_status_pill = QLabel(st_txt)
        self.lbl_status_pill.setStyleSheet(
            f"background-color: {st_bg}; color: {st_fg}; border-radius: 10px; "
            f"padding: 3px 10px; font-size: 11px; font-weight: 700;"
        )
        b_lay.addWidget(self.lbl_status_pill, alignment=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(banner)

        if self._offline_mode:
            note_off = QLabel(
                "Opened in offline Read-Only Audit Mode because the original raw OCT file "
                "(.e2e / .sdb) was not linked. Re-open with access to the read-only NAS or .e2e "
                "for full interactive visual reconstruction and live mathematical verification."
            )
            note_off.setObjectName("MutedLabel")
            note_off.setWordWrap(True)
            layout.addWidget(note_off)
        elif self._verification.message:
            lbl_vmsg = self._selectable_label(self._verification.message, wrap=True)
            lbl_vmsg.setObjectName("MutedLabel")
            layout.addWidget(lbl_vmsg)

        # Group 1: Subject & Source Fingerprint
        g_src = QGroupBox("Subject && Read-Only Source Provenance")
        f_src = QFormLayout(g_src)
        f_src.setVerticalSpacing(5)
        subj_name = self._subject.get("display_name") or "—"
        lat = self._subject.get("laterality") or self._fp.get("laterality") or "—"
        acq = self._subject.get("acquisition_date") or self._fp.get("acquisition_date") or "—"
        f_src.addRow("Subject / Eye / Date:", self._selectable_label(f"{subj_name} · Eye: {lat} · {acq}"))
        f_src.addRow(
            "Source File && Volume:",
            self._selectable_label(
                f"{self._fp.get('source_filename', '—')}  (volume_key: {self._fp.get('volume_key', '—')})"
            ),
        )
        sha = str(self._fp.get("sha256", "") or "")
        f_src.addRow("Source SHA-256:", self._selectable_label(sha if sha else "—"))
        if self._project is not None and self._project.project_path is not None:
            f_src.addRow(
                "Project File:",
                self._selectable_label(
                    f"{self._project.project_path.name} (schema v{self._project.schema_version}, "
                    f"saved {self._project.saved_at_utc or '—'})"
                ),
            )
        layout.addWidget(g_src)

        # Group 2: Measurement Method & Statistical Snapshot
        if sel is not None:
            g_meas = QGroupBox("Selected Measurement Method && Statistical Snapshot")
            f_meas = QFormLayout(g_meas)
            f_meas.setVerticalSpacing(5)
            f_meas.addRow("Method / Source:", self._selectable_label(f"{sel.source_label} [{sel.source_type}]"))
            f_meas.addRow(
                "Primary Reported:",
                self._selectable_label(f"{sel.formatted_primary()}  (primary metric: {sel.primary_metric})"),
            )
            f_meas.addRow(
                "Mean ± SD / Median (IQR):",
                self._selectable_label(
                    f"Mean: {_fmt_opt_um(sel.mean_um)} ± {_fmt_opt_um(sel.sd_um)}   |   "
                    f"Median: {_fmt_opt_um(sel.median_um)} (IQR: {_fmt_opt_um(sel.iqr_um)})"
                ),
            )
            f_meas.addRow(
                "Min–Max / Coverage:",
                self._selectable_label(
                    f"{_fmt_opt_um(sel.min_um)} – {_fmt_opt_um(sel.max_um)}   |   "
                    f"{sel.valid_cols}/{sel.total_cols} cols ({sel.valid_pct:.1f}%)"
                ),
            )
            slices_txt = sel.slice_indices_1based_str or "—"
            f_meas.addRow("Slices Used (1-based):", self._selectable_label(f"{slices_txt} (n={sel.n_slices_used})"))
            if sel.x_start_px is not None and sel.x_end_px is not None:
                pct_str = (
                    f" ({sel.x_start_pct:.1f}–{sel.x_end_pct:.1f}%)"
                    if (sel.x_start_pct is not None and sel.x_end_pct is not None)
                    else ""
                )
                x_txt = f"{sel.x_start_px}–{sel.x_end_px} px{pct_str}"
            else:
                x_txt = "Full width"
            f_meas.addRow(
                "Horizontal Span && Scale:",
                self._selectable_label(f"{x_txt}   |   ScaleY: {sel.scaley_um_px:.4f} µm/px"),
            )
            mod_txt = (
                f"{sel.segmentation_source} (modified slices: {sel.modified_slices_1based_str})"
                if sel.modified_slices_used
                else sel.segmentation_source
            )
            f_meas.addRow("Segmentation Provenance:", self._selectable_label(mod_txt))
            f_meas.addRow(
                "Operator / Timestamp:",
                self._selectable_label(f"{sel.operator_id or '—'} · {sel.selected_at_utc or '—'}"),
            )
            layout.addWidget(g_meas)

            # Group 3: Scientific Rationale
            g_rat = QGroupBox("Experimental Tag && Scientific Rationale")
            f_rat = QFormLayout(g_rat)
            f_rat.setVerticalSpacing(5)
            f_rat.addRow("Timepoint / Tag:", self._selectable_label(sel.timepoint_label or "—"))
            f_rat.addRow("Reason:", self._selectable_label(sel.reason_tag or "—"))
            f_rat.addRow("Note:", self._selectable_label(sel.note or "—", wrap=True))
            layout.addWidget(g_rat)

        # Action row
        btn_row = QHBoxLayout()
        self.btn_copy = QPushButton("Copy Audit Summary")
        self.btn_copy.clicked.connect(self._copy_summary)
        btn_row.addWidget(self.btn_copy)
        btn_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def build_audit_summary_text(self) -> str:
        """Build a clean plain-text audit record suitable for lab notebooks or supplementary files."""
        lines = ["=== OCToPy Measurement Audit Record ==="]
        subj = self._subject.get("display_name") or "Unknown"
        lat = self._subject.get("laterality") or self._fp.get("laterality") or ""
        acq = self._subject.get("acquisition_date") or self._fp.get("acquisition_date") or ""
        lines.append(f"Subject: {subj} | Eye: {lat or '—'} | Acquisition: {acq or '—'}")
        lines.append(
            f"Source: {self._fp.get('source_filename', '—')} "
            f"(volume_key={self._fp.get('volume_key', '—')}, sha256={self._fp.get('sha256', '—')})"
        )
        if self._offline_mode:
            lines.append("Verification: Offline Read-Only Audit (raw OCT file not linked)")
        elif self._verification.message:
            lines.append(f"Verification: {self._verification.message}")

        sel = self._selected
        if sel is not None:
            if sel.timepoint_label:
                lines.append(f"Timepoint / Tag: {sel.timepoint_label}")
            lines.append(f"Final Reported: {sel.formatted_primary()} (metric={sel.primary_metric})")
            lines.append(f"Method / Source: {sel.source_label} [{sel.source_type}]")
            lines.append(
                f"Stats: Mean={_fmt_opt_um(sel.mean_um)}, SD={_fmt_opt_um(sel.sd_um)}, "
                f"Median={_fmt_opt_um(sel.median_um)}, IQR={_fmt_opt_um(sel.iqr_um)}, "
                f"Min={_fmt_opt_um(sel.min_um)}, Max={_fmt_opt_um(sel.max_um)}"
            )
            lines.append(
                f"Geometry: Slices={sel.slice_indices_1based_str or '—'} (n={sel.n_slices_used}), "
                f"X={sel.x_start_px}-{sel.x_end_px} px, ScaleY={sel.scaley_um_px:.4f} um/px"
            )
            lines.append(
                f"Segmentation: {sel.segmentation_source} "
                f"(modified_slices_used={sel.modified_slices_1based_str or 'none'})"
            )
            if sel.reason_tag:
                lines.append(f"Reason: {sel.reason_tag}")
            if sel.note:
                lines.append(f"Note: {sel.note}")
            lines.append(f"Operator: {sel.operator_id or '—'} | Selected UTC: {sel.selected_at_utc or '—'}")
        else:
            lines.append("Final Reported: None recorded")
        return "\n".join(lines)

    def _copy_summary(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.build_audit_summary_text())
        self.btn_copy.setText("Copied ✓")


class UpdateDialog(QDialog):
    """Platform-aware update check dialog backed by GitHub Releases."""

    def __init__(
        self,
        result: UpdateCheckResult,
        theme: str = "light",
        platform_name: str | None = None,
        repo_dir: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result = result
        self._platform = (platform_name or sys.platform).lower()
        self._repo_dir = repo_dir if repo_dir is not None else detect_git_checkout_dir()
        self._linux_cmd = build_linux_update_command(self._repo_dir)

        self.setWindowTitle(f"{APP_NAME} — Check for Updates")
        self.setMinimumWidth(640)

        pal = get_palette(theme)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)

        # --- Banner Header ---
        banner = QFrame()
        if not result.ok:
            b_bg, b_border, pill_bg, pill_fg, pill_text, headline = (
                pal.warn_bg,
                pal.warn_fg,
                pal.warn_bg,
                pal.warn_fg,
                "⚠ Check Failed",
                "Could not check GitHub for updates",
            )
        elif result.update_available:
            b_bg, b_border, pill_bg, pill_fg, pill_text, headline = (
                pal.selected_bg,
                pal.selected_border,
                pal.selected_bg,
                pal.selected_fg,
                f"⬆ Update Available (v{result.latest_version})",
                f"A new version of {APP_NAME} is available",
            )
        else:
            b_bg, b_border, pill_bg, pill_fg, pill_text, headline = (
                pal.ok_bg,
                pal.ok_fg,
                pal.ok_bg,
                pal.ok_fg,
                "✓ Up to Date",
                f"{APP_NAME} is up to date",
            )

        banner.setStyleSheet(
            f"QFrame {{ background: {b_bg}; border: 1.5px solid {b_border}; border-radius: 8px; }}"
        )
        b_lay = QHBoxLayout(banner)
        b_lay.setContentsMargins(12, 10, 12, 10)
        b_lay.setSpacing(12)

        left_col = QVBoxLayout()
        left_col.setSpacing(2)
        self.lbl_headline = QLabel(headline)
        self.lbl_headline.setStyleSheet(
            f"font-size: 13px; font-weight: 700; color: {pal.text_primary}; border: none; background: transparent;"
        )
        if result.ok:
            pub = f" ({result.published_at})" if result.published_at else ""
            sub_txt = f"Installed v{result.current_version}  ·  Latest v{result.latest_version}{pub}"
        else:
            sub_txt = f"Installed v{result.current_version}"
        self.lbl_versions = QLabel(sub_txt)
        self.lbl_versions.setStyleSheet(
            f"font-size: 11px; color: {pal.text_muted}; border: none; background: transparent;"
        )
        left_col.addWidget(self.lbl_headline)
        left_col.addWidget(self.lbl_versions)
        b_lay.addLayout(left_col, stretch=1)

        self.lbl_status_pill = QLabel(pill_text)
        self.lbl_status_pill.setStyleSheet(
            f"QLabel {{ background: {pill_bg}; color: {pill_fg}; border: 1px solid {b_border}; "
            f"border-radius: 5px; padding: 4px 10px; font-weight: 700; font-size: 11px; }}"
        )
        b_lay.addWidget(self.lbl_status_pill)
        layout.addWidget(banner)

        # --- Error message OR Release Notes ---
        if not result.ok:
            self.lbl_error = QLabel(result.error)
            self.lbl_error.setWordWrap(True)
            layout.addWidget(self.lbl_error)
            self.notes_view = None
        else:
            self.lbl_error = None
            if result.release_notes:
                notes_grp = QGroupBox(f"Release Notes ({result.release_name or f'v{result.latest_version}'})")
                notes_lay = QVBoxLayout(notes_grp)
                notes_lay.setContentsMargins(10, 8, 10, 8)
                self.notes_view = QTextEdit()
                self.notes_view.setReadOnly(True)
                self.notes_view.setMinimumHeight(130)
                self.notes_view.setMaximumHeight(220)
                self.notes_view.setStyleSheet(
                    f"QTextEdit {{ background: {pal.plot_bg}; color: {pal.text_primary}; "
                    f"border: 1px solid {pal.grid}; border-radius: 5px; padding: 6px; }}"
                )
                self.notes_view.setMarkdown(result.release_notes)
                notes_lay.addWidget(self.notes_view)
                layout.addWidget(notes_grp)
            else:
                self.notes_view = None

        # --- Linux / Source Update Commands (shown on Linux or local git checkout) ---
        show_linux_box = (
            self._platform.startswith("linux") or self._repo_dir is not None
        ) and result.recommended_asset is None
        self.linux_cmd_box: QPlainTextEdit | None = None
        self.btn_copy_cmd: QPushButton | None = None

        if show_linux_box and (result.update_available or not result.ok):
            cmd_grp = QGroupBox("Update on Linux (Git / Python Source)")
            cmd_lay = QVBoxLayout(cmd_grp)
            cmd_lay.setContentsMargins(10, 8, 10, 8)
            cmd_lay.setSpacing(6)

            self.linux_cmd_box = QPlainTextEdit()
            self.linux_cmd_box.setReadOnly(True)
            self.linux_cmd_box.setPlainText(self._linux_cmd)
            self.linux_cmd_box.setFixedHeight(84)
            self.linux_cmd_box.setStyleSheet(
                f"font-family: monospace; font-size: 11px; background: {pal.plot_bg}; "
                f"color: {pal.text_primary}; border: 1px solid {pal.grid}; border-radius: 5px;"
            )
            cmd_lay.addWidget(self.linux_cmd_box)

            copy_row = QHBoxLayout()
            self.btn_copy_cmd = QPushButton("Copy Update Command")
            self.btn_copy_cmd.clicked.connect(self._copy_linux_command)
            copy_row.addWidget(self.btn_copy_cmd)
            copy_row.addStretch(1)
            cmd_lay.addLayout(copy_row)
            layout.addWidget(cmd_grp)

        # --- Action Buttons ---
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_download: QPushButton | None = None
        if result.ok and result.update_available and result.recommended_asset is not None:
            asset = result.recommended_asset
            size_part = f" ({asset.size_mb_str})" if asset.size_mb_str else ""
            self.btn_download = QPushButton(f"Download {asset.name}{size_part}")
            self.btn_download.setObjectName("PrimaryButton")
            self.btn_download.setToolTip(asset.download_url)
            self.btn_download.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl(asset.download_url))
            )
            btn_row.addWidget(self.btn_download)

        self.btn_open_releases = QPushButton("Open Releases")
        self.btn_open_releases.setToolTip(result.release_url)
        self.btn_open_releases.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(result.release_url))
        )
        btn_row.addWidget(self.btn_open_releases)

        btn_row.addStretch(1)
        self.btn_close = QPushButton("Close")
        if self.btn_download is None:
            self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        layout.addLayout(btn_row)

    def _copy_linux_command(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._linux_cmd)
        if self.btn_copy_cmd is not None:
            self.btn_copy_cmd.setText("Copied ✓")

