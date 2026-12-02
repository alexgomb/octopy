"""Settings and About dialogs for OCToPy."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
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
from octopy.core.models import QualityThresholds
from octopy.core.nas_index import NASIndexCache
from octopy.ui.branding import (
    create_social_icon,
    render_octopy_pixmap,
    render_umh_nbio_pixmap,
)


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

    def __init__(self, theme: str = "light", parent=None) -> None:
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
        btn_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setObjectName("PrimaryButton")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)
