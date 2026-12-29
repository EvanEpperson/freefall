"""Ember Glass — Freefall's compact Windows companion.

Run with the project's .venv-ember python. The Qt window is only a shell around
the real Freefall brain in runner.py and local voice input in voice.py.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import logging.handlers
import os
import sys
import time
from pathlib import Path

# QtWebEngine needs this before QApplication is created.
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QPainter, QPixmap, QRadialGradient
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QVBoxLayout, QWidget

from ember_glass import __version__
from ember_glass.foreground import ForegroundTracker
from ember_glass.runner import EmberRunner
from ember_glass.usage import UsageClient
from ember_glass.voice import VoiceController

log = logging.getLogger("ember_glass.app")
WINDOW_WIDTH = 448
LOG_DIR = Path.home() / ".freefall" / "logs"


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fileh = logging.handlers.RotatingFileHandler(LOG_DIR / "ember-glass.log", maxBytes=512_000, backupCount=2, encoding="utf-8")
    fileh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(fileh)
    if sys.stderr is not None:
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        root.addHandler(stream)
    # httpx logs full request URLs at INFO; keep our own compact records only.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


class Bridge(QObject):
    """QWebChannel object available to the local page as freefall.*"""

    state = Signal(str)
    height_changed = Signal(int)

    def __init__(self, controller: "EmberController"):
        super().__init__()
        self.controller = controller
        controller.state_out.connect(self.state)

    @Slot()
    def ready(self) -> None:
        self.controller.push_state()

    @Slot(str, result=bool)
    def start_task(self, text: str) -> bool:
        return self.controller.start_task(text)

    @Slot(result=bool)
    def toggle_voice(self) -> bool:
        return self.controller.voice.toggle()

    @Slot()
    def cancel_voice(self) -> None:
        self.controller.voice.cancel_recording()

    @Slot(str, result=bool)
    def set_mode(self, mode: str) -> bool:
        return self.controller.runner.set_mode(mode)

    @Slot(bool)
    def set_auto(self, enabled: bool) -> None:
        self.controller.runner.set_auto(enabled)

    @Slot()
    def stop(self) -> None:
        self.controller.runner.stop()

    @Slot()
    def reset(self) -> None:
        self.controller.runner.reset()

    @Slot(str, bool)
    def resolve_confirm(self, cid: str, allow: bool) -> None:
        self.controller.resolve_confirm(cid, allow)

    @Slot()
    def drag_start(self) -> None:
        self.controller.drag_start()

    @Slot()
    def drag_move(self) -> None:
        self.controller.drag_move()

    @Slot()
    def drag_end(self) -> None:
        self.controller.drag_end()

    @Slot(int)
    def ui_height(self, height: int) -> None:
        self.height_changed.emit(int(height))

    @Slot()
    def quit(self) -> None:
        QApplication.quit()


class EmberController(QObject):
    state_out = Signal(str)
    _runner_changed = Signal()

    def __init__(self, hotkeys: bool = True):
        super().__init__()
        self.window: EmberWindow | None = None
        self._closed = False
        self._drag_cursor = None
        self._drag_origin = None
        self._hot_down = False
        self._hot_active = False
        self._hot_started = 0.0
        self._hot_enabled = bool(hotkeys and sys.platform == "win32")
        self._tick_no = 0
        self.usage_client = UsageClient()
        self._usage = self.usage_client.read()
        self.voice = VoiceController("base.en")
        # The last other app the person had in front. Live key/text input is
        # sent back there after Ember is used to ask or listen.
        self._foreground = ForegroundTracker()
        self.runner = EmberRunner(self._runner_change, focus_target=self.restore_target)
        # Cross-thread signal: the runtime thread only emits; Qt delivers on GUI thread.
        self._runner_changed.connect(self.push_state, Qt.ConnectionType.QueuedConnection)
        self.voice.changed.connect(self.push_state)
        self.voice.transcript.connect(self._on_transcript)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._usage_timer = QTimer(self)
        self._usage_timer.setInterval(750)
        self._usage_timer.timeout.connect(self._poll_usage)
        self._usage_timer.start()

    def _runner_change(self) -> None:
        if not self._closed:
            self._runner_changed.emit()

    def _on_transcript(self, text: str, auto_submit: bool) -> None:
        submitted = False
        if text:
            ready = auto_submit and not self.runner.busy
            if ready and self.runner.snapshot()["live"] and not self.restore_target():
                self.voice._message = "I couldn’t bring your previous app back to the front. Click it, then press Enter to try again."
            elif ready and self.runner.start(text):
                submitted = True
                log.info("voice transcript auto-started task chars=%s", len(text))
            else:
                self.voice._message = "Voice heard you. Press Enter when you’re ready to run it."
        self.voice._last_submitted = submitted
        # The live path already used any reservation above. A clip that did
        # not start a live task must never re-focus an old address bar later.
        self._foreground.forget_focus()
        self.push_state()

    def snapshot(self) -> dict:
        snap = self.runner.snapshot()
        snap["voice"] = self.voice.state()
        snap["usage"] = dict(self._usage)
        snap["version"] = __version__
        return snap

    def _poll_usage(self) -> None:
        """Pick up completed model calls and the bridge's idle reset."""
        if self._closed:
            return
        usage = self.usage_client.read()
        if usage != self._usage:
            self._usage = usage
            self.push_state()

    @Slot()
    def push_state(self) -> None:
        if self._closed:
            return
        try:
            self.state_out.emit(json.dumps(self.snapshot(), ensure_ascii=False, separators=(",", ":")))
        except RuntimeError:
            pass

    def restore_target(self) -> bool:
        """Give keyboard focus back to the other app the person was using."""
        ok = self._foreground.restore()
        if not ok and self._foreground.remembered:
            log.warning("could not restore the previously foreground app")
        return ok

    def resolve_confirm(self, cid: str, allow: bool) -> None:
        if allow:
            # Clicking Allow in Ember must not make Ember the target of the
            # keystrokes the person just approved.
            self.restore_target()
        self.runner.resolve_confirm(cid, allow)

    def start_task(self, text: str) -> bool:
        if self.voice.state()["status"] != "idle":
            return False
        # Typed requests arrive after the person chose Ember themselves; any
        # earlier push-to-talk caret reservation is not theirs to reuse.
        self._foreground.forget_focus()
        if self.runner.snapshot()["live"] and not self.restore_target():
            self._foreground.observe()
            if self._foreground.remembered:
                self.voice._message = "I couldn’t bring your previous app back to the front. Click it once, then press Enter."
                self.push_state()
                return False
        return self.runner.start(text)

    def drag_start(self) -> None:
        from PySide6.QtGui import QCursor
        if self.window is not None:
            self._drag_cursor = QCursor.pos()
            self._drag_origin = self.window.pos()

    def drag_move(self) -> None:
        from PySide6.QtGui import QCursor
        if self.window is not None and self._drag_cursor is not None and self._drag_origin is not None:
            delta = QCursor.pos() - self._drag_cursor
            self.window.move(self._drag_origin + delta)

    def drag_end(self) -> None:
        self._drag_cursor = None
        self._drag_origin = None

    def _tick(self) -> None:
        self._tick_no += 1
        self._foreground.observe()
        if self._hot_enabled:
            self._poll_ptt()
        if self.runner.busy or self.voice.state()["status"] == "listening":
            # Ten timer refreshes a second for elapsed seconds, and a little
            # more responsiveness for the push-to-talk release edge.
            if self._tick_no % 2 == 0:
                self.push_state()

    def _poll_ptt(self) -> None:
        """Global hold-to-talk for Ctrl + Space without swallowing keys."""
        try:
            user32 = ctypes.windll.user32
            ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
            space = bool(user32.GetAsyncKeyState(0x20) & 0x8000)
            down = ctrl and space
            if down and not self._hot_down:
                self._hot_down = True
                if not self.runner.busy and self.voice.state()["status"] in ("idle", "error"):
                    # Capture the user's app and native caret before Ember
                    # comes forward to listen. Only the verified omnibox
                    # element can be given focus back later.
                    self._foreground.remember_focus()
                    self._hot_started = time.monotonic()
                    self._hot_active = self.voice.start_recording("ptt")
                    if self._hot_active and self.window is not None:
                        self.window.present()
                else:
                    self._hot_active = False
            elif not down and self._hot_down:
                self._hot_down = False
                held = time.monotonic() - self._hot_started
                if self._hot_active and self.voice.state()["status"] == "listening":
                    if held < 0.22:
                        # Brush against the shortcut, or Ctrl+Space as IME:
                        # discard this tiny clip instead of transcribing it.
                        self.voice.cancel_recording()
                        self.voice._message = "Hold Ctrl + Space while you speak, then release to send."
                    else:
                        self.voice.stop_recording()
                self._hot_active = False
        except Exception:
            self._hot_enabled = False
            log.exception("global push-to-talk disabled after error")

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._usage_timer.stop()
        self.voice.shutdown()
        self.runner.close()


