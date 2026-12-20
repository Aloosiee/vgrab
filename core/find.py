import html as htmlmod
import re
from urllib.parse import unquote, urljoin, urlparse

from yt_dlp.extractor import gen_extractor_classes

from . import tutor
from .job import Item, Job
from .net import MediaResponse, PageError, VideoError
from .util import page_title, safe_name, save_debug, say

_SPECIFIC = None
LIST_IE = re.compile(r"Tab|Playlist|Channel|Album|Season|Series|Show|Course|Chapter|Collection|User|Folder|Showcase", re.I)
EMBED = re.compile(
    r"(?:https?:)?//(?:[\w-]+\.)*(?:"
    r"mediadelivery\.net/(?:embed|play)/\d+/[\da-f-]+|"
    r"player\.vimeo\.com/video/\d+|vimeo\.com/(?:video/)?\d{5,}|"
    r"youtube(?:-nocookie)?\.com/(?:embed|shorts)/[\w-]{11}|youtube\.com/watch\?v=[\w-]{11}|youtu\.be/[\w-]{11}|"
    r"fast\.wistia\.(?:net|com)/embed/(?:iframe|medias)/\w+|"
    r"cdn\.jwplayer\.com/(?:players|manifests|v2/media)/\w+|content\.jwplatform\.com/(?:players|videos)/\w+|"
    r"players\.brightcove\.net/\d+/[\w-]+/index\.html\?videoId=\d+|"
    r"loom\.com/(?:embed|share)/\w+|play\.vidyard\.com/\w+|"
    r"dailymotion\.com/(?:embed/)?video/\w+|geo\.dailymotion\.com/player[^\"'\s<>]*|"
    r"streamable\.com/(?:[eo]/)?\w+|"
    r"iframe\.videodelivery\.net/\w+|cloudflarestream\.com/\w+/(?:iframe|manifest)|"
    r"stream\.mux\.com/\w+|videos\.sproutvideo\.com/embed/\w+/\w+|"
    r"rumble\.com/embed/\w+|player\.twitch\.tv/\?[^\"'\s<>]*|"
    r"facebook\.com/plugins/video\.php\?[^\"'\s<>]*|"
    r"(?:cdnapisec|www)\.kaltura\.com/(?:p|index\.php/extwidget)/[^\"'\s<>]*|"
    r"player\.vdocipher\.com/[^\"'\s<>]*|"
    r"share\.synthesia\.io/(?:embeds/videos/)?[\w-]+"
    r")[^\"'\s<>\\]*", re.I)
MEDIA = re.compile(r"(?:https?:)?//[^\s\"'<>\\()]+?\.(?:m3u8|mpd|mp4|m4v|webm|mov)(?:\?[^\s\"'<>\\()]*)?", re.I)
TAG_SRC = re.compile(r"<(iframe|video|source|embed)\b[^>]*?\s(?:data-(?:lazy-)?)?src\s*=\s*[\"']([^\"']+)[\"']", re.I)
WISTIA = re.compile(r"wistia_async_([a-z0-9]{10})", re.I)
MEDIA_PATH = re.compile(r"\.(?:mp4|m4v|m4a|webm|mov|mkv|m3u8|mpd|mp3|ts|flv|avi|ogv|ogg|opus|aac|wav)$", re.I)
FEED = re.compile(r"\s*(?:<\?xml[^>]*>\s*)?(?:<!--[\s\S]*?-->\s*)*<(?:rss|feed|playlist|smil)\b", re.I)
JUNK_FRAME = re.compile(r"googletagmanager|doubleclick|googlesyndication|recaptcha|hcaptcha|challenges\.cloudflare|"
                        r"facebook\.com/plugins/(?:like|page|comments|share)|platform\.twitter|disqus|stripe|paypal|intercom|"
                        r"hotjar|adservice|/ads?/|cookie|consent|chat|newsletter", re.I)
GENERIC_NAMES = {"index", "master", "playlist", "manifest", "video", "videos", "stream", "streams", "media", "file", "files",
                 "download", "downloads", "play", "playback", "source", "output", "default", "hls", "dash", "chunklist",
                 "prog_index", "mp4", "content", "original", "high", "low", "hd", "sd", "1080p", "720p", "480p", "360p"}
JUNK = re.compile(r"preview|trailer|background|bg[-_]|hero|thumb|poster|sprite|banner|promo|loop", re.I)


def specific_extractor(url):
    global _SPECIFIC
    if _SPECIFIC is None:
        _SPECIFIC = [ie for ie in gen_extractor_classes() if ie.ie_key() not in ("Generic",)]
    for ie in _SPECIFIC:
        try:
            if ie.suitable(url):
                return ie.ie_key()
        except Exception:
            continue
    return None


