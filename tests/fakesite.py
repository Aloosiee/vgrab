import http.server
import os
import shutil
import subprocess
import threading
from pathlib import Path
from urllib.parse import urlparse


def make_media(root):
    root = Path(root)
    m = root / "media"
    m.mkdir(parents=True, exist_ok=True)

    def ff(*args, cwd=None):
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, cwd=cwd)

    def src(size, seconds, tone):
        return ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration={seconds}",
                "-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={seconds}"]

    h264 = ["-c:v", "libx264", "-preset", "ultrafast", "-g", "60", "-keyint_min", "60", "-sc_threshold", "0"]
    hls = ["-f", "hls", "-hls_time", "4", "-hls_playlist_type", "vod"]
    ff(*src("1280x720", 12, 440), *h264, "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(m / "main.mp4"))
    ff(*src("1280x720", 4, 880), *h264, "-c:a", "aac", str(m / "trailer-preview.mp4"))
    ff(*src("640x360", 6, 660), *h264, "-c:a", "aac", str(m / "second.mp4"))
    ff(*src("640x360", 6, 550), "-c:v", "libvpx-vp9", "-b:v", "300k", "-deadline", "realtime", "-cpu-used", "8",
       "-c:a", "libopus", str(m / "vp9.webm"))
    main = str(m / "main.mp4")
    (m / "hls1").mkdir(exist_ok=True)
    ff("-i", main, "-c", "copy", *hls, "-hls_segment_filename", str(m / "hls1" / "s%03d.ts"), str(m / "hls1" / "index.m3u8"))
    for d in ("v720", "v360", "aud"):
        (m / "hlsm" / d).mkdir(parents=True, exist_ok=True)
    ff("-i", main, "-an", "-c:v", "copy", *hls, "-hls_segment_filename", str(m / "hlsm/v720/s%03d.ts"), str(m / "hlsm/v720/index.m3u8"))
    ff("-i", main, "-an", "-vf", "scale=640:360", *h264, *hls, "-hls_segment_filename", str(m / "hlsm/v360/s%03d.ts"),
       str(m / "hlsm/v360/index.m3u8"))
    ff("-i", main, "-vn", "-c:a", "copy", *hls, "-hls_segment_filename", str(m / "hlsm/aud/s%03d.aac"), str(m / "hlsm/aud/index.m3u8"))
    (m / "hlsm" / "master.m3u8").write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="English",LANGUAGE="en",DEFAULT=YES,AUTOSELECT=YES,URI="aud/index.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720,CODECS="avc1.64001f,mp4a.40.2",AUDIO="aud"\nv720/index.m3u8\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS="avc1.64001e,mp4a.40.2",AUDIO="aud"\nv360/index.m3u8\n')
    (m / "hlsaes").mkdir(exist_ok=True)
    (m / "hlsaes" / "key.bin").write_bytes(os.urandom(16))
    keyinfo = root / "keyinfo.txt"
    keyinfo.write_text(f"key.bin\n{m / 'hlsaes' / 'key.bin'}\n")
    ff("-i", main, "-c", "copy", *hls, "-hls_key_info_file", str(keyinfo), "-hls_segment_filename", str(m / "hlsaes/s%03d.ts"),
       str(m / "hlsaes/index.m3u8"))
    (m / "hlsf").mkdir(exist_ok=True)
    ff("-i", main, "-c", "copy", *hls, "-hls_segment_type", "fmp4", "-hls_fmp4_init_filename", "init.mp4",
       "-hls_segment_filename", "s%03d.m4s", "index.m3u8", cwd=m / "hlsf")
    (m / "dash").mkdir(exist_ok=True)
    ff("-i", main, "-map", "0:v", "-map", "0:a", "-c", "copy", "-f", "dash", "-seg_duration", "4", "-adaptation_sets",
       "id=0,streams=v id=1,streams=a", "manifest.mpd", cwd=m / "dash")
    (m / "subs.vtt").write_text("WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nHello\n")


def pages(b):
    esc = b.replace("/", "\\/")
    return {
        "video-tag": '<title>Video tag | Site</title><video controls src="/media/main.mp4"></video>',
        "source-hls": '<title>Source HLS</title><video><source src="/media/hlsm/master.m3u8" type="application/x-mpegURL"></video>',
        "source-dash": '<title>Source DASH</title><video><source src="/media/dash/manifest.mpd"></video>',
        "js-escaped": '<title>JS player config</title><script>jwplayer("p").setup({"file":"' + esc + '\\/media\\/hls1\\/index.m3u8"});</script>',
        "json-unicode": '<title>JSON with escapes</title><script type="application/json">{"src":"' + b + '/media/main.mp4?t=1\\u0026e=2"}</script>',
        "data-attr": '<title>Data attribute</title><div data-config="{&quot;hls&quot;:&quot;' + b + '/media/hls1/index.m3u8&quot;}"></div>',
        "lazy": '<title>Lazy video</title><video data-src="/media/main.mp4" class="lazyload"></video>',
        "relative-source": '<title>Relative source</title><video><source src="../media/main.mp4" type="video/mp4"></video>',
        "og-meta": '<title>OG only</title><meta property="og:video" content="' + b + '/media/main.mp4"><meta property="og:title" content="Open Graph Video">',
        "twitter-card": '<title>Card</title><meta name="twitter:player:stream" content="' + b + '/media/second.mp4">',
        "json-ld": '<title>JSON-LD</title><script type="application/ld+json">{"@type":"VideoObject","contentUrl":"' + b + '/media/second.mp4"}</script>',
        "two-videos": '<title>Two lessons</title><video src="/media/main.mp4"></video><p>...</p><video src="/media/second.mp4"></video>',
        "trailer-and-main": '<title>Trailer and main</title><script>var a="' + b + '/media/trailer-preview.mp4"; var b="' + b + '/media/main.mp4";</script>',
        "iframe-same-site": '<title>Iframe player</title><iframe src="https://www.googletagmanager.com/ns.html"></iframe><iframe src="/player/123"></iframe>',
        "no-video": '<title>Just text</title><p>Nothing to see</p><img src="/x.png">',
        "login": '<title>Sign in</title><form action="/login"><input type="password" name="pw"></form>',
        "referer-locked": '<title>Referer locked</title><video src="/locked/main.mp4"></video>',
        "hls-gap": '<title>HLS with gap</title><video><source src="/gap404/master.m3u8"></video>',
        "hls-gap500": '<title>HLS gap 500</title><video><source src="/gap500/master.m3u8"></video>',
        "hls-audiogap": '<title>HLS audio gap</title><video><source src="/audiogap/master.m3u8"></video>',
        "hls-flaky": '<title>HLS flaky</title><video><source src="/flaky/hls1/index.m3u8"></video>',
        "aes": '<title>AES HLS</title><video><source src="/media/hlsaes/index.m3u8"></video>',
        "cmaf": '<title>CMAF HLS</title><video><source src="/media/hlsf/index.m3u8"></video>',
        "vp9": '<title>VP9 webm</title><video src="/media/vp9.webm"></video>',
        "noext": '<title>No extension</title><video src="/stream/abc123"></video>',
        "redirect": '<title>Redirect link</title><video src="/download?id=7"></video>',
        "unicode-title": '<title>Vidéo: a/b \\ c? "quoted" *star* | Site</title><video src="/media/second.mp4"></video>',
        "same-title-a": '<title>Lesson</title><video src="/media/main.mp4"></video>',
        "same-title-b": '<title>Lesson</title><video src="/media/second.mp4"></video>',
        "broken-video": '<title>Broken video</title><video src="/media/missing.mp4"></video>',
    }


def feeds(b):
    def rss(title, items):
        body = "".join(f'<item><title>{t}</title><guid>{g}</guid><enclosure url="{b}{u}" type="video/mp4" length="1"/></item>'
                       for t, g, u in items)
        return f'<?xml version="1.0"?><rss version="2.0"><channel><title>{title}</title><link>{b}/</link>{body}</channel></rss>'

    return {
        "/feed.xml": ("application/rss+xml", rss("Test Podcast", [("Episode One", "e1", "/media/second.mp4"),
                                                                  ("Episode Two", "e2", "/media/main.mp4")])),
        "/feed2.xml": ("application/rss+xml", rss("Feed Two", [("Episode One", "e1", "/stream/ep1"),
                                                              ("Episode Two", "e2", "/stream/ep2")])),
        "/list.xspf": ("application/xspf+xml",
                       '<?xml version="1.0" encoding="UTF-8"?><playlist version="1" xmlns="http://xspf.org/ns/0/"><title>My XSPF</title>'
                       f'<trackList><track><title>Track A</title><location>{b}/stream/a</location></track>'
                       f'<track><title>Track B</title><location>{b}/stream/b</location></track></trackList></playlist>'),
    }


FAULTS = {"/gap404/": ("v720/s001.ts", 404), "/gap500/": ("v720/s001.ts", 500), "/audiogap/": ("aud/s001.aac", 404)}
TYPES = {".m3u8": "application/vnd.apple.mpegurl", ".mpd": "application/dash+xml", ".ts": "video/mp2t", ".m4s": "video/iso.segment",
         ".aac": "audio/aac"}


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class Site:
    def __init__(self, root):
        self.root = Path(root)
        self.requests = []
        self.flaky_seen = set()
        self.lock = threading.Lock()
        self.server = Server(("127.0.0.1", 0), self._handler())
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.pages = pages(self.base)
        self.feeds = feeds(self.base)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def url(self, path):
        return self.base + path

    def _handler(self):
        site = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a, **k):
                super().__init__(*a, directory=str(site.root), **k)

            def log_message(self, *args):
                pass

            def guess_type(self, path):
                return TYPES.get(Path(str(path)).suffix, None) or super().guess_type(path)

            def send_body(self, ctype, body):
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def serve(self, path):
                self.path = path
                return super().do_GET()

            def do_GET(self):
                p = urlparse(self.path).path
                with site.lock:
                    site.requests.append(p)
                if p.startswith("/page/") and p[6:] in site.pages:
                    return self.send_body("text/html; charset=utf-8", "<!doctype html><html><head>" + site.pages[p[6:]] + "</head></html>")
                if p.startswith("/player/"):
                    return self.send_body("text/html; charset=utf-8", '<html><body><video src="/media/main.mp4"></video></body></html>')
                if p in site.feeds:
                    return self.send_body(*site.feeds[p])
                if p.startswith("/locked/"):
                    if "/page/referer-locked" not in (self.headers.get("Referer") or ""):
                        return self.send_error(403)
                    return self.serve("/media/" + p[8:])
                for prefix, (bad, code) in FAULTS.items():
                    if p.startswith(prefix):
                        rest = p[len(prefix):]
                        if rest == bad:
                            return self.send_error(code)
                        return self.serve("/media/hlsm/" + rest)
                if p.startswith("/flaky/"):
                    rest = p[7:]
                    if rest.endswith(".ts"):
                        with site.lock:
                            first = rest not in site.flaky_seen
                            site.flaky_seen.add(rest)
                        if first:
                            return self.send_error(500)
                    return self.serve("/media/" + rest)
                if p.startswith("/stream/"):
                    return self.serve("/media/second.mp4")
                if p in ("/a/clip.mp4", "/b/clip.mp4"):
                    return self.serve("/media/main.mp4" if p.startswith("/a/") else "/media/second.mp4")
                if p == "/download":
                    self.send_response(302)
                    self.send_header("Location", "/media/second.mp4")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return super().do_GET()

        return Handler


def have_ffmpeg():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
