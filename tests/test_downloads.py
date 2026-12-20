import pytest

from conftest import probe

H264 = {"vcodec": "h264", "acodec": "aac"}

SINGLE = [
    ("/media/main.mp4", [], "main.mp4", {**H264, "height": 720}),
    ("/media/vp9.webm", [], "vp9.mp4", {**H264, "height": 360}),
    ("/media/hls1/index.m3u8", [], "hls1.mp4", {**H264, "height": 720}),
    ("/media/hlsm/master.m3u8", [], "hlsm.mp4", {**H264, "height": 720}),
    ("/media/dash/manifest.mpd", [], "manifest.mp4", {**H264, "height": 720}),
    ("/download?id=9", [], "second.mp4", {**H264, "height": 360}),
    ("/stream/clip", [], "clip.mp4", {**H264, "height": 360}),
    ("/page/video-tag", [], "Video tag.mp4", {**H264, "height": 720}),
    ("/page/source-hls", [], "Source HLS.mp4", {**H264, "height": 720}),
    ("/page/source-dash", [], "Source DASH.mp4", {**H264, "height": 720}),
    ("/page/js-escaped", [], "JS player config.mp4", {**H264, "height": 720}),
    ("/page/json-unicode", [], "JSON with escapes.mp4", {**H264, "height": 720}),
    ("/page/data-attr", [], "Data attribute.mp4", {**H264, "height": 720}),
    ("/page/lazy", [], "Lazy video.mp4", {**H264, "height": 720}),
    ("/page/relative-source", [], "Relative source.mp4", {**H264, "height": 720}),
    ("/page/og-meta", [], "Open Graph Video.mp4", {**H264, "height": 720}),
    ("/page/twitter-card", [], "Card.mp4", {**H264, "height": 360}),
    ("/page/json-ld", [], "JSON-LD.mp4", {**H264, "height": 360}),
    ("/page/trailer-and-main", [], "Trailer and main.mp4", {**H264, "height": 720}),
    ("/page/iframe-same-site", [], "Iframe player.mp4", {**H264, "height": 720}),
    ("/page/referer-locked", [], "Referer locked.mp4", {**H264, "height": 720}),
    ("/page/hls-flaky", [], "HLS flaky.mp4", {**H264, "height": 720}),
    ("/page/aes", [], "AES HLS.mp4", {**H264, "height": 720}),
    ("/page/cmaf", [], "CMAF HLS.mp4", {**H264, "height": 720}),
    ("/page/vp9", [], "VP9 webm.mp4", {**H264, "height": 360}),
    ("/page/vp9", ["--original"], "VP9 webm.mp4", {"vcodec": "vp9", "acodec": "opus"}),
    ("/page/source-hls", ["--max-height", "360"], "Source HLS.mp4", {**H264, "height": 360}),
    ("/page/noext", [], "No extension.mp4", {**H264, "height": 360}),
    ("/page/redirect", [], "Redirect link.mp4", {**H264, "height": 360}),
    ("/page/unicode-title", [], 'Vidéo_ a_b _ c_ _quoted_ _star_.mp4', H264),
]


@pytest.mark.parametrize("path,args,name,want", SINGLE, ids=[f"{c[0]} {' '.join(c[1])}".strip() for c in SINGLE])
def test_single(site, vgrab, path, args, name, want):
    r = vgrab(site.url(path), *args)
    assert r.rc == 0, r.text
    assert r.files() == [name], r.text
    got = probe(r.out / name)
    assert {k: got[k] for k in want} == want
    assert got["seconds"] > 3
    assert got["comment"] == ""


@pytest.mark.parametrize("path,files", [
    ("/page/two-videos", ["Two lessons/01 - Two lessons 1.mp4", "Two lessons/02 - Two lessons 2.mp4"]),
    ("/feed.xml", ["Test Podcast/01 - Episode One.mp4", "Test Podcast/02 - Episode Two.mp4"]),
    ("/feed2.xml", ["Feed Two/01 - Episode One.mp4", "Feed Two/02 - Episode Two.mp4"]),
    ("/list.xspf", ["My XSPF/01 - Track A.mp4", "My XSPF/02 - Track B.mp4"]),
])
def test_lists(site, vgrab, path, files):
    r = vgrab(site.url(path))
    assert r.rc == 0, r.text
    assert r.files() == files, r.text


