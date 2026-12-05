"""
ABCC — native PySide6 window.

Two tabs share one progress log and one job runner (only one job runs at a time;
both pipelines are CPU/disk heavy):

  • Convert AAX  — the AAX-CONVERT UI (activation bytes, inputs, bitrate,
                   output folder, Preview Info / Convert), plus an option to
                   run every converted MP3 straight through the cleaner.
  • Clean Audio  — the AB-CLEANER UI (Whisper model, language, padding,
                   extra words, word lists, report, output folder).

Every job is a subprocess of this same app in --worker mode (see abcc.py), run
from a QThread that streams stdout lines back via Qt signals.
"""

import logging
import os
import signal
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QThread, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import aax_convert

APP_NAME = "ABCC"
FROZEN   = getattr(sys, "frozen", False)
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def resource_path(name: str) -> Path:
    return BASE_DIR / name


BUNDLED_WORDLIST = resource_path("profanity_wordlist.txt")
ICON_PATH        = resource_path("assets/icon.png")
LOGO_DARK_PATH   = resource_path("assets/logo_dark.png")

BITRATES = ["128k", "192k", "256k", "320k"]
MODELS = [
    "tiny", "tiny.en",
    "base", "base.en",
    "small", "small.en",
    "medium", "medium.en",
    "large", "large-v2", "large-v3",
]
AUDIO_FILTER = "Audio Files (*.mp3 *.m4a *.aac *.wav *.flac *.ogg *.opus)"
OUTPUT_MARKER   = "@@OUTPUT\t"
PROGRESS_MARKER = "@@PROGRESS\t"   # see progress.py

# ── Theme ──────────────────────────────────────────────────────────────────────
# Charcoal / orange / white. Base colors sampled from the reference image;
# the rest are shades derived from them.

C_BG        = "#1c2122"   # window background (sampled)
C_ORANGE    = "#f8991c"   # accent (sampled)
C_WHITE     = "#ffffff"   # primary text (sampled)
C_SURFACE   = "#262c2d"   # tab pane, secondary buttons
C_FIELD     = "#141819"   # text inputs, log
C_BORDER    = "#3a4244"
C_MUTED     = "#9aa3a5"   # placeholders, secondary text
C_ORANGE_HI = "#ffad42"   # hover
C_ORANGE_LO = "#d9820f"   # pressed
C_DISABLED  = "#5c6466"

STYLESHEET = f"""
QWidget {{ color: {C_WHITE}; font-size: 13px; }}
QLabel#statusLabel {{ color: {C_ORANGE}; font-weight: 600; }}
QLabel#bytesStatus {{ color: {C_MUTED}; }}

QLineEdit, QPlainTextEdit {{
    background: {C_FIELD}; border: 1px solid {C_BORDER}; border-radius: 5px;
    padding: 4px 6px; selection-background-color: {C_ORANGE}; selection-color: {C_BG};
}}
QLineEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {C_ORANGE}; }}
QLineEdit:read-only {{ color: {C_MUTED}; }}

QPushButton {{
    background: {C_SURFACE}; border: 1px solid {C_BORDER}; border-radius: 5px;
    padding: 5px 12px;
}}
QPushButton:hover {{ border-color: {C_ORANGE}; }}
QPushButton:pressed {{ background: {C_FIELD}; }}
QPushButton:disabled {{ color: {C_DISABLED}; border-color: {C_SURFACE}; }}

QPushButton[primary="true"] {{
    background: {C_ORANGE}; color: {C_BG}; border: none; font-weight: 700; padding: 6px 12px;
}}
QPushButton[primary="true"]:hover   {{ background: {C_ORANGE_HI}; }}
QPushButton[primary="true"]:pressed {{ background: {C_ORANGE_LO}; }}
QPushButton[primary="true"]:disabled {{ background: {C_SURFACE}; color: {C_DISABLED}; }}

QTabWidget::pane {{
    background: {C_SURFACE}; border: 1px solid {C_BORDER}; border-radius: 6px; top: -1px;
}}
QTabBar::tab {{
    background: {C_BG}; color: {C_MUTED}; border: 1px solid {C_BORDER};
    border-bottom: none; padding: 6px 16px; margin-right: 2px;
    border-top-left-radius: 5px; border-top-right-radius: 5px;
}}
QTabBar::tab:selected {{ background: {C_SURFACE}; color: {C_WHITE}; border-top: 2px solid {C_ORANGE}; }}
QTabBar::tab:hover:!selected {{ color: {C_WHITE}; }}

QToolTip {{ background: {C_SURFACE}; color: {C_WHITE}; border: 1px solid {C_ORANGE}; }}
"""


