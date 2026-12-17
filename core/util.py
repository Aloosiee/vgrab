import html
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FROZEN = bool(getattr(sys, "frozen", False))
HOME_OVERRIDE = os.environ.get("VGRAB_HOME")
if HOME_OVERRIDE:
    DATA = Path(HOME_OVERRIDE)
elif FROZEN:
    DATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "vgrab"
else:
    DATA = ROOT
LOGS = DATA / "logs"
INCOMPLETE_TAG = "incomplete on server: "
VIDEO_EXTS = (".mp4", ".mkv", ".m4a")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_COLORS = {"red": "31", "green": "32", "yellow": "33", "cyan": "36", "gray": "90"}
_log = None
_color = False
_sink = None
_asker = None
CANCEL = threading.Event()


class Cancelled(KeyboardInterrupt):
    pass


def add_tools_path():
    tools = DATA / "tools"
    if tools.is_dir() and str(tools) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(tools) + os.pathsep + os.environ.get("PATH", "")


def check_cancel():
    if CANCEL.is_set():
        raise Cancelled()


def set_hooks(sink=None, asker=None):
    global _sink, _asker
    _sink, _asker = sink, asker


def open_log():
    global _log
    LOGS.mkdir(parents=True, exist_ok=True)
    for f in sorted(LOGS.glob("run-*.txt"))[:-30]:
        try:
            f.unlink()
        except OSError:
            pass
    if _log is None:
        _log = open(LOGS / time.strftime("run-%Y%m%d-%H%M%S.txt"), "a", encoding="utf-8")


def setup_console():
    global _color
    if os.name == "nt":
        os.system("")
    for s in (sys.stdout, sys.stderr):
        try:
            if s.isatty():
                s.reconfigure(errors="replace")
            else:
                s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    _color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    open_log()


def say(text="", color=None, end="\n"):
    text = str(text)
    if _log and end == "\n":
        _log.write(text + "\n")
        _log.flush()
    if _sink:
        _sink("line", text, color)
        return
    if color and _color:
        print(f"\x1b[{_COLORS[color]}m{text}\x1b[0m", end=end, flush=True)
    else:
        print(text, end=end, flush=True)


def status(text, pct=None):
    if _sink:
        _sink("status", text, pct)
        return
    if not sys.stdout.isatty():
        return
    width = 110
    line = text if len(text) <= width else text[: width - 3] + "..."
    print("\r" + line.ljust(width), end="", flush=True)


def end_status():
    if _sink:
        _sink("status", "", None)
        return
    if not sys.stdout.isatty():
        return
    print("\r" + " " * 110 + "\r", end="", flush=True)


def item_progress(n, total, label):
    if _sink:
        _sink("item", label, (n, total))


def log_file(name, text):
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / name, "a", encoding="utf-8") as f:
        f.write(text)


def save_debug(name, text):
    LOGS.mkdir(parents=True, exist_ok=True)
    (LOGS / name).write_text(text, encoding="utf-8")
    return LOGS / name


def ask_yes(question, default=False):
    if _asker:
        return _asker(question, default)
    if not sys.stdin or not sys.stdin.isatty():
        return default
    hint = "[Y/n]" if default else "[y/N]"
    try:
        ans = input(f"{question} {hint} ").strip().lower()
    except EOFError:
        return default
    if not ans:
        return default
    return ans in ("y", "yes")


def clean_text(fragment):
    t = re.sub(r"<[^>]+>", " ", fragment or "")
    t = html.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


def safe_name(name, limit=80):
    name = name or "untitled"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    if len(name) > limit:
        name = name[:limit].strip().rstrip(". ")
    if not name:
        name = "untitled"
    if name.split(".")[0].upper() in _RESERVED:
        name += "_"
    return name


def clock(seconds):
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def listed_seconds(text):
    t = clean_text(text)
    m = re.search(r"(\d+):(\d+):(\d+)", t)
    if m:
        return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
    m = re.search(r"\b(\d+):(\d\d)\b", t)
    if m:
        return int(m[1]) * 60 + int(m[2])
    return 0


def num(value):
    s = str(value or "").strip()
    m = re.fullmatch(r"(\d+)/(\d+)", s)
    if m:
        return int(m[1]) / int(m[2]) if int(m[2]) else 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def fmt_num(x):
    return f"{x:.6f}".rstrip("0").rstrip(".")


def size_text(n):
    if n >= 1 << 30:
        return f"{n / (1 << 30):.2f} GB"
    return f"{n / (1 << 20):.1f} MB"


def run(cmd, timeout=None):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          creationflags=NO_WINDOW)


def ffmpeg(args, show_stats=False, total=0.0, label="encoding"):
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    if show_stats:
        cmd += ["-nostats", "-progress", "pipe:1"]
    cmd += args
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE if show_stats else subprocess.DEVNULL, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    errs = []
    reader = threading.Thread(target=lambda: errs.append(p.stderr.read()), daemon=True)
    reader.start()
    try:
        if show_stats:
            last = 0.0
            for raw in p.stdout:
                if CANCEL.is_set():
                    p.kill()
                    break
                ln = raw.decode("utf-8", "replace").strip()
                if ln.startswith("out_time_us=") or ln.startswith("out_time_ms="):
                    try:
                        t = int(ln.split("=", 1)[1]) / 1e6
                    except ValueError:
                        continue
                    now = time.time()
                    if now - last < 0.5:
                        continue
                    last = now
                    if total > 0:
                        pct = min(100.0, 100.0 * t / total)
                        status(f"  {label}: {pct:5.1f}%  ({clock(t)} of {clock(total)})", pct)
                    else:
                        status(f"  {label}: {clock(t)}")
        while p.poll() is None:
            if CANCEL.is_set():
                p.kill()
            time.sleep(0.1)
    finally:
        if p.poll() is None:
            p.kill()
        reader.join(5)
        end_status()
    check_cancel()
    err = (errs[0] if errs else b"").decode("utf-8", "replace")
    if p.returncode != 0:
        log_file("ffmpeg-errors.txt", f"==== {time.strftime('%Y-%m-%d %H:%M:%S')}  exit {p.returncode}\n"
                 + subprocess.list2cmdline(cmd) + "\n" + err + "\n\n")
        tail = [ln for ln in err.strip().splitlines() if ln.strip()][-3:]
        if tail:
            say("  ffmpeg error (saved to the ffmpeg-errors log):", "red")
            for ln in tail:
                say("  " + ln.strip()[-200:], "red")
    return p.returncode


def ffprobe(args):
    return run(["ffprobe", "-v", "error"] + args).stdout


def page_title(text, fallback):
    for rx in (r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']*)', r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']og:title',
               r"<title[^>]*>([\s\S]*?)</title>"):
        m = re.search(rx, text, re.I)
        if m and clean_text(m[1]):
            t = clean_text(m[1])
            for sep in (" – ", " — ", " | ", " - "):
                i = t.rfind(sep)
                if i > 0:
                    t = t[:i]
                    break
            if t.strip():
                return t.strip()
    return fallback


def parse_items(spec, count):
    picked = set()
    for part in str(spec).replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a = int(a) if a else 1
            b = int(b) if b else count
            picked.update(range(a, b + 1))
        else:
            picked.add(int(part))
    return {i for i in picked if 1 <= i <= count}
