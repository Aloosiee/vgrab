import copy
import re
import time
from urllib.parse import urlparse

from yt_dlp import YoutubeDL
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError, RequestError
from yt_dlp.utils import remove_terminal_sequences

from .browsers import LOGIN_SHY, pick_browser, split_jar
from .util import check_cancel, end_status, say, size_text, status

PAGE_LIMIT = 16 * 2**20
MEDIA_TYPES = re.compile(r"^(?:video/|audio/|application/(?:octet-stream|vnd\.apple\.mpegurl|x-mpegurl|dash\+xml|mp4|ogg)\b)", re.I)
FIREFOX_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
LOGIN_WORDS = re.compile(r"sign in|log ?in|login|cookies|age.restricted|members.only|private|confirm you.re not a bot|premium", re.I)
TEMPORARY = re.compile(r"HTTP Error 5\d\d|HTTP Error 429|timed? ?out|temporar|Connection (?:reset|aborted|refused)|"
                       r"Remote end closed|fragment|unavailable fragments|IncompleteRead|getaddrinfo|"
                       r"SSL|EOF occurred|Failed to establish|refused|TransportError|Unable to download webpage|network|reset by peer", re.I)


class Collector:
    def __init__(self):
        self.errors = []
        self.warnings = []
        self.skipped = 0

    def debug(self, msg):
        if "Skipping fragment" in msg:
            self.skipped += 1
        elif "Retrying fragment" in msg or "fragment not found" in msg:
            self.warnings.append(clean_msg(msg))

    def info(self, msg):
        pass

    def warnings_about_fragments(self):
        return any("fragment" in w.lower() for w in self.warnings + self.errors)

    def warning(self, msg):
        self.warnings.append(clean_msg(msg))

    def error(self, msg):
        self.errors.append(clean_msg(msg))


def clean_msg(msg):
    m = remove_terminal_sequences(str(msg)).strip()
    m = re.sub(r"^(ERROR|WARNING):\s*", "", m)
    m = re.sub(r";? ?please report this issue on.*$", "", m, flags=re.S)
    m = re.sub(r"\s*\(caused by .*$", "", m, flags=re.S)
    m = re.sub(r"HTTPS?Connection\(host='([^']+)', port=\d+\): Failed to establish a new connection: \[WinError \d+\] ", r"\1: ", m)
    return m.strip()


def is_temporary(msg):
    return bool(TEMPORARY.search(msg or ""))


def exp_sleep(limit):
    return lambda n: min(2 ** n, limit)


class Progress:
    def __init__(self, label):
        self.label = label
        self.last = 0.0

    def hook(self, d):
        check_cancel()
        st = d.get("status")
        if st == "downloading":
            now = time.time()
            if now - self.last < 0.4:
                return
            self.last = now
            done = d.get("downloaded_bytes") or 0
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            fi, fc = d.get("fragment_index"), d.get("fragment_count")
            if fi and fc:
                pct = 100.0 * fi / fc
            elif total:
                pct = 100.0 * done / total
            else:
                pct = 0.0
            parts = [f"  {self.label}: {pct:5.1f}%"]
            if total:
                parts.append(f"of ~{size_text(total)}")
            sp = d.get("speed")
            if sp:
                parts.append(f"at {size_text(sp)}/s")
            eta = d.get("eta")
            if eta:
                parts.append(f"{int(eta) // 60}:{int(eta) % 60:02d} left")
            status("  ".join(parts), pct)
        elif st in ("finished", "error"):
            end_status()


