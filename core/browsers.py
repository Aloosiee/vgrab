import os
from pathlib import Path
from urllib.parse import urlparse

from yt_dlp.cookies import YoutubeDLCookieJar, extract_cookies_from_browser

from .util import say

FIREFOX_FAMILY = [
    ("Zen", [r"%APPDATA%\zen", r"%LOCALAPPDATA%\zen"]),
    ("Firefox", [r"%APPDATA%\Mozilla\Firefox"]),
    ("LibreWolf", [r"%APPDATA%\librewolf"]),
    ("Floorp", [r"%APPDATA%\Floorp"]),
    ("Waterfox", [r"%APPDATA%\Waterfox"]),
]
CHROMIUM_FAMILY = [
    ("Edge", "edge", r"%LOCALAPPDATA%\Microsoft\Edge\User Data"),
    ("Chrome", "chrome", r"%LOCALAPPDATA%\Google\Chrome\User Data"),
    ("Brave", "brave", r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data"),
    ("Vivaldi", "vivaldi", r"%LOCALAPPDATA%\Vivaldi\User Data"),
    ("Opera", "opera", r"%APPDATA%\Opera Software\Opera Stable"),
]
LOGIN_SHY = ("youtube.com", "google.com", "youtu.be", "googlevideo.com")


class _Quiet:
    def debug(self, msg):
        pass

    info = warning = error = debug

    def progress_bar(self):
        return None


class Browser:
    def __init__(self, name, ytdlp_name, profile):
        self.name = name
        self.ytdlp_name = ytdlp_name
        self.profile = profile
        self.jar = None
        self.error = ""

    def load(self):
        if self.jar is None and not self.error:
            try:
                self.jar = extract_cookies_from_browser(self.ytdlp_name, self.profile, _Quiet())
            except Exception as e:
                self.error = str(e).splitlines()[0] if str(e) else e.__class__.__name__
        return self.jar

    def reload(self):
        self.jar = None
        self.error = ""
        return self.load()


def _newest_profile(bases):
    found = []
    for base in bases:
        b = Path(os.path.expandvars(base))
        if not b.is_dir():
            continue
        for depth in ("*/cookies.sqlite", "*/*/cookies.sqlite", "*/*/*/cookies.sqlite"):
            found += list(b.glob(depth))
    if not found:
        return None
    return str(max(found, key=lambda p: p.stat().st_mtime).parent)


def find_browsers():
    out = []
    for name, bases in FIREFOX_FAMILY:
        prof = _newest_profile(bases)
        if prof:
            out.append(Browser(name, "firefox", prof))
    for name, ytname, base in CHROMIUM_FAMILY:
        if Path(os.path.expandvars(base)).is_dir():
            out.append(Browser(name, ytname, None))
    return out


def pick_browser(wanted, url):
    browsers = find_browsers()
    if wanted and wanted.lower() not in ("auto", ""):
        w = wanted.lower()
        if os.path.isdir(wanted) and os.path.isfile(os.path.join(wanted, "cookies.sqlite")):
            return Browser("Firefox profile", "firefox", wanted)
        for b in browsers:
            if b.name.lower() == w:
                return b
        say(f"Browser '{wanted}' wasn't found on this computer. Choosing one automatically.", "yellow")
    if not browsers:
        return None
    host = (urlparse(url).hostname or "").lower()
    best, best_n = None, -1
    for b in browsers:
        jar = b.load()
        if jar is None:
            continue
        n = count_for(jar, host)
        if n > best_n:
            best, best_n = b, n
    if best is None:
        for b in browsers:
            if b.error:
                say(f"Couldn't read {b.name}'s cookies: {b.error}", "yellow")
        return None
    return best


def count_for(jar, host):
    n = 0
    for c in jar:
        d = c.domain.lstrip(".").lower()
        if host == d or host.endswith("." + d):
            n += 1
    return n


def split_jar(jar):
    full = YoutubeDLCookieJar()
    shy = YoutubeDLCookieJar()
    if jar is None:
        return full, shy
    for c in jar:
        full.set_cookie(c)
        d = c.domain.lstrip(".").lower()
        if not any(d == s or d.endswith("." + s) for s in LOGIN_SHY):
            shy.set_cookie(c)
    return full, shy