def find_embeds(text, page_url):
    h = text.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
    found = []
    seen = set()

    def add(pos, u):
        u = htmlmod.unescape(u.strip())
        if u.startswith("//"):
            u = "https:" + u
        u = urljoin(page_url, u)
        if not u.startswith("http"):
            return
        key = re.sub(r"[?#].*$", "", u).rstrip("/").lower()
        for rx, pre in ((r"mediadelivery\.net/(?:embed|play)/\d+/([\da-f-]+)", "bunny:"),
                        (r"(?:youtube(?:-nocookie)?\.com/(?:embed/|shorts/|watch\?v=)|youtu\.be/)([\w-]{11})", "yt:"),
                        (r"vimeo\.com/(?:video/)?(\d{5,})", "vimeo:")):
            idm = re.search(rx, u, re.I)
            if idm:
                key = pre + idm[1]
                break
        if key in seen:
            return
        seen.add(key)
        found.append((pos, u))

    for m in TAG_SRC.finditer(h):
        u = m[2]
        full = urljoin(page_url, htmlmod.unescape(u))
        plain = m[1].lower() in ("video", "source") and not re.search(r"\.(?:jpe?g|png|webp|gif|svg|avif)(?:[?#]|$)", full, re.I)
        if EMBED.search(full) or MEDIA.fullmatch(full) or (full.startswith("http") and (plain or specific_extractor(full))):
            add(m.start(), full)
    for m in EMBED.finditer(h):
        if re.search(r"\.(?:jpg|jpeg|png|webp|gif|svg)(?:\?|$)", m[0], re.I):
            continue
        add(m.start(), m[0])
    for m in WISTIA.finditer(h):
        add(m.start(), f"https://fast.wistia.net/embed/iframe/{m[1]}")
    found.sort()
    embeds = [u for _, u in found if not _social(u, page_url)]
    if embeds:
        return embeds
    found.clear()
    for m in MEDIA.finditer(h):
        add(m.start(), m[0])
    found.sort()
    urls = [u for _, u in found]
    main = [u for u in urls if not JUNK.search(u)]
    return main or urls


def iframe_srcs(text, page_url, skip=()):
    h = text.replace("\\/", "/").replace("&amp;", "&")
    out = []
    for m in TAG_SRC.finditer(h):
        if m[1].lower() != "iframe":
            continue
        u = urljoin(page_url, htmlmod.unescape(m[2].strip()))
        if not u.startswith("http") or u in skip or u in out or JUNK_FRAME.search(u):
            continue
        if re.sub(r"[?#].*$", "", u) == re.sub(r"[?#].*$", "", page_url):
            continue
        out.append(u)
    return out


def _is_generic(word):
    w = word.lower().strip()
    return not w or w in GENERIC_NAMES or bool(re.fullmatch(r"[\d_-]+|[\da-f]{16,}|[\da-f-]{36}", w))


def media_name(url, info=None):
    if info and info.get("title") and info.get("title") != info.get("id") and not _is_generic(info["title"]):
        return info["title"]
    urls = [url]
    if info:
        urls += [info.get("webpage_url"), info.get("url")] + [f.get("url") for f in (info.get("formats") or [])[:1]]
    first = ""
    for u in urls:
        if not u:
            continue
        parts = [unquote(p) for p in urlparse(u).path.split("/") if p]
        if not parts:
            continue
        parts[-1] = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", parts[-1])
        first = first or parts[-1]
        for part in reversed(parts):
            if not _is_generic(part):
                return part.strip()
    return first.strip() or urlparse(url).hostname or "video"


def _media_job(url, ctx, referer=None, title=None):
    info = ctx.net.extract(url, referer=referer, flat=True)
    if info.get("_type") == "playlist":
        return job_from_info(info, url, ctx, fallback_title=title)
    return job_from_info(info, url, ctx, force_title=title or media_name(url, info))


def _social(url, page_url):
    if re.search(r"youtube\.com/(?:@|channel/|user/|c/)|youtube\.com/?$", url, re.I):
        return True
    return False


