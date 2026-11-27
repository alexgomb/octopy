"""Batch processing tab for folders of .e2e files or read-only HEYEX NAS patients/ folders."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from octopy.core.exporters import process_batch
from octopy.core.models import QualityThresholds


class BatchWorker(QThread):
    progress_changed = Signal(int, int)
    log_line = Signal(str)
    finished_batch = Signal(bool, int, str)  # success, volume_count, error_msg

    def __init__(
        self,
        input_dir: Path,
        output_dir: Path,
        formats: list[str],
        source_mode: str,
        num_sectors: int,
        thresholds: QualityThresholds,
        draw_contours: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._input_dir = input_dir
        self._output_dir = output_dir
        self._formats = formats
        self._source_mode = source_mode
        self._num_sectors = num_sectors
        self._thresholds = thresholds
        self._draw_contours = draw_contours
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            analyses = process_batch(
                self._input_dir,
                self._output_dir,
                self._formats,
                source_mode=self._source_mode,
                num_sectors=self._num_sectors,
                thresholds=self._thresholds,
                draw_contours_on_images=self._draw_contours,
                progress_callback=lambda cur, tot: self.progress_changed.emit(cur, tot),
                log_callback=lambda msg: self.log_line.emit(msg),
                cancel_check=lambda: self._cancelled,
            )
            self.finished_batch.emit(True, len(analyses), "")
        except Exception as exc:
            self.log_line.emit(f"[CRITICAL ERROR] {exc}")
            self.finished_batch.emit(False, 0, str(exc))


class BatchTabWidget(QWidget):
    """Batch Processing tab supporting .e2e directories and read-only HEYEX patients/ folders."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._input_dir: Path | None = None
        self._output_dir: Path | None = None
        self._thresholds = QualityThresholds()
        self._worker: BatchWorker | None = None
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # Source & Destination Card
        dir_card = QFrame()
        dir_card.setObjectName("CardFrame")
        dir_grid = QGridLayout(dir_card)
        dir_grid.setContentsMargins(12, 10, 12, 10)
        dir_grid.setSpacing(8)

        lbl_head = QLabel("Batch Input & Output Directories")
        lbl_head.setObjectName("SectionHeading")
        dir_grid.addWidget(lbl_head, 0, 0, 1, 2)

        ro_badge = QLabel("SOURCE OPENED READ-ONLY")
        ro_badge.setObjectName("ReadOnlyBadge")
        dir_grid.addWidget(ro_badge, 0, 2, alignment=Qt.AlignmentFlag.AlignRight)

        self.btn_src = QPushButton("Select Source Folder...")
        self.btn_src.clicked.connect(self._select_source)
        dir_grid.addWidget(self.btn_src, 1, 0)

        self.lbl_src = QLabel("No folder selected (.e2e folder or HEYEX patients/)")
        self.lbl_src.setObjectName("MutedLabel")
        dir_grid.addWidget(self.lbl_src, 1, 1, 1, 2)

        self.btn_dst = QPushButton("Select Output Folder...")
        self.btn_dst.clicked.connect(self._select_dest)
        dir_grid.addWidget(self.btn_dst, 2, 0)

        self.lbl_dst = QLabel("No destination folder selected (always separate from NAS)")
        self.lbl_dst.setObjectName("MutedLabel")
        dir_grid.addWidget(self.lbl_dst, 2, 1, 1, 2)

        dir_grid.addWidget(QLabel("Source Mode:"), 3, 0)
        self.combo_mode = QComboBox()
        self.combo_mode.addItem("Auto-detect (.e2e or HEYEX *.pat)", "auto")
        self.combo_mode.addItem("Standalone .e2e Folder", "e2e")
        self.combo_mode.addItem("HEYEX NAS patients/ Folder (Read-Only)", "heyex_nas")
        dir_grid.addWidget(self.combo_mode, 3, 1)
        dir_grid.setColumnStretch(1, 1)
        root.addWidget(dir_card)

        # Export Options Card
        opt_card = QFrame()
        opt_card.setObjectName("CardFrame")
        opt_grid = QGridLayout(opt_card)
        opt_grid.setContentsMargins(12, 10, 12, 10)
        opt_grid.setSpacing(8)

        lbl_opt = QLabel("Export Formats & Thickness Options")
        lbl_opt.setObjectName("SectionHeading")
        opt_grid.addWidget(lbl_opt, 0, 0, 1, 4)

        self.chk_csv = QCheckBox("Thickness CSVs")
        self.chk_csv.setChecked(True)
        opt_grid.addWidget(self.chk_csv, 1, 0)

        self.chk_xlsx = QCheckBox("Consolidated Excel (.xlsx)")
        self.chk_xlsx.setChecked(True)
        opt_grid.addWidget(self.chk_xlsx, 1, 1)

        self.chk_png = QCheckBox("B-Scan PNG Slices")
        self.chk_png.setChecked(False)
        opt_grid.addWidget(self.chk_png, 1, 2)

        self.chk_tiff = QCheckBox("Multi-Page TIFF")
        self.chk_tiff.setChecked(False)
        opt_grid.addWidget(self.chk_tiff, 1, 3)

        self.chk_fundus = QCheckBox("Fundus (SLO) PNG")
        self.chk_fundus.setChecked(False)
        opt_grid.addWidget(self.chk_fundus, 2, 0)

        self.chk_draw_contours = QCheckBox("Draw ILM/BM contours on exported images")
        self.chk_draw_contours.setChecked(True)
        opt_grid.addWidget(self.chk_draw_contours, 2, 1, 1, 2)

        sec_row = QHBoxLayout()
        sec_row.addWidget(QLabel("Sectors (N):"))
        self.spin_sectors = QSpinBox()
        self.spin_sectors.setRange(2, 10)
        self.spin_sectors.setValue(5)
        sec_row.addWidget(self.spin_sectors)
        sec_row.addStretch(1)
        opt_grid.addLayout(sec_row, 2, 3)
        root.addWidget(opt_card)

        # Action & Progress Row
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_start = QPushButton("Start Batch Processing")
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.clicked.connect(self.start_batch)
        act_row.addWidget(self.btn_start)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_batch)
        act_row.addWidget(self.btn_cancel)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        act_row.addWidget(self.progress, stretch=1)
        root.addLayout(act_row)

        # Log Output
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlainText("Ready. Select source and output directories to start batch export.")
        root.addWidget(self.log_box, stretch=1)

    def set_thresholds(self, thresholds: QualityThresholds, num_sectors: int) -> None:
        self._thresholds = thresholds
        self.spin_sectors.setValue(num_sectors)

    def _select_source(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Source Folder", str(Path.home()))
        if folder:
            self._input_dir = Path(folder)
            self.lbl_src.setText(str(self._input_dir))

    def _select_dest(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Select Output Folder (Separate from NAS)", str(Path.home())
        )
        if folder:
            self._output_dir = Path(folder)
            self.lbl_dst.setText(str(self._output_dir))

    def _selected_formats(self) -> list[str]:
        fmts: list[str] = []
        if self.chk_csv.isChecked():
            fmts.append("csv")
        if self.chk_xlsx.isChecked():
            fmts.append("xlsx")
        if self.chk_png.isChecked():
            fmts.append("png")
        if self.chk_tiff.isChecked():
            fmts.append("tiff")
        if self.chk_fundus.isChecked():
            fmts.append("fundus")
        return fmts

    def start_batch(self) -> None:
        if self._input_dir is None or self._output_dir is None:
            QMessageBox.warning(
                self, "Missing Directories", "Please select both source and output directories."
            )
            return

        # Safety guard: refuse to write inside the HEYEX source directory!
        try:
            src_resolved = self._input_dir.resolve()
            dst_resolved = self._output_dir.resolve()
            if dst_resolved == src_resolved or src_resolved in dst_resolved.parents:
                QMessageBox.critical(
                    self,
                    "Read-Only Safety Guard",
                    "The output folder cannot be the same as or inside the source directory.\n"
                    "Please choose a separate destination folder.",
                )
                return
        except OSError:
            pass

        formats = self._selected_formats()
        if not formats:
            QMessageBox.warning(self, "No Format Selected", "Select at least one export format.")
            return

        self.btn_src.setEnabled(False)
        self.btn_dst.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setValue(0)
        self.log_box.clear()

        self._worker = BatchWorker(
            input_dir=self._input_dir,
            output_dir=self._output_dir,
            formats=formats,
            source_mode=str(self.combo_mode.currentData()),
            num_sectors=self.spin_sectors.value(),
            thresholds=self._thresholds,
            draw_contours=self.chk_draw_contours.isChecked(),
            parent=self,
        )
        self._worker.progress_changed.connect(self._on_progress)
        self._worker.log_line.connect(self.log_box.appendPlainText)
        self._worker.finished_batch.connect(self._on_finished)
        self._worker.start()

    def cancel_batch(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.btn_cancel.setEnabled(False)

    def _on_progress(self, cur: int, tot: int) -> None:
        if tot > 0:
            self.progress.setMaximum(tot)
            self.progress.setValue(cur)

    def _on_finished(self, success: bool, count: int, err: str) -> None:
        self.btn_src.setEnabled(True)
        self.btn_dst.setEnabled(True)
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        if success:
            QMessageBox.information(
                self, "Batch Completed", f"Batch export finished ({count} OCT volume(s) processed)."
            )
        else:
            QMessageBox.critical(self, "Batch Error", f"Batch processing failed:\n{err}")

    def shutdown_worker(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
