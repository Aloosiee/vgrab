import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .util import DATA, NO_WINDOW, run
from .version import APP_VERSION, BUNDLED_EJS, BUNDLED_YTDLP, REPO

LIB = DATA / "lib"
TOOLS = DATA / "tools"
UA = {"User-Agent": f"vgrab/{APP_VERSION}", "Accept": "application/json"}
PACKAGES = {"yt-dlp": ("yt_dlp", BUNDLED_YTDLP), "yt-dlp-ejs": ("yt_dlp_ejs", BUNDLED_EJS)}
COMPONENTS = {
    "ffmpeg": ("https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
               ("ffmpeg.exe", "ffprobe.exe")),
    "deno": ("https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip", ("deno.exe",)),
}


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)


def get_json(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, dest, progress=None, cancel=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            if cancel and cancel():
                raise InterruptedError("cancelled")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    part.replace(dest)
    return dest


def latest_release():
    data = get_json(f"https://api.github.com/repos/{REPO}/releases/latest")
    tag = data.get("tag_name") or ""
    asset = next((a for a in data.get("assets") or [] if a.get("name", "").lower().endswith(".exe")), None)
    return {
        "version": tag.lstrip("vV"),
        "page": data.get("html_url") or f"https://github.com/{REPO}/releases",
        "notes": data.get("body") or "",
        "installer": asset.get("browser_download_url") if asset else None,
        "installer_name": asset.get("name") if asset else None,
        "newer": vtuple(tag) > vtuple(APP_VERSION),
    }


def start_installer(path):
    subprocess.Popen([str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                     creationflags=0x00000008 | 0x00000200)


def _wheels(name):
    mod = PACKAGES[name][0]
    out = []
    for w in LIB.glob(f"{mod}-*.whl"):
        m = re.match(re.escape(mod) + r"-([\d.]+(?:\.post\d+|\.dev\d+)?)-", w.name)
        if m:
            out.append((vtuple(m[1]), m[1], w))
    return sorted(out)


def activate_wheels():
    used = {}
    for name, (mod, bundled) in PACKAGES.items():
        ws = _wheels(name)
        if ws and ws[-1][0] > vtuple(bundled):
            sys.path.insert(0, str(ws[-1][2]))
            used[name] = ws[-1][1]
    return used


def ytdlp_version():
    try:
        import yt_dlp.version as v
        return v.__version__
    except Exception:
        return "?"


def ejs_version():
    try:
        from importlib.metadata import version
        return version("yt-dlp-ejs")
    except Exception:
        try:
            import yt_dlp_ejs
            return getattr(yt_dlp_ejs, "__version__", "?")
        except Exception:
            return "?"


def update_packages(progress=None):
    results = {}
    current = {"yt-dlp": ytdlp_version(), "yt-dlp-ejs": ejs_version()}
    for name in PACKAGES:
        info = get_json(f"https://pypi.org/pypi/{name}/json")
        latest = info["info"]["version"]
        if vtuple(latest) <= vtuple(current.get(name, "0")):
            results[name] = (latest, False)
            continue
        files = info["releases"].get(latest) or info.get("urls") or []
        wheel = next((f for f in files if f.get("packagetype") == "bdist_wheel" and f["filename"].endswith("py3-none-any.whl")), None)
        if not wheel:
            results[name] = (latest, False)
            continue
        dest = LIB / wheel["filename"]
        download(wheel["url"], dest, (lambda d, t, n=name: progress(n, d, t)) if progress else None)
        for _, _, old in _wheels(name):
            if old != dest:
                try:
                    old.unlink()
                except OSError:
                    pass
        results[name] = (latest, True)
    return results


def tool_version(exe):
    path = shutil.which(exe)
    if not path:
        return None, None
    try:
        out = run([path, "-version" if exe != "deno" else "--version"], timeout=15).stdout or ""
    except Exception:
        return "?", path
    first = out.strip().splitlines()[0] if out.strip() else "?"
    m = re.search(r"version\s+(\S+)", first) or re.search(r"deno\s+(\S+)", first)
    return (m[1] if m else first[:40]), path


def install_component(name, progress=None, cancel=None):
    url, names = COMPONENTS[name]
    TOOLS.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="vgrab-"))
    try:
        z = download(url, tmp / "pkg.zip", progress, cancel)
        with zipfile.ZipFile(z) as zf:
            for member in zf.namelist():
                base = member.rsplit("/", 1)[-1]
                if base in names:
                    with zf.open(member) as src, open(TOOLS / base, "wb") as dst:
                        shutil.copyfileobj(src, dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if str(TOOLS) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(TOOLS) + os.pathsep + os.environ.get("PATH", "")
    return all((TOOLS / n).exists() for n in names)


def open_path(path):
    os.startfile(str(path))


def no_window():
    return NO_WINDOW