class Net:
    def __init__(self, settings, url):
        self.settings = settings
        self.browser = pick_browser(settings.get("browser", "auto"), url)
        self._split()
        if self.browser:
            say(f"Using cookies from {self.browser.name}" + (f" ({self.browser.profile})" if self.browser.profile else ""), "gray")
        else:
            say("No browser cookies found. Sites that need a login won't work.", "yellow")

    def _split(self):
        self.full, self.shy = split_jar(self.browser.jar if self.browser else None)
        self.ua = FIREFOX_UA if self.browser and self.browser.ytdlp_name == "firefox" else None

    def reload_cookies(self):
        if self.browser:
            self.browser.reload()
            self._split()

    def ydl(self, extra=None, login=False, collector=None):
        params = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "logger": collector or Collector(),
            "noplaylist": not self.settings.get("playlist", False),
            "socket_timeout": 30,
            "extractor_retries": 3,
            "retries": 10,
            "fragment_retries": 5,
            "file_access_retries": 5,
            "retry_sleep_functions": {"http": exp_sleep(8), "fragment": exp_sleep(4), "extractor": exp_sleep(8)},
            "http_headers": {},
        }
        if self.ua:
            params["http_headers"]["User-Agent"] = self.ua
        sort = []
        mh = int(self.settings.get("max_height") or 0)
        sort.append(f"res:{mh}" if mh else "res")
        sort.append("fps")
        if self.settings.get("format", "h264") == "h264":
            sort += ["vcodec:h264", "acodec:aac"]
        params["format_sort"] = sort
        if extra:
            for k, v in extra.items():
                if k == "http_headers":
                    params["http_headers"].update(v)
                else:
                    params[k] = v
        y = YoutubeDL(params)
        y.cookiejar = self.full if login else self.shy
        return y

    def page(self, url, referer=None, media_check=False):
        headers = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.7"}
        if referer:
            headers["Referer"] = referer
        y = self.ydl(login=True)
        last = None
        for attempt in range(3):
            req = Request(url, headers=headers)
            if attempt == 2:
                try:
                    from yt_dlp.networking.impersonate import ImpersonateTarget
                    req = Request(url, headers=headers, extensions={"impersonate": ImpersonateTarget("chrome")})
                except Exception:
                    break
            try:
                with y.urlopen(req) as r:
                    final = r.url
                    ctype = r.headers.get("Content-Type", "")
                    if media_check and MEDIA_TYPES.match(ctype.strip()):
                        raise MediaResponse(final, ctype)
                    data = r.read(PAGE_LIMIT)
                m = re.search(r"charset=([\w-]+)", ctype)
                text = data.decode(m[1] if m else "utf-8", errors="replace")
                return text, final
            except HTTPError as e:
                last = f"HTTP {e.status}"
                if e.status in (404, 410, 401):
                    break
                time.sleep(2 * (attempt + 1))
            except (RequestError, OSError) as e:
                last = clean_msg(e)
                time.sleep(2 * (attempt + 1))
        raise PageError(last or "unknown error")

    def extract(self, url, referer=None, flat=False, login_first=False):
        headers = {"Referer": referer} if referer else {}
        extra = {"http_headers": headers}
        if flat:
            extra["extract_flat"] = "in_playlist"
        host = (urlparse(url).hostname or "").lower()
        shy = any(host == s or host.endswith("." + s) for s in LOGIN_SHY)
        tries = [False, True] if shy and not login_first else [True]
        last = ""
        for login in tries:
            col = Collector()
            y = self.ydl(extra, login=login, collector=col)
            try:
                info = y.extract_info(url, download=False)
                if info:
                    return info
                last = "nothing came back"
            except Exception as e:
                last = col.errors[-1] if col.errors else clean_msg(e)
                if not login and not LOGIN_WORDS.search(last):
                    break
        if re.search(r"--cookies|--username|logged.in|sign in", last, re.I):
            last = re.sub(r"\s*(?:Use|Provide)\s+--cookies.*$", "", last, flags=re.S | re.I)
            last = re.sub(r"\s*See\s+https?://github\.com/yt-dlp\S*.*$", "", last, flags=re.S)
            who = self.browser.name if self.browser else "your browser"
            last = f"{last.rstrip('. ')}. Sign in to {host or 'the site'} in {who}, then run this again."
        raise VideoError(last, is_temporary(last))


class PageError(Exception):
    pass


class MediaResponse(Exception):
    def __init__(self, url, ctype):
        super().__init__(f"{url} is a {ctype} file, not a page")
        self.url = url
        self.ctype = ctype


class VideoError(Exception):
    def __init__(self, msg, temporary=False):
        super().__init__(msg)
        self.temporary = temporary


KEEP = ("id", "title", "extractor", "extractor_key", "webpage_url", "original_url", "webpage_url_basename",
        "webpage_url_domain", "duration", "live_status", "is_live", "was_live", "display_id")


def fresh(info, fid=None, subtitles=False):
    base = {k: copy.deepcopy(info[k]) for k in KEEP if k in info}
    base["_type"] = "video"
    fmts = info.get("formats")
    if fmts:
        pick = [f for f in fmts if f.get("format_id") == fid] if fid else fmts[-1:]
        base["formats"] = copy.deepcopy(pick or fmts[-1:])
    else:
        for k in ("url", "ext", "protocol", "http_headers", "format_id", "manifest_url"):
            if k in info:
                base[k] = copy.deepcopy(info[k])
    if subtitles and info.get("subtitles"):
        base["subtitles"] = copy.deepcopy(info["subtitles"])
    return base
