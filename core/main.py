import argparse
import datetime
import json
import shutil
import subprocess
import sys
from pathlib import Path

from .util import DATA, add_tools_path, say, setup_console

DEFAULTS = {
    "output_folder": "~/Downloads/Videos",
    "browser": "auto",
    "max_height": 0,
    "format": "h264",
    "crf": 20,
    "preset": "slow",
    "shrink": False,
    "shrink_crf": "auto",
    "shrink_vmaf": 95,
    "subtitles": False,
    "subtitle_languages": ["all", "-live_chat"],
    "zip": False,
    "playlist": False,
    "retry_rounds": 2,
    "retry_wait_minutes": 10,
}


class Ctx:
    def __init__(self, settings, net):
        self.settings = settings
        self.net = net
        self.out = Path(settings["output_folder"]).expanduser()
        self.work = self.out / ".vgrab-work"
        self.tmp = self.work / "tmp"
        self.job_base = None
        self.bytes_in = 0
        self.bytes_out = 0
        self._crf = None

    def shrink_crf(self, src):
        from .job import META
        from .video import calibrate
        if self._crf is None:
            cache = None
            if self.job_base is not None and (self.job_base / META).is_dir():
                cache = self.job_base / META / f"crf-h264-vmaf{self.settings.get('shrink_vmaf', 95)}.txt"
            self._crf = calibrate(src, self, cache) or 0
        return self._crf or None


SETTINGS_FILE = DATA / "settings.json"


def load_settings():
    s = dict(DEFAULTS)
    f = SETTINGS_FILE
    if f.exists():
        try:
            s.update(json.loads(f.read_text(encoding="utf-8")))
        except ValueError as e:
            say(f"settings.json has a mistake ({e}). Using the defaults.", "yellow")
    return s


def parse(argv):
    p = argparse.ArgumentParser(prog="vgrab", description="Download videos, playlists and courses from a link.")
    p.add_argument("links", nargs="*", help="one or more links (a video, a playlist, a channel, a course, or any page with a video on it)")
    p.add_argument("-o", "--out", help="folder to save into (default from settings.json)")
    p.add_argument("--browser", help="browser to read your logins from: zen, firefox, chrome, edge, brave, ... or a Firefox profile folder")
    p.add_argument("--max-height", type=int, help="highest picture height to download, e.g. 1080")
    p.add_argument("--original", action="store_true", help="keep the site's own video format instead of making h264 MP4")
    p.add_argument("--shrink", action="store_true", help="re-encode to a smaller h264 file that still looks the same (VMAF)")
    p.add_argument("--crf", type=int, help="h264 quality when converting (lower is better, default 20)")
    p.add_argument("--subs", action="store_true", help="also save subtitles as .srt")
    p.add_argument("--zip", action="store_true", help="make a zip of a playlist or course folder at the end")
    p.add_argument("--playlist", action="store_true", help="for a video link that is also in a playlist, download the whole playlist")
    p.add_argument("--items", help="only these videos of a playlist or course, by position, e.g. 1-5,8,12-")
    p.add_argument("--force", action="store_true", help="download again even if a complete copy is already saved")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask questions; use the default answers")
    p.add_argument("--no-retry", action="store_true", help="don't wait and retry videos that failed")
    p.add_argument("--check", metavar="FOLDER", help="check the videos in a folder without downloading anything")
    p.add_argument("--update", action="store_true", help="update yt-dlp, then exit")
    p.add_argument("--version", action="store_true", help="show the versions, then exit")
    return p.parse_args(argv)


def apply_args(s, a):
    if a.out:
        s["output_folder"] = a.out
    if a.browser:
        s["browser"] = a.browser
    if a.max_height is not None:
        s["max_height"] = a.max_height
    if a.original:
        s["format"] = "original"
    if a.shrink:
        s["shrink"] = True
    if a.crf is not None:
        s["crf"] = a.crf
    if a.subs:
        s["subtitles"] = True
    if a.zip:
        s["zip"] = True
    if a.playlist:
        s["playlist"] = True
    if a.force:
        s["force"] = True
    if a.items:
        s["items"] = a.items
    if a.yes:
        s["yes"] = True
    if a.no_retry:
        s["retry_rounds"] = 0


def update():
    from .util import FROZEN
    say("Updating yt-dlp...", "cyan")
    if not FROZEN:
        return subprocess.call([sys.executable, "-m", "pip", "install", "-q", "-U", "yt-dlp[default,curl-cffi]"])
    from .updates import update_packages
    for name, (ver, changed) in update_packages().items():
        say(f"{name} {ver}: " + ("updated" if changed else "already up to date"), "green")
    return 0


def warn_old_ytdlp():
    try:
        import yt_dlp.version as v
        d = datetime.date(*map(int, v.__version__.split(".")[:3]))
        age = (datetime.date.today() - d).days
        if age > 45:
            say(f"yt-dlp is {age} days old. Sites change often, so if a link fails, run update.bat first.", "yellow")
    except Exception:
        pass


def read_links():
    say("Paste a link (or several, one per line), then press Enter on an empty line to start.")
    say("Press Enter right away to quit.", "gray")
    links = []
    while True:
        try:
            line = input("Link: " if not links else "      ").strip()
        except EOFError:
            break
        if not line:
            break
        links += [w for w in line.split() if w.strip()]
    return links


def run_links(links, settings):
    from .find import resolve
    from .job import run_job
    from .net import Net, VideoError
    ok = True
    for link in links:
        say()
        say(f"Link: {link}", "cyan")
        net = Net(settings, link if "://" in link else "https://" + link)
        ctx = Ctx(settings, net)
        try:
            job = resolve(link, ctx)
            if not run_job(job, ctx):
                ok = False
        except VideoError as e:
            ok = False
            say(f"Couldn't download this link: {e}", "red")
        finally:
            shutil.rmtree(ctx.work, ignore_errors=True)
    return ok


def main(argv=None):
    setup_console()
    add_tools_path()
    a = parse(sys.argv[1:] if argv is None else argv)
    if a.update:
        return update()
    if a.version:
        from .updates import ejs_version, ytdlp_version
        from .version import APP_VERSION
        print(f"vgrab {APP_VERSION}, yt-dlp {ytdlp_version()}, yt-dlp-ejs {ejs_version()}")
        return 0
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            say(f"{tool} was not found. Install it (winget install --id Gyan.FFmpeg -e), then run this again.", "red")
            return 1
    settings = load_settings()
    apply_args(settings, a)
    if a.check:
        from .job import check_folder
        return 0 if check_folder(a.check, settings) else 1
    warn_old_ytdlp()
    try:
        if a.links:
            return 0 if run_links(a.links, settings) else 1
        while True:
            say()
            links = read_links()
            if not links:
                return 0
            run_links(links, settings)
    except KeyboardInterrupt:
        say()
        say("Stopped. Everything saved so far stays saved; run it again to pick up where it left off.", "yellow")
        return 130
