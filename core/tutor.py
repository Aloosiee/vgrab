import html
import re
from urllib.parse import unquote, urlparse

from .job import Item, Job
from .net import PageError, VideoError
from .util import ask_yes, clean_text, listed_seconds, page_title, safe_name, say


def is_tutor(text, url):
    if not re.search(r"/courses/[^/?#]+", url):
        return False
    return any(k in text for k in ("tutor-learning-nav", "tutor-course-content-list-item", "tutor-course-topic"))


def logged_in(text):
    return bool(re.search(r'<body[^>]+class="[^"]*\blogged-in\b', text))


def _attr(attrs, name):
    m = re.search(r"\b" + name + r'\s*=\s*"([^"]*)"', attrs)
    return m[1] if m else ""


def _abs(href, origin):
    href = html.unescape(href)
    href = re.split(r"[?#]", href)[0]
    if href.startswith("/"):
        href = origin + href
    if not href.endswith("/"):
        href += "/"
    return href


def lesson_links(text, slug, origin):
    path = f"/courses/{slug}/lesson/"
    events = []
    new_topics = list(re.finditer(r"<div\b([^>]*\btutor-learning-nav-header-title\b[^>]*)>([\s\S]*?)</div>", text))
    new_items = list(re.finditer(r"<a\b([^>]*\btutor-learning-nav-item\b[^>]*)>([\s\S]*?)</a>", text))
    if any(path in _attr(m[1], "href") for m in new_items):
        for m in new_topics:
            title = clean_text(html.unescape(_attr(m[1], "title"))) or clean_text(m[2])
            if title:
                events.append((m.start(), "topic", title, None, 0))
        for m in new_items:
            href = _attr(m[1], "href")
            if path not in href:
                continue
            title = clean_text(html.unescape(_attr(m[1], "title")))
            if not title:
                first = re.search(r"<div>([\s\S]*?)</div>", m[2])
                if first:
                    title = clean_text(first[1])
            url = _abs(href, origin)
            if not title:
                title = unquote(url.rstrip("/").split("/")[-1])
            events.append((m.start(), "lesson", title, url, listed_seconds(m[2])))
    else:
        esc = re.escape(path)
        items = list(re.finditer(r'tutor-course-topic-item[\s\S]{0,600}?<a[^>]+href="([^"]*' + esc + r'[^"]*)"[^>]*>([\s\S]*?)</a>', text))
        if not items:
            items = list(re.finditer(r'<a[^>]+href="([^"]*' + esc + r'[^"]*)"[^>]*>([\s\S]*?)</a>', text))
        for m in re.finditer(r'class="[^"]*tutor-course-topic-title[^"]*"[^>]*>([\s\S]*?)</(?:div|span|h\d|a)>', text):
            title = clean_text(m[1])
            if title:
                events.append((m.start(), "topic", title, None, 0))
        for m in items:
            inner = m[2]
            t = re.search(r"tutor-course-topic-item-title[^>]*>([\s\S]*?)</", inner)
            title = clean_text(t[1]) if t else clean_text(inner)
            url = _abs(m[1], origin)
            if not title:
                title = unquote(url.rstrip("/").split("/")[-1])
            events.append((m.start(1), "lesson", title, url, listed_seconds(inner)))
    events.sort(key=lambda e: e[0])
    seen = set()
    lessons = []
    topic, topic_no, lesson_no, last_topic = "", 0, 0, None
    for _, kind, title, url, length in events:
        if kind == "topic":
            topic = title
            continue
        key = unquote(url).lower()
        if key in seen:
            continue
        seen.add(key)
        if topic != last_topic:
            topic_no += 1
            lesson_no = 0
            last_topic = topic
        lesson_no += 1
        lessons.append({"topic": topic, "topic_no": topic_no, "lesson_no": lesson_no, "title": title, "url": url, "length": length})
    return lessons


def course_job(link, text, final, ctx):
    u = urlparse(final)
    origin = f"{u.scheme}://{u.netloc}"
    slug = re.search(r"/courses/([^/?#]+)", final)[1]
    course_url = f"{origin}/courses/{slug}/"
    host = u.hostname or origin
    browser = ctx.net.browser.name if ctx.net.browser else "your browser"
    course_text = text if "/lesson/" not in final else None
    if course_text is None:
        try:
            course_text, _ = ctx.net.page(course_url)
        except PageError:
            course_text = ""
    title = page_title(course_text or text, slug)
    lesson_url = _abs(final, origin) if "/lesson/" in final else None
    if not lesson_url:
        first = lesson_links(course_text, slug, origin)
        if first:
            lesson_url = first[0]["url"]
    lesson_text = text if lesson_url and "/lesson/" in final else None
    if lesson_url and lesson_text is None:
        try:
            lesson_text, lfinal = ctx.net.page(lesson_url)
            if re.search(r"login|wp-login|register", lfinal):
                lesson_text = None
        except PageError:
            lesson_text = None
    if lesson_text is not None and not logged_in(lesson_text):
        ctx.net.reload_cookies()
        try:
            lesson_text, _ = ctx.net.page(lesson_url)
        except PageError:
            pass
    if lesson_text is None or not logged_in(lesson_text):
        raise VideoError(f"{host} sees you as logged out. Sign in to the site in {browser} (tick 'Remember me' if it's there), then run this again.", False)
    lessons = lesson_links(lesson_text, slug, origin) or lesson_links(course_text or "", slug, origin)
    if not lessons:
        raise VideoError("no lesson list found. Make sure you're signed in and enrolled in the course.", False)
    topics = len({l["topic_no"] for l in lessons})
    say(f"Course: {title}", "green")
    say(f"Found {len(lessons)} lessons in {topics} chapters.")
    if "/lesson/" in link and not ctx.settings.get("yes") and not ask_yes("Download the whole course?", default=True):
        this = next((l for l in lessons if l["url"] == lesson_url), None)
        name = this["title"] if this else page_title(lesson_text, "lesson")
        return Job(name, None, [Item(title=name, url=lesson_url, page=True, referer=lesson_url)], "single", link, page_check=logged_in)
    has_topics = any(l["topic"] for l in lessons)
    items = []
    for idx, l in enumerate(lessons, 1):
        if has_topics:
            folder = (f"{l['topic_no']:02d} - {safe_name(l['topic'], 60)}",)
            name = f"{l['lesson_no']:02d} - {safe_name(l['title'])}"
            tag = f"{l['topic_no']:02d}.{l['lesson_no']:02d}"
            label = f"{tag} {l['topic']} / {l['title']}"
        else:
            folder = ()
            name = f"{idx:03d} - {safe_name(l['title'])}"
            tag = f"{idx:03d}"
            label = f"{tag} {l['title']}"
        items.append(Item(title=l["title"], url=l["url"], page=True, referer=l["url"], folder=folder, name=name,
                          tag=tag, label=label, length=float(l["length"] or 0)))
    return Job(title, safe_name(title), items, "course", link, page_check=logged_in)
