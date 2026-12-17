import os
import sys
from pathlib import Path

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def resource(name):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name


def main():
    from core.updates import activate_wheels
    activate_wheels()
    from core.util import add_tools_path, open_log
    open_log()
    add_tools_path()
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Aloosiee.vgrab")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("vgrab")
    app.setOrganizationName("vgrab")
    icon = QIcon(str(resource("icon.ico")))
    app.setWindowIcon(icon)
    from app.window import MainWindow
    w = MainWindow(icon)
    w.show()
    links = [a for a in sys.argv[1:] if "://" in a]
    if links:
        w.queue_links(links)
    return app.exec()