def apply_theme(app: QApplication) -> None:
    # Fusion draws every widget from the palette below, so combo boxes, spin
    # boxes and checkboxes match the stylesheet (the native macOS style
    # ignores most of it).
    app.setStyle("Fusion")
    pal = QPalette()
    for role, color in {
        QPalette.ColorRole.Window:          C_BG,
        QPalette.ColorRole.WindowText:      C_WHITE,
        QPalette.ColorRole.Base:            C_FIELD,
        QPalette.ColorRole.AlternateBase:   C_SURFACE,
        QPalette.ColorRole.Text:            C_WHITE,
        QPalette.ColorRole.Button:          C_SURFACE,
        QPalette.ColorRole.ButtonText:      C_WHITE,
        QPalette.ColorRole.Highlight:       C_ORANGE,
        QPalette.ColorRole.HighlightedText: C_BG,
        QPalette.ColorRole.ToolTipBase:     C_SURFACE,
        QPalette.ColorRole.ToolTipText:     C_WHITE,
        QPalette.ColorRole.PlaceholderText: C_MUTED,
        QPalette.ColorRole.Link:            C_ORANGE,
        QPalette.ColorRole.Mid:             C_BORDER,
        QPalette.ColorRole.Dark:            C_FIELD,
        QPalette.ColorRole.Light:           C_BORDER,
    }.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(C_DISABLED))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)

# ── File logging ───────────────────────────────────────────────────────────────
# Inside an .app bundle the code directory is read-only, so logs go to the
# standard per-user location.

LOG_PATH = Path.home() / "Library" / "Logs" / APP_NAME / "abcc.log"
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-7s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("abcc")


def worker_command(kind: str, args: list[str]) -> list[str]:
    """Build the command that runs a pipeline in a child process."""
    if FROZEN:
        return [sys.executable, "--worker", kind, *args]
    return [sys.executable, "-u", str(Path(__file__).resolve().parent / "abcc.py"), "--worker", kind, *args]


# ── Background worker ──────────────────────────────────────────────────────────


class JobWorker(QThread):
    line_received = Signal(str)
    finished_job  = Signal(int)

    def __init__(self, cmd: list[str]):
        super().__init__()
        self.cmd = cmd
        self._proc: subprocess.Popen | None = None
        self.cancelled = False

    def run(self) -> None:
        env = dict(os.environ, PYTHONUNBUFFERED="1", ABCC_GUI="1")
        try:
            # New session → own process group, so cancel can take down
            # ffmpeg/whisper children too, not just the worker process.
            proc = subprocess.Popen(
                self.cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
                start_new_session=True,
            )
        except OSError as e:
            log.error(f"Could not start job: {e}")
            self.line_received.emit(f"ERROR: could not start job: {e}\n")
            self.finished_job.emit(-1)
            return
        self._proc = proc

        # Keep the Mac from idle-sleeping for exactly as long as this job runs.
        caffeinate = None
        try:
            caffeinate = subprocess.Popen(["/usr/bin/caffeinate", "-dim", "-w", str(proc.pid)])
        except OSError:
            pass

        for line in iter(proc.stdout.readline, ""):
            if not line.startswith(OUTPUT_MARKER):
                log.info(f"  | {line.rstrip()}")
            self.line_received.emit(line)
        proc.wait()
        if caffeinate is not None:
            caffeinate.terminate()
            caffeinate.wait()
        log.info(f"Job finished: returncode={proc.returncode}  cancelled={self.cancelled}")
        self.finished_job.emit(proc.returncode)

    def cancel(self, hard: bool = False) -> None:
        self.cancelled = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL if hard else signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass


def _short_eta(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m" if m >= 5 else (f"{m}m {s:02d}s" if m else f"{s}s")


class ProgressRing(QWidget):
    """Circular progress indicator: gray track, orange arc, big percentage,
    stage name and time left underneath. set_busy() spins an arc for stages
    with no percentage (loading the model, reading file info)."""

    MAX_SIDE = 280
    THICK    = 14

    def __init__(self):
        super().__init__()
        self._shown = 0.0            # arc fraction currently drawn (animated)
        self._center = ""            # big text
        self._title = "Idle"         # stage line
        self._detail = ""            # time-left line
        self._busy = False
        self._spin = 0.0
        self.setMinimumSize(150, 150)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(400)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # ── public API ─────────────────────────────────────────────────────
    def set_value(self, pct: float, title: str, detail: str = "") -> None:
        self._stop_spin()
        self._center, self._title, self._detail = f"{pct:.0f}%", title, detail
        self._animate_to(pct / 100)

    def set_busy(self, title: str) -> None:
        self._center, self._title, self._detail = "…", title, ""
        self._anim.stop()
        self._shown = 0.0
        if not self._busy:
            self._busy = True
            self._timer.start()
        self.update()

    def finish(self, status: str) -> None:
        """End state from the window's status text (Done / Failed / Cancelled / Idle)."""
        self._stop_spin()
        if status == "Done":
            self._center, self._title, self._detail = "✓", "Done", ""
            self._animate_to(1.0)
        else:
            self._center = "✗" if status in ("Failed", "Cancelled") else ""
            self._title, self._detail = status, ""
            self._animate_to(0.0)

    # ── internals ──────────────────────────────────────────────────────
    def _stop_spin(self) -> None:
        if self._busy:
            self._busy = False
            self._timer.stop()

    def _animate_to(self, frac: float) -> None:
        self._anim.stop()
        self._anim.setStartValue(float(self._shown))
        self._anim.setEndValue(float(frac))
        self._anim.start()

    def _on_anim(self, v) -> None:
        self._shown = float(v)
        self.update()

    def _tick(self) -> None:
        self._spin = (self._spin + 4.0) % 360
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self.MAX_SIDE, self.MAX_SIDE)

    def paintEvent(self, event) -> None:
        side = min(self.width(), self.height(), self.MAX_SIDE) - 8
        if side < 60:
            return
        t = self.THICK
        rect = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side).adjusted(t/2, t/2, -t/2, -t/2)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        pen = QPen(QColor(C_BORDER), t)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawEllipse(rect)

        pen.setColor(QColor(C_ORANGE))
        p.setPen(pen)
        if self._busy:
            p.drawArc(rect, int((90 - self._spin) * 16), -90 * 16)
        elif self._shown >= 0.999:
            p.drawEllipse(rect)
        elif self._shown > 0.001:
            p.drawArc(rect, 90 * 16, int(-self._shown * 360 * 16))

        inner = rect.adjusted(t, t, -t, -t)
        big = QFont(self.font())
        big.setPixelSize(max(18, int(side * 0.22)))
        big.setWeight(QFont.Weight.Light)
        small = QFont(self.font())
        small.setPixelSize(max(11, int(side * 0.06)))

        big_h = QFontMetrics(big).height()
        small_h = QFontMetrics(small).height()
        block = big_h + small_h * 2
        y = inner.center().y() - block / 2

        p.setFont(big)
        p.setPen(QColor(C_WHITE))
        p.drawText(QRectF(inner.x(), y, inner.width(), big_h), Qt.AlignmentFlag.AlignCenter, self._center)
        p.setFont(small)
        fm = QFontMetrics(small)
        width = int(inner.width() * 0.86)
        p.setPen(QColor(C_MUTED))
        for i, text in enumerate((self._title, self._detail)):
            if text:
                p.drawText(QRectF(inner.x(), y + big_h + i * small_h, inner.width(), small_h),
                           Qt.AlignmentFlag.AlignCenter, fm.elidedText(text, Qt.TextElideMode.ElideRight, width))
        p.end()