def test_items(site, vgrab):
    r = vgrab(site.url("/feed.xml"), "--items", "2")
    assert r.rc == 0, r.text
    assert r.files() == ["Test Podcast/02 - Episode Two.mp4"], r.text


def test_zip(site, vgrab):
    r = vgrab(site.url("/page/two-videos"), "--zip")
    assert r.rc == 0, r.text
    assert r.files() == ["Two lessons.zip", "Two lessons/01 - Two lessons 1.mp4", "Two lessons/02 - Two lessons 2.mp4"], r.text


def test_missing_video_piece_is_filled_from_lower_quality(site, vgrab):
    r = vgrab(site.url("/page/hls-gap"))
    assert r.rc == 0, r.text
    got = probe(r.out / "HLS with gap.mp4")
    assert got["height"] == 720
    assert got["comment"].startswith("incomplete on server: picture at 360p 4s at 0:0"), got


def test_missing_sound_piece_is_filled_with_silence(site, vgrab):
    r = vgrab(site.url("/page/hls-audiogap"))
    assert r.rc == 0, r.text
    got = probe(r.out / "HLS audio gap.mp4")
    assert got["height"] == 720
    assert "sound silent 4s" in got["comment"], got
    assert abs(got["seconds"] - 12) < 0.5


@pytest.mark.slow
def test_server_error_piece_is_filled_from_lower_quality(site, vgrab):
    r = vgrab(site.url("/page/hls-gap500"))
    assert r.rc == 0, r.text
    got = probe(r.out / "HLS gap 500.mp4")
    assert got["height"] == 720
    assert "picture at 360p" in got["comment"], got


@pytest.mark.parametrize("path,message", [
    ("/page/no-video", "no video found on the page"),
    ("/page/login", "The page asks for a login"),
    ("/page/does-not-exist", "couldn't open the page (HTTP 404)"),
    ("/page/broken-video", "Failed:"),
])
def test_failures_exit_nonzero(site, vgrab, path, message):
    r = vgrab(site.url(path))
    assert r.rc == 1, r.text
    assert message in r.text
    assert r.files() == []


def test_second_run_skips_and_damaged_file_is_downloaded_again(site, vgrab):
    url = site.url("/page/two-videos")
    assert vgrab(url).rc == 0
    r = vgrab(url)
    assert r.rc == 0 and "Everything is already saved." in r.text, r.text
    f = r.out / "Two lessons" / "01 - Two lessons 1.mp4"
    f.write_bytes(f.read_bytes()[: f.stat().st_size // 2])
    r = vgrab(url)
    assert r.rc == 0, r.text
    assert "Downloading 1 video(s)" in r.text
    assert probe(f)["seconds"] > 11


def test_same_name_from_different_links_is_kept_apart(site, vgrab):
    assert vgrab(site.url("/page/same-title-a")).rc == 0
    r = vgrab(site.url("/page/same-title-b"))
    assert r.rc == 0, r.text
    assert r.files() == ["Lesson (2).mp4", "Lesson.mp4"]
    assert probe(r.out / "Lesson.mp4")["height"] == 720
    assert probe(r.out / "Lesson (2).mp4")["height"] == 360
    again = vgrab(site.url("/page/same-title-b"))
    assert "Already saved and complete" in again.text and again.files() == r.files()


def test_direct_links_with_the_same_file_name(site, vgrab):
    assert vgrab(site.url("/a/clip.mp4")).rc == 0
    r = vgrab(site.url("/b/clip.mp4"))
    assert r.rc == 0, r.text
    assert r.files() == ["clip (2).mp4", "clip.mp4"]


def test_direct_file_is_downloaded_once(site, vgrab):
    before = site.requests.count("/media/main.mp4")
    assert vgrab(site.url("/media/main.mp4")).rc == 0
    assert site.requests.count("/media/main.mp4") - before <= 2


def test_check_folder(site, vgrab):
    assert vgrab(site.url("/page/two-videos")).rc == 0
    r = vgrab("unused", "--check", str(vgrab.out / "Two lessons"))
    assert r.rc == 0, r.text
    assert "complete: 2" in r.text
