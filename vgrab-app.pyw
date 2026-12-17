import faulthandler
import sys
import time
import traceback


def _crash_dir():
    from core.util import LOGS
    LOGS.mkdir(parents=True, exist_ok=True)
    return LOGS


if __name__ == "__main__":
    try:
        _fh = open(_crash_dir() / "crash-native.txt", "a", encoding="utf-8")
        faulthandler.enable(_fh)
    except Exception:
        _fh = None
    try:
        from app.main import main
        code = main()
    except SystemExit:
        raise
    except BaseException:
        text = traceback.format_exc()
        try:
            with open(_crash_dir() / "crash.txt", "a", encoding="utf-8") as f:
                f.write(f"==== {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
        except Exception:
            pass
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "vgrab hit an error and has to close.\n\n" + text[-1500:], "vgrab", 0x10)
        except Exception:
            pass
        code = 1
    sys.exit(code)