class LogoWidget(QWidget):
    """Draws the logo at one fixed size (SIDE), centered in whatever space the
    layout gives it. Every tab uses the same size, so the logo doesn't change
    size when switching tabs; the minimum size reserves room for it, so the
    window can't shrink small enough to crop it."""

    SIDE   = 200
    MARGIN = 12

    def __init__(self, path: Path):
        super().__init__()
        self._pixmap = QPixmap(str(path)) if path.exists() else QPixmap()

    def sizeHint(self) -> QSize:
        return QSize(self.SIDE + 2 * self.MARGIN, self.SIDE + 2 * self.MARGIN)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:
        if self._pixmap.isNull():
            return
        side = self.SIDE
        x = (self.width() - side) / 2
        y = (self.height() - side) / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawPixmap(QRectF(x, y, side, side), self._pixmap, QRectF(self._pixmap.rect()))
        p.end()


# ── Small layout helpers ───────────────────────────────────────────────────────


def _row(*widgets, stretch_index: int | None = None) -> QHBoxLayout:
    row = QHBoxLayout()
    for i, w in enumerate(widgets):
        row.addWidget(w, stretch=1 if i == stretch_index else 0)
    return row


# ── Main window ────────────────────────────────────────────────────────────────


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ABCC — Audiobook Convert & Clean")
        self.resize(980, 640)

        self._worker: JobWorker | None = None
        self._job_kind: str = ""                 # "aax" | "clean"
        self._converted: list[Path] = []         # outputs reported by the current convert job
        self._chain_clean = False                # clean each converted file when convert finishes
        self._clean_queue: list[tuple[Path, list[str], Path]] = []   # (input, cmd, output)
        self._current_clean: tuple[Path, Path] | None = None         # (input, output)
        self._clean_results: list[tuple[Path, str]] = []             # (path, "cleaned"|"no-hits"|"failed")
        self._reveal_target: Path | None = None
        self._clean_pos = (0, 0)                                      # (n, total) of the running clean job
        self._reveal_select = False

        root = QHBoxLayout(self)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_convert_tab(), "Convert AAX")
        self.tabs.addTab(self._build_clean_tab(), "Clean Audio")
        root.addWidget(self.tabs, stretch=1)

        right = QVBoxLayout()
        root.addLayout(right, stretch=1)
        right.addWidget(QLabel("Progress"))
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        mono = QFont("Menlo")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(11)
        self.log_edit.setFont(mono)
        right.addWidget(self.log_edit, stretch=1)          # top third

        self.ring = ProgressRing()
        right.addWidget(self.ring, stretch=2)              # bottom two-thirds

        self.status_label = QLabel("Idle")
        self.status_label.setObjectName("statusLabel")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        right.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel)
        self.reveal_btn = QPushButton("Reveal in Finder")
        self.reveal_btn.setEnabled(False)
        self.reveal_btn.clicked.connect(self._reveal)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addWidget(self.reveal_btn, stretch=1)
        right.addLayout(btn_row)

        log.info("=" * 60)
        log.info(f"{APP_NAME} starting  (frozen={FROZEN})")

    # ── Convert tab (AAX-CONVERT) ────────────────────────────────────────────

    def _build_convert_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)

        self.bytes_edit = QLineEdit(aax_convert.load_config().get("activation_bytes", ""))
        self.bytes_edit.setPlaceholderText("8-char hex, e.g. 1CEB00DA")
        self.bytes_edit.setEchoMode(QLineEdit.EchoMode.Password)
        save_bytes_btn = QPushButton("Save")
        save_bytes_btn.clicked.connect(self._save_bytes)
        lay.addLayout(_row(QLabel("Activation Bytes"), self.bytes_edit, save_bytes_btn, stretch_index=1))
        self.bytes_status = QLabel("")
        self.bytes_status.setObjectName("bytesStatus")
        lay.addWidget(self.bytes_status)

        lay.addWidget(QLabel("File(s) or Folder"))
        self.inputs_edit = QPlainTextEdit()
        self.inputs_edit.setPlaceholderText("One .aax file or folder path per line")
        self.inputs_edit.setFixedHeight(90)
        lay.addWidget(self.inputs_edit)

        pick_files_btn  = QPushButton("Choose File(s)…")
        pick_folder_btn = QPushButton("Choose Folder…")
        pick_files_btn.clicked.connect(self._pick_aax_files)
        pick_folder_btn.clicked.connect(self._pick_aax_folder)
        lay.addLayout(_row(pick_files_btn, pick_folder_btn))

        self.bitrate_combo = QComboBox()
        self.bitrate_combo.addItems(BITRATES)
        self.bitrate_combo.setCurrentText("192k")
        bitrate_row = _row(QLabel("Bitrate"), self.bitrate_combo)
        bitrate_row.addStretch(1)
        lay.addLayout(bitrate_row)

        self.aax_outdir_edit = QLineEdit()
        self.aax_outdir_edit.setPlaceholderText("Default: same folder as each input file")
        outdir_btn = QPushButton("Browse…")
        outdir_btn.clicked.connect(lambda: self._pick_folder_into(self.aax_outdir_edit))
        lay.addLayout(_row(QLabel("Output folder"), self.aax_outdir_edit, outdir_btn, stretch_index=1))

        self.chain_check = QCheckBox("Then clean profanity from each converted MP3")
        self.chain_check.setToolTip(
            "After converting, run every new MP3 through the cleaner using the\n"
            "settings on the Clean Audio tab. Produces <name>-clean.mp3 alongside it\n"
            "(or in the Clean Audio tab's output folder, if one is set)."
        )
        self.chain_check.setChecked(True)
        lay.addWidget(self.chain_check)

        self.preview_btn = QPushButton("Preview Info")
        self.convert_btn = QPushButton("Convert")
        self.convert_btn.setDefault(True)
        self.convert_btn.setProperty("primary", True)
        self.preview_btn.clicked.connect(lambda: self._start_convert(info_only=True))
        self.convert_btn.clicked.connect(lambda: self._start_convert(info_only=False))
        lay.addLayout(_row(self.preview_btn, self.convert_btn))

        lay.addWidget(LogoWidget(LOGO_DARK_PATH), stretch=1)
        return tab

    # ── Clean tab (AB-CLEANER) ───────────────────────────────────────────────

    def _build_clean_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)

        self.audio_edit = QLineEdit()
        self.audio_edit.setPlaceholderText("Path to audiobook file")
        audio_btn = QPushButton("Browse…")
        audio_btn.clicked.connect(self._pick_audio_file)
        lay.addLayout(_row(QLabel("Audio File"), self.audio_edit, audio_btn, stretch_index=1))

        self.model_combo = QComboBox()
        self.model_combo.addItems(MODELS)
        self.model_combo.setCurrentText("medium.en")
        self.lang_edit = QLineEdit("en")
        self.lang_edit.setFixedWidth(60)
        lay.addLayout(_row(QLabel("Whisper Model"), self.model_combo, QLabel("Language"), self.lang_edit,
                           stretch_index=1))

        self.padding_spin = QDoubleSpinBox()
        self.padding_spin.setRange(0.0, 0.5)
        self.padding_spin.setSingleStep(0.01)
        self.padding_spin.setDecimals(2)
        self.padding_spin.setValue(0.08)
        padding_row = _row(QLabel("Silence padding (seconds)"), self.padding_spin)
        padding_row.addStretch(1)
        lay.addLayout(padding_row)

        lay.addWidget(QLabel("Extra words to censor"))
        self.words_edit = QLineEdit()
        self.words_edit.setPlaceholderText("damn, hell, crap  (comma-separated)")
        lay.addWidget(self.words_edit)

        self.wordlist_edit = QLineEdit()
        self.wordlist_edit.setPlaceholderText("Custom word list (.txt, one word per line)")
        self.wordlist_edit.setReadOnly(True)
        wordlist_btn = QPushButton("Choose…")
        wordlist_btn.clicked.connect(self._pick_wordlist)
        wordlist_clear_btn = QPushButton("Clear")
        wordlist_clear_btn.clicked.connect(self.wordlist_edit.clear)
        lay.addLayout(_row(self.wordlist_edit, wordlist_btn, wordlist_clear_btn, stretch_index=0))

        self.bundled_check = QCheckBox("Use bundled word list (profanity_wordlist.txt)")
        self.bundled_check.setChecked(True)
        lay.addWidget(self.bundled_check)

        self.no_defaults_check = QCheckBox("Disable built-in word list")
        self.report_check = QCheckBox("Save report file")
        self.report_check.setChecked(True)
        lay.addLayout(_row(self.no_defaults_check, self.report_check))

        self.clean_outdir_edit = QLineEdit()
        self.clean_outdir_edit.setPlaceholderText("Default: same folder as audio file")
        outdir_btn = QPushButton("Browse…")
        outdir_btn.clicked.connect(lambda: self._pick_folder_into(self.clean_outdir_edit))
        lay.addLayout(_row(QLabel("Output folder"), self.clean_outdir_edit, outdir_btn, stretch_index=1))

        self.clean_btn = QPushButton("Clean Audio")
        self.clean_btn.setProperty("primary", True)
        self.clean_btn.clicked.connect(self._start_clean)
        lay.addWidget(self.clean_btn)

        lay.addWidget(LogoWidget(LOGO_DARK_PATH), stretch=1)
        return tab

    # ── log helpers ──────────────────────────────────────────────────────────

    def _set_log(self, text: str) -> None:
        self.log_edit.setPlainText(text)

    def _append_log(self, text: str) -> None:
        self.log_edit.moveCursor(self.log_edit.textCursor().MoveOperation.End)
        self.log_edit.insertPlainText(text)
        self.log_edit.moveCursor(self.log_edit.textCursor().MoveOperation.End)

    def _on_line(self, line: str) -> None:
        if line.startswith(OUTPUT_MARKER):
            self._converted.append(Path(line[len(OUTPUT_MARKER):].strip()))
            return
        if line.startswith(PROGRESS_MARKER):
            self._on_progress(line[len(PROGRESS_MARKER):].rstrip("\n").split("\t"))
            return
        if line.lstrip().startswith("└─"):
            return          # per-10% / per-segment ETA lines — the ring shows this now
        self._append_log(line)

    def _on_progress(self, fields: list[str]) -> None:
        name, pct, eta, item = (fields + ["", "-1", "-1", ""])[:4]
        if self._job_kind == "clean" and self._clean_pos[1] > 1:
            item = f"{self._clean_pos[0]}/{self._clean_pos[1]}"
        title = name + (f" · {item.replace('/', ' of ')}" if item else "")
        try:
            pct_v, eta_v = float(pct), float(eta)
        except ValueError:
            pct_v, eta_v = -1.0, -1.0
        if pct_v < 0:
            self.ring.set_busy(title)
        else:
            detail = f"~{_short_eta(eta_v)} left" if eta_v >= 0 and pct_v < 100 else ""
            self.ring.set_value(pct_v, title, detail)

    # ── pickers ──────────────────────────────────────────────────────────────

    def _pick_aax_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select .aax file(s)", filter="Audible Files (*.aax)")
        if paths:
            self.inputs_edit.setPlainText("\n".join(paths))

    def _pick_aax_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select folder of .aax files")
        if path:
            self.inputs_edit.setPlainText(path)

    def _pick_audio_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select audio file", filter=AUDIO_FILTER)
        if path:
            self.audio_edit.setText(path)

    def _pick_wordlist(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select word list", filter="Text Files (*.txt)")
        if path:
            self.wordlist_edit.setText(path)
            # The bundled list takes precedence when checked, so picking a
            # custom list switches it off rather than being silently ignored.
            self.bundled_check.setChecked(False)

    def _pick_folder_into(self, edit: QLineEdit) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select output folder")
        if path:
            edit.setText(path)

    # ── activation bytes ─────────────────────────────────────────────────────

    def _save_bytes(self) -> None:
        b = self.bytes_edit.text().strip().lower()
        if not b:
            self.bytes_status.setText("Enter your activation bytes first.")
            return
        cfg = aax_convert.load_config()
        cfg["activation_bytes"] = b
        aax_convert.save_config(cfg)
        self.bytes_status.setText(f"Saved to {aax_convert.CONFIG_PATH}")

    # ── command builders ─────────────────────────────────────────────────────

    def _build_clean_job(self, input_path: Path) -> tuple[list[str], Path]:
        """Build the cleaner command for one file from the Clean tab's settings.
        Raises ValueError with a user-facing message on bad settings."""
        stem = input_path.stem
        if stem.endswith("-clean"):
            stem = stem[:-6]

        outdir_val = self.clean_outdir_edit.text().strip()
        if outdir_val:
            out_dir = Path(outdir_val).expanduser()
            if not out_dir.is_dir():
                raise ValueError(f"ERROR: Clean output folder not found:\n  {out_dir}")
        else:
            out_dir = input_path.parent

        output_path = out_dir / f"{stem}-clean{input_path.suffix}"
        args = [
            str(input_path),
            "--output", str(output_path),
            "--model", self.model_combo.currentText(),
            "--language", self.lang_edit.text().strip() or "en",
            "--padding", str(self.padding_spin.value()),
            "--cache-dir", str(out_dir),
        ]
        words_val = self.words_edit.text().strip()
        if words_val:
            args += ["--words", words_val]
        if self.bundled_check.isChecked() and BUNDLED_WORDLIST.exists():
            args += ["--wordlist", str(BUNDLED_WORDLIST)]
        elif self.wordlist_edit.text().strip():
            args += ["--wordlist", self.wordlist_edit.text().strip()]
        if self.no_defaults_check.isChecked():
            args += ["--no-defaults"]
        if self.report_check.isChecked():
            args += ["--report"]
        return worker_command("clean", args), output_path

    # ── job control ──────────────────────────────────────────────────────────

    def _busy(self) -> bool:
        return self._worker is not None

    def _set_running(self, running: bool, status: str) -> None:
        for b in (self.preview_btn, self.convert_btn, self.clean_btn):
            b.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        if running:
            self.reveal_btn.setEnabled(False)
            self.ring.set_busy("Starting")
        else:
            self.ring.finish(status)
        self.status_label.setText(status)

    def _run(self, kind: str, cmd: list[str]) -> None:
        self._job_kind = kind
        log.info(f"Job started [{kind}]: {' '.join(cmd[1:])}")
        self._worker = JobWorker(cmd)
        self._worker.line_received.connect(self._on_line)
        self._worker.finished_job.connect(self._on_job_finished)
        self._worker.start()

    def _start_convert(self, info_only: bool) -> None:
        if self._busy():
            return

        paths = [ln.strip() for ln in self.inputs_edit.toPlainText().splitlines() if ln.strip()]
        if not paths:
            self._set_log("Add at least one .aax file or folder first.")
            return
        missing = [p for p in paths if not Path(p).expanduser().exists()]
        if missing:
            self._set_log("ERROR: Path(s) not found:\n  " + "\n  ".join(missing))
            return

        self._chain_clean = self.chain_check.isChecked() and not info_only
        if self._chain_clean:
            # Validate the Clean tab's settings up front rather than after a
            # multi-hour conversion.
            try:
                self._build_clean_job(Path("/tmp/probe.mp3"))
            except ValueError as e:
                self._set_log(str(e))
                return

        args = [*paths]
        bytes_val = self.bytes_edit.text().strip()
        if bytes_val:
            args += ["--bytes", bytes_val]
        outdir_val = self.aax_outdir_edit.text().strip()
        if outdir_val:
            args += ["--output-dir", outdir_val]
        if info_only:
            args += ["--info"]
        else:
            args += ["--bitrate", self.bitrate_combo.currentText()]

        out_dir = Path(outdir_val).expanduser() if outdir_val else Path(paths[0]).expanduser()
        if out_dir.is_file():
            out_dir = out_dir.parent
        self._reveal_target, self._reveal_select = out_dir, False

        self._converted = []
        self._clean_queue = []
        self._clean_results = []
        self._set_log("Starting…\n")
        self._set_running(True, "Reading file info…" if info_only else "Converting…")
        self._run("aax", worker_command("aax", args))

    def _start_clean(self) -> None:
        if self._busy():
            return

        audio_val = self.audio_edit.text().strip()
        if not audio_val:
            self._set_log("Select an audio file first.")
            return
        input_path = Path(audio_val).expanduser()
        if not input_path.is_file():
            self._set_log(f"ERROR: Audio file not found:\n  {input_path}")
            return
        try:
            cmd, output_path = self._build_clean_job(input_path)
        except ValueError as e:
            self._set_log(str(e))
            return

        self._chain_clean = False
        self._clean_queue = [(input_path, cmd, output_path)]
        self._clean_results = []
        self._set_log("Starting…\n")
        self._next_clean()

    def _next_clean(self) -> None:
        input_path, cmd, output_path = self._clean_queue.pop(0)
        self._current_clean = (input_path, output_path)
        total = len(self._clean_results) + len(self._clean_queue) + 1
        n = len(self._clean_results) + 1
        prefix = f"Cleaning {n}/{total}: " if total > 1 else "Cleaning: "
        self._clean_pos = (n, total)
        self._set_running(True, prefix + input_path.name)
        self._run("clean", cmd)

    def _on_job_finished(self, returncode: int) -> None:
        cancelled = self._worker.cancelled
        # finished_job is emitted from inside run(), just before the worker
        # thread actually exits — wait() blocks until it truly has, so
        # dropping the last reference below can't race Qt's own teardown
        # and abort with "QThread: Destroyed while thread is still running".
        self._worker.wait()
        self._worker = None

        if cancelled:
            self._clean_queue = []
            self._append_log("\n✗ Cancelled.\n")
            self._set_running(False, "Cancelled")
            return

        if self._job_kind == "aax":
            self._after_convert(returncode)
        else:
            self._after_clean(returncode)

    def _after_convert(self, returncode: int) -> None:
        if returncode != 0:
            log.error("Convert job failed.")
            self._append_log(f"\n✗ Something went wrong — see the log above or {LOG_PATH}\n")
            self._set_running(False, "Failed")
            if self._converted:
                self.reveal_btn.setEnabled(True)
            return

        if not self._chain_clean:
            self._append_log("\n✓ Done!\n")
            self._set_running(False, "Done")
            self.reveal_btn.setEnabled(True)
            return

        if not self._converted:
            self._append_log("\n✓ Conversion done, but no output files were reported — nothing to clean.\n")
            self._set_running(False, "Done")
            self.reveal_btn.setEnabled(True)
            return

        try:
            self._clean_queue = [(p, *self._build_clean_job(p)) for p in self._converted]
        except ValueError as e:
            self._append_log(f"\n{e}\n")
            self._set_running(False, "Failed")
            return
        self._append_log(f"\n✓ Conversion done — cleaning {len(self._clean_queue)} file(s)…\n")
        self._next_clean()

    def _after_clean(self, returncode: int) -> None:
        input_path, output_path = self._current_clean
        if returncode == 0 and output_path.exists():
            self._clean_results.append((output_path, "cleaned"))
            self._append_log(f"\n✓ Cleaned → {output_path}\n")
        elif returncode == 0:
            # ab_cleaner exits 0 without writing a file when nothing was flagged.
            self._clean_results.append((input_path, "no-hits"))
            self._append_log(f"\n✓ No profanity found in {input_path.name} — no cleaned file written.\n")
        else:
            log.error(f"Clean job failed: {input_path}")
            self._clean_results.append((input_path, "failed"))
            self._append_log(f"\n✗ Cleaning {input_path.name} failed — see the log above or {LOG_PATH}\n")

        if self._clean_queue:
            self._next_clean()
            return

        failed  = sum(1 for _, s in self._clean_results if s == "failed")
        cleaned = [p for p, s in self._clean_results if s == "cleaned"]
        if len(self._clean_results) > 1:
            self._append_log(
                f"\nFinished — {len(cleaned)} cleaned, "
                f"{sum(1 for _, s in self._clean_results if s == 'no-hits')} had nothing to mute, "
                f"{failed} failed.\n"
            )
        if cleaned:
            self._reveal_target, self._reveal_select = cleaned[-1], True
        elif not self._chain_clean:
            self._reveal_target, self._reveal_select = None, False
        self._set_running(False, "Failed" if failed and not cleaned else "Done")
        self.reveal_btn.setEnabled(self._reveal_target is not None)

    def _cancel(self) -> None:
        if self._worker is not None:
            self.status_label.setText("Cancelling…")
            self._worker.cancel()

    def _reveal(self) -> None:
        target = self._reveal_target
        if target is None or not target.exists():
            return
        if self._reveal_select:
            subprocess.run(["open", "-R", str(target)])
        else:
            subprocess.run(["open", str(target)])

    def closeEvent(self, event) -> None:
        if self._worker is not None:
            self._clean_queue = []
            self._worker.cancel()
            if not self._worker.wait(5000):
                self._worker.cancel(hard=True)
                self._worker.wait()
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    apply_theme(app)
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