def make_tray_icon() -> QIcon:
    # The same ember seed as the UI and Start Menu shortcut. Keep a drawn
    # fallback so a missing asset never prevents the window from opening.
    icon_path = Path(__file__).resolve().parent / "assets" / "ember.ico"
    if icon_path.is_file():
        icon = QIcon(str(icon_path))
        if not icon.isNull():
            return icon
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QRadialGradient(23, 20, 46)
    grad.setColorAt(0.0, QColor("#ffc17d"))
    grad.setColorAt(0.45, QColor("#ff7d48"))
    grad.setColorAt(1.0, QColor("#e84a20"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    p.drawEllipse(6, 6, 52, 52)
    p.setBrush(QColor(255, 246, 225, 95))
    p.drawEllipse(20, 15, 10, 6)
    p.end()
    return QIcon(pix)


class EmberWindow(QWidget):
    def __init__(self, controller: EmberController):
        super().__init__()
        self.controller = controller
        self._allow_close = False
        controller.window = self
        self.setWindowTitle("Freefall")
        self.setWindowIcon(make_tray_icon())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFixedSize(WINDOW_WIDTH, 610)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.view = QWebEngineView(self)
        self.view.setStyleSheet("background: transparent;")
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        page = self.view.page()
        page.setBackgroundColor(Qt.GlobalColor.transparent)
        self.channel = QWebChannel(self)
        self.bridge = Bridge(controller)
        self.channel.registerObject("freefall", self.bridge)
        page.setWebChannel(self.channel)
        self.bridge.height_changed.connect(self.fit_height)
        page.loadFinished.connect(self._loaded)
        layout.addWidget(self.view)
        self._place_initially()
        self.view.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parent / "ui" / "index.html")))
        self._tray = None
        self._setup_tray()

    def _place_initially(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(geo.right() - WINDOW_WIDTH - 28, geo.top() + 24)

    def _loaded(self, ok: bool) -> None:
        log.info("ui loaded ok=%s", ok)
        if not ok:
            return
        # Ask for a state once the page's JavaScript is ready.
        QTimer.singleShot(80, lambda: self.view.page().runJavaScript("window.__emberCallForTest && window.__emberCallForTest('ready')"))

    @Slot(int)
    def fit_height(self, app_height: int) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        max_h = screen.availableGeometry().height() - 32 if screen else 900
        target = max(380, min(int(app_height) + 48, max_h))
        if target != self.height() or self.width() != WINDOW_WIDTH:
            self.setFixedSize(WINDOW_WIDTH, target)

    def present(self) -> None:
        self.show()
        self.raise_()

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        tray.setIcon(make_tray_icon())
        tray.setToolTip("Freefall — Ember Glass")
        menu = QMenu(self)
        show = QAction("Show Freefall", self)
        show.triggered.connect(self.present)
        hide = QAction("Hide", self)
        hide.triggered.connect(self.hide)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self.quit_app)
        menu.addAction(show)
        menu.addAction(hide)
        menu.addSeparator()
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(self._tray_activated)
        tray.show()
        self._tray, self._tray_menu = tray, menu

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.isVisible():
                self.hide()
            else:
                self.present()

    def quit_app(self) -> None:
        self._allow_close = True
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self._tray is not None and not self._allow_close:
            event.ignore()
            self.hide()
        else:
            event.accept()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ember-glass", description="Freefall Ember Glass Windows companion")
    parser.add_argument("--no-hotkeys", action="store_true", help="disable global Ctrl+Space push-to-talk")
    parser.add_argument("--version", action="store_true")
    args, unknown = parser.parse_known_args(argv)
    if args.version:
        print("Ember Glass " + __version__)
        return 0
    setup_logging()
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0]] + unknown)
    app.setApplicationName("Freefall Ember Glass")
    app.setApplicationDisplayName("Freefall")
    app.setWindowIcon(make_tray_icon())
    controller = EmberController(hotkeys=not args.no_hotkeys)
    window = EmberWindow(controller)
    app.aboutToQuit.connect(controller.shutdown)
    window.present()
    log.info("Ember Glass %s started", __version__)
    code = app.exec()
    log.info("Ember Glass stopped code=%s", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