def resolve(url, ctx):
    url = url.strip().strip('"').strip("'")
    if not re.match(r"https?://", url, re.I):
        url = "https://" + url
    ie = specific_extractor(url)
    if ie:
        say(f"Looking up the link ({ie})...", "cyan")
        try:
            info = ctx.net.extract(url, flat=True)
            return job_from_info(info, url, ctx)
        except VideoError as e:
            if "Unsupported URL" not in str(e):
                raise
    if MEDIA_PATH.search(urlparse(url).path):
        say("Looking up the file...", "cyan")
        return _media_job(url, ctx)
    say("Opening the page...", "cyan")
    try:
        text, final = ctx.net.page(url, media_check=True)
    except MediaResponse as m:
        return _media_job(m.url, ctx)
    except PageError as e:
        raise VideoError(f"couldn't open the page ({e})", True)
    title = page_title(text, urlparse(final).hostname or "video")
    if FEED.match(text[:5000]):
        say("This link is a feed or playlist file. Reading it...", "cyan")
        info = ctx.net.extract(final, flat=True)
        return job_from_info(info, final, ctx, fallback_title=title)
    if tutor.is_tutor(text, final):
        return tutor.course_job(url, text, final, ctx)
    embeds = find_embeds(text, final)
    referer = final
    if not embeds:
        for src in iframe_srcs(text, final)[:3]:
            say(f"  Looking inside the embedded frame {src[:100]}", "gray")
            try:
                sub, sub_final = ctx.net.page(src, final, media_check=True)
            except MediaResponse as m:
                embeds, referer = [m.url], final
                break
            except PageError:
                continue
            embeds = find_embeds(sub, sub_final)
            if embeds:
                referer = sub_final
                break
    if len(embeds) == 1:
        return Job(title, None, [Item(title=title, url=embeds[0], referer=referer)], "single", url)
    if len(embeds) > 1:
        say(f"Found {len(embeds)} videos on this page:")
        for i, e in enumerate(embeds, 1):
            say(f"  {i}. {e[:120]}")
        items = []
        width = max(2, len(str(len(embeds))))
        for i, e in enumerate(embeds, 1):
            num = f"{i:0{width}d}"
            items.append(Item(title=f"{title} {i}", url=e, referer=referer, name=f"{num} - {safe_name(title, 70)} {i}",
                              tag=num, label=f"{num} {title} {i}"))
        return Job(title, safe_name(title), items, "list", url)
    say("No embedded player found. Asking yt-dlp to look for a video on the page...", "gray")
    try:
        info = ctx.net.extract(final, referer=final, flat=True, login_first=True)
        return job_from_info(info, final, ctx, fallback_title=title)
    except VideoError as e:
        path = save_debug("novideo-page.html", text)
        hint = ""
        if re.search(r"<input[^>]+type=[\"']?password", text, re.I) or re.search(r"/(?:login|signin|sign-in|wp-login)", final, re.I):
            hint = " The page asks for a login: sign in on that site in your browser, then run this again."
        raise VideoError(f"no video found on the page ({e}). The page was saved to {path}.{hint}", False)


def _entries(info):
    out = []
    for e in info.get("entries") or []:
        if e is None:
            continue
        out.append(e)
    return out


def _entry_url(e):
    return e.get("url") if e.get("_type") in ("url", "url_transparent") else (e.get("webpage_url") or e.get("original_url") or e.get("url"))


def _is_list(e):
    if e.get("_type") == "playlist":
        return True
    if e.get("_type") in ("url", "url_transparent") and LIST_IE.search(e.get("ie_key") or ""):
        return not e.get("duration")
    return False


def job_from_info(info, url, ctx, fallback_title=None, force_title=None):
    if info.get("_type") != "playlist":
        title = info.get("title") or fallback_title or info.get("id") or "video"
        if fallback_title and (not info.get("title") or info.get("title") == info.get("id")):
            title = fallback_title
        if force_title:
            title = force_title
        referer = info.get("http_headers", {}).get("Referer") if isinstance(info.get("http_headers"), dict) else None
        return Job(title, None, [Item(title=title, url=info.get("webpage_url") or url, referer=referer, info=info,
                                      length=float(info.get("duration") or 0))], "single", url)
    title = info.get("title") or fallback_title or info.get("id") or "playlist"
    items = []
    _collect(info, ctx, (), items, 0)
    if not items:
        raise VideoError("the playlist is empty or every video in it is unavailable", False)
    nested = any(i.folder for i in items)
    if nested:
        for i in items:
            if not i.folder:
                i.folder = ("00 - videos",)
    return Job(title, safe_name(title), items, "list", url)


def _collect(info, ctx, folder, items, depth):
    entries = _entries(info)
    width = max(2, len(str(len(entries))))
    for n, e in enumerate(entries, 1):
        num = f"{n:0{width}d}"
        etitle = e.get("title") or e.get("id") or f"video {n}"
        if _is_list(e) and depth < 2:
            sub = e
            if e.get("_type") != "playlist":
                say(f"  Reading {etitle}...", "gray")
                try:
                    sub = ctx.net.extract(_entry_url(e), flat=True)
                except VideoError as err:
                    say(f"  Skipped {etitle}: {err}", "yellow")
                    continue
            if sub.get("_type") == "playlist":
                _collect(sub, ctx, folder + (f"{num} - {safe_name(sub.get('title') or etitle, 60)}",), items, depth + 1)
                continue
            e = sub
        u = _entry_url(e)
        if not u:
            continue
        tag = ".".join([f.split(" - ")[0] for f in folder] + [num])
        label = f"{tag} " + " / ".join([f.split(" - ", 1)[1] for f in folder] + [etitle])
        items.append(Item(title=etitle, url=u, folder=folder, name=f"{num} - {safe_name(etitle)}", tag=tag, label=label,
                          length=float(e.get("duration") or 0), info=e if e.get("formats") else None))
