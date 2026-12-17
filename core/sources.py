import re
import shutil
from pathlib import Path
from urllib.parse import urljoin

from .media import UNTIMED, container_name
from .net import Collector, PageError, Progress, VideoError, clean_msg, fresh, is_temporary
from .util import say

BUNNY_REFERER = "https://iframe.mediadelivery.net/"
DIRECT_PROTOCOLS = {"http", "https", "ftp", "ftps"}


class Source:
    def __init__(self, kind, label, height=0, rank=0.0, fmt=None, url="", headers=None, info=None,
                 protocol="", has_audio=None, language=None):
        self.kind = kind
        self.label = label
        self.height = height
        self.rank = rank
        self.fmt = fmt
        self.url = url
        self.headers = headers or {}
        self.info = info
        self.protocol = protocol
        self.has_audio = has_audio
        self.language = language


def _family(codec):
    c = (codec or "").lower()
    for k in ("avc", "h264", "hev", "hvc", "h265", "vp9", "vp09", "av01", "av1", "mp4a", "aac", "opus", "mp3", "ac-3", "ec-3", "flac"):
        if c.startswith(k):
            return k
    return c.split(".")[0]


def from_info(info, referer, settings):
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
        raise VideoError("this is a live stream (or hasn't started yet); only finished videos can be saved", False)
    headers = {"Referer": referer} if referer else {}
    fmts = info.get("formats")
    if not fmts:
        if info.get("url"):
            fmts = [info]
        else:
            raise VideoError("the site lists no playable formats for this video", False)
    drm = 0
    video, audio = [], []
    for f in reversed(fmts):
        if f.get("has_drm"):
            drm += 1
            continue
        proto = f.get("protocol") or ""
        if proto in ("mhtml",) or f.get("ext") == "mhtml" or "storyboard" in (f.get("format_note") or "").lower():
            continue
        vc, ac = f.get("vcodec"), f.get("acodec")
        if vc == "none" and ac == "none":
            continue
        fid = f.get("format_id") if f is not info else None
        h = int(f.get("height") or 0)
        rank = float(f.get("tbr") or f.get("abr") or f.get("vbr") or 0)
        if vc == "none":
            kb = f.get("abr") or f.get("tbr")
            label = f"sound {int(kb)}k" if kb else "sound"
            if _short(ac):
                label += " " + _short(ac)
            if fid and not kb:
                label += f" ({fid})"
            audio.append(Source("audio", label, 0, rank, fid, "", headers, info, proto, True, f.get("language")))
        else:
            has_audio = None if ac is None else ac != "none"
            label = f"{h}p" if h else (f"format {fid}" if fid else "video")
            if h and _short(vc):
                label += " " + _short(vc)
            if fid and not h:
                label = f"video ({fid})"
            video.append(Source("video", label, h, rank, fid, "", headers, info, proto, has_audio, f.get("language")))
    if not video and not audio:
        if drm:
            raise VideoError("this video is DRM protected, so it can't be saved", False)
        raise VideoError("the site lists no playable formats for this video", False)
    mh = int(settings.get("max_height") or 0)
    if mh and video:
        ok = [s for s in video if not s.height or s.height <= mh]
        video = ok or sorted(video, key=lambda s: s.height)[:1]
    if settings.get("format", "h264") == "h264" and video and _short(_codec(video[0], "vcodec")) not in ("h264", ""):
        top = video[0]
        h264 = next((s for s in video if _short(_codec(s, "vcodec")) == "h264"), None)
        if h264 and top.height and (h264.height >= 1080 or h264.height >= 0.6 * top.height):
            video.remove(h264)
            video.insert(0, h264)
            say(f"  Using {h264.label}, so nothing has to be converted. {top.label} is also available: "
                "choose 'Original format' to get it.", "gray")
    return _pick(video, 5, lambda s: (s.height, _family(_codec(s, "vcodec")), s.has_audio)), \
        _pick(_same_language(audio), 3, lambda s: (round(s.rank / 16), _family(_codec(s, "acodec"))))


def _short(codec):
    names = {"avc": "h264", "h264": "h264", "hev": "hevc", "hvc": "hevc", "h265": "hevc", "vp9": "vp9", "vp09": "vp9",
             "av01": "av1", "av1": "av1", "mp4a": "aac", "aac": "aac", "opus": "opus", "mp3": "mp3", "ac-3": "ac3",
             "ec-3": "eac3", "flac": "flac"}
    return names.get(_family(codec), "")


def _codec(src, key):
    if not src.info:
        return ""
    for f in src.info.get("formats") or [src.info]:
        if f.get("format_id") == src.fmt:
            return f.get(key) or ""
    return ""


def _same_language(audio):
    if not audio:
        return audio
    lang = audio[0].language
    return [a for a in audio if a.language == lang] if lang else audio


def _pick(items, limit, key):
    out, seen = [], set()
    for s in items:
        k = key(s)
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def _attr(line, name):
    m = re.search(r'(?:^|[,:])' + re.escape(name) + r'=(?:"([^"]*)"|([^,]*))', line)
    if not m:
        return ""
    return m[1] if m[1] is not None else m[2]


