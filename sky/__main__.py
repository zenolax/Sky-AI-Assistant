"""Starts Sky. One copy at a time: starting it again just calls the one that's running."""
from __future__ import annotations

import ctypes
import gc
import logging
import os
import re
import sys
import threading
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]
    from .config import HOME, Settings, set_up_log
    set_up_log("--debug" in args)
    log = logging.getLogger("sky")
    sys.excepthook = lambda *e: log.error("crash", exc_info=e)
    threading.excepthook = lambda a: log.error("crash in %s", a.thread and a.thread.name, exc_info=(a.exc_type, a.exc_value, a.exc_traceback))

    if sys.platform == "win32":
        from .hands.windows import make_dpi_aware
        make_dpi_aware()
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Sky")
    if "--take-over" in args:           # an update puts itself in the place of the old version
        from .updates import take_over
        here, pid = args[args.index("--take-over") + 1:][:2]
        return 0 if take_over(Path(here), int(pid)) else 1
    if "--check" in args:
        from .doctor import check_to_file
        return check_to_file(Settings.load())

    call = OnlyOne()
    if call.taken:
        return 0
    first_run = not (HOME / "settings.json").exists()
    settings = Settings.load()

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    hear_qt(log)
    find_plugins(QApplication)
    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("Sky")
    qt.setQuitOnLastWindowClosed(False)
    from .app import App
    from .face import theme
    from .face.tray import Tray, icon
    theme.dress(settings.hue, settings.vivid)
    qt.setWindowIcon(icon(look_as=settings.tray_as))
    app = App(settings)
    tray = Tray(app)
    tray.show()
    call.listen(lambda: app.ui(app.summon))
    app.start(first_run)
    sys.setswitchinterval(.001)     # the picture must never wait for a thread that is busy listening or thinking
    gc.collect()
    gc.freeze()                     # what is here now stays, so there is no need to look through it again and again
    gc.set_threshold(20_000, 20, 50)
    qt.aboutToQuit.connect(tray.hide)
    if "--settings" in args:
        QTimer.singleShot(400, app.open_settings)
    if "--update-failed" in args:
        QTimer.singleShot(400, app.update_failed)
    log.info("started")
    code = qt.exec()
    log.info("stopped")
    logging.shutdown()
    os._exit(code)      # a hung program we were reading must not keep us alive


def find_plugins(qt) -> None:
    """Qt loses its own plugins when there is a comma in the name of a folder above them, and then nothing starts."""
    import PySide6
    plugins = Path(PySide6.__file__).parent / "plugins"
    if plugins.is_dir():
        qt.addLibraryPath(str(plugins))


def hear_qt(log: logging.Logger) -> None:
    """What Qt complains about goes to the log, and each thing only once: some of it would come with every picture."""
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    said: set[str] = set()

    def hear(kind, _where, text: str) -> None:
        what = re.sub(r"\d+", "", text or "")
        if kind not in (QtMsgType.QtDebugMsg, QtMsgType.QtInfoMsg) and what not in said and len(said) < 50:
            said.add(what)
            log.warning("Qt: %s", text[:400])
    qInstallMessageHandler(hear)


class OnlyOne:
    """A named Windows event. The first copy waits on it; later copies ring it and leave."""

    def __init__(self) -> None:
        self.taken, self._event = False, None
        if sys.platform != "win32":
            return
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateEventW.restype = ctypes.c_void_p
        k.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        k.SetEvent.argtypes = [ctypes.c_void_p]
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._kernel = k
        self._event = k.CreateEventW(None, 0, 0, "Local\\SkySummon")
        if ctypes.get_last_error() == 183:      # it already exists
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            k.SetEvent(self._event)
            self.taken = True

    def listen(self, on_call) -> None:
        if self._event is None:
            return

        def wait() -> None:
            while self._kernel.WaitForSingleObject(self._event, 0xFFFFFFFF) == 0:
                on_call()
        threading.Thread(target=wait, name="only one", daemon=True).start()


if __name__ == "__main__":
    sys.exit(main())