def bunny_sources(embed, referer, net):
    m = re.search(r"mediadelivery\.net/(?:embed|play)/(\d+)/([\da-f-]+)", embed)
    if not m:
        return [], []
    guid = m[2]
    try:
        page, _ = net.page(f"https://iframe.mediadelivery.net/embed/{m[1]}/{guid}", referer)
    except PageError:
        return [], []
    pm = re.search(r"https://[\w.-]+/" + re.escape(guid) + r"/playlist\.m3u8", page)
    if not pm:
        return [], []
    base = pm[0][: -len("playlist.m3u8")]
    hdr = {"Referer": BUNNY_REFERER}
    video, audio = [], []

    def get(u):
        try:
            t, _ = net.page(u, BUNNY_REFERER)
            return t
        except PageError:
            return ""

    master = get(base + "playlist.m3u8")
    if "#EXTM3U" in master:
        lines = master.splitlines()
        for i, ln in enumerate(lines):
            ln = ln.strip()
            if ln.startswith("#EXT-X-MEDIA:") and _attr(ln, "TYPE") == "AUDIO" and _attr(ln, "URI"):
                kb = re.search(r"(\d+)", _attr(ln, "GROUP-ID"))
                kb = int(kb[1]) if kb else 0
                audio.append(Source("audio", f"sound {kb}k" if kb else "sound", 0, kb, None,
                                    urljoin(base, _attr(ln, "URI")), hdr, None, "m3u8_native", True))
            elif ln.startswith("#EXT-X-STREAM-INF:"):
                r = re.search(r"\d+x(\d+)", _attr(ln, "RESOLUTION"))
                h = int(r[1]) if r else 0
                uri = next((u.strip() for u in lines[i + 1:] if u.strip() and not u.strip().startswith("#")), "")
                if uri:
                    video.append(Source("video", f"{h}p", h, float(_attr(ln, "BANDWIDTH") or 0), None,
                                        urljoin(base, uri), hdr, None, "m3u8_native", None))
    else:
        say("  The server's main playlist for this video fails. Looking for each quality directly...", "yellow")
    if not video:
        for h in (2160, 1440, 1080, 720, 480, 360, 240):
            for pat in ("{0}p/video.m3u8", "video/{0}p/video.m3u8"):
                u = base + pat.format(h)
                if "#EXTINF" in get(u):
                    video.append(Source("video", f"{h}p", h, 0, None, u, hdr, None, "m3u8_native", False))
    if not audio:
        for p in ("audio/audio.m3u8", "audio/256a/audio.m3u8", "audio/192a/audio.m3u8", "audio/128a/audio.m3u8"):
            kb = re.search(r"(\d+)a/", p)
            kb = int(kb[1]) if kb else 0
            if "#EXTINF" in get(base + p):
                audio.append(Source("audio", f"sound {kb}k" if kb else "sound", 0, kb, None, base + p, hdr, None, "m3u8_native", True))
    video.sort(key=lambda s: (s.height, s.rank), reverse=True)
    audio.sort(key=lambda s: s.rank, reverse=True)
    return video, audio


def list_sources(url, referer, net, settings, info=None):
    err = None
    if info is None:
        try:
            info = net.extract(url, referer)
        except VideoError as e:
            err = e
    if info is not None:
        try:
            v, a = from_info(info, referer, settings)
            if v or a:
                return v, a, info
        except VideoError as e:
            err = e
    if "mediadelivery.net" in url:
        v, a = bunny_sources(url, referer, net)
        if v:
            return v, a, None
    raise err or VideoError("no playable video found", False)


def _finished(tmp, stem):
    for f in sorted(Path(tmp).glob(stem + ".*")):
        n = f.name
        if n.endswith((".part", ".ytdl", ".temp")) or re.search(r"-Frag\d+", n) or ".part-" in n:
            continue
        if f.is_file() and f.stat().st_size > 0:
            return f
    return None


def _clear(tmp, stem):
    for f in Path(tmp).glob(stem + "*"):
        try:
            if f.is_dir():
                shutil.rmtree(f, ignore_errors=True)
            else:
                f.unlink()
        except OSError:
            pass


def save_source(src, stem, tmp, net, label):
    fragmented = src.protocol not in DIRECT_PROTOCOLS
    passes = (1, 2) if fragmented else (1,)
    last_error = ""
    for p in passes:
        if fragmented or p > 1:
            _clear(tmp, stem)
        col = Collector()
        extra = {
            "outtmpl": {"default": str(Path(tmp) / (stem + ".%(ext)s"))},
            "continuedl": not fragmented,
            "fixup": "never",
            "concurrent_fragment_downloads": 8 if p == 1 else 1,
            "skip_unavailable_fragments": p == 2,
            "http_headers": dict(src.headers),
            "progress_hooks": [Progress(label).hook],
            "noplaylist": True,
        }
        if src.fmt:
            extra["format"] = src.fmt
        y = net.ydl(extra, login=True, collector=col)
        try:
            if src.info is not None:
                y.process_ie_result(fresh(src.info, src.fmt), download=True)
            else:
                y.download([src.url])
        except Exception as e:
            last_error = col.errors[-1] if col.errors else clean_msg(e)
        except KeyboardInterrupt:
            raise
        if col.errors and not last_error:
            last_error = col.errors[-1]
        f = _finished(tmp, stem)
        if f and p == 1 and (not last_error or not fragmented):
            return f, ""
        if f and p == 2:
            if col.skipped and container_name(f) in UNTIMED:
                say("  This track has no timestamps, so a copy with pieces missing can't be lined up. Not using it.", "yellow")
                f.unlink(missing_ok=True)
                return None, last_error or "pieces missing on the server"
            return f, ""
        if "DRM protected" in last_error:
            return None, "DRM"
        if p == 1 and fragmented:
            if not is_temporary(last_error) and not col.warnings_about_fragments():
                return None, last_error or "the download failed"
            say("  Some pieces fail on the server. Downloading the rest one piece at a time...", "yellow")
    return None, last_error or "the download failed"
