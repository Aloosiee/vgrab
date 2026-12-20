import pytest

from core.find import FEED, find_embeds, iframe_srcs, media_name
from core.job import Item, claim_name
from core.net import Collector, MediaResponse, Net


@pytest.mark.parametrize("url,info,want", [
    ("https://cdn.example.com/videos/My%20Talk.mp4", None, "My Talk"),
    ("https://cdn.example.com/course/lesson-5/hls/master.m3u8", None, "lesson-5"),
    ("https://cdn.example.com/0f3a9c2e1b7d4a6f8e9c0b1a2d3e4f5a/index.m3u8", None, "index"),
    ("https://cdn.example.com/download?id=9", {"id": "download", "title": "download",
                                               "formats": [{"url": "https://cdn.example.com/files/talk.mp4"}]}, "talk"),
    ("https://cdn.example.com/a.mp4", {"id": "a", "title": "Real title from metadata"}, "Real title from metadata"),
    ("https://cdn.example.com/", None, "cdn.example.com"),
])
def test_media_name(url, info, want):
    assert media_name(url, info) == want


def test_iframe_srcs_skips_trackers_and_known_players():
    page = ('<iframe src="https://www.googletagmanager.com/ns.html?id=1"></iframe>'
            '<iframe src="/player/9"></iframe><iframe data-src="https://other.example/embed/4"></iframe>'
            '<iframe src="https://example.com/watch"></iframe>')
    assert iframe_srcs(page, "https://example.com/watch") == ["https://example.com/player/9", "https://other.example/embed/4"]


def test_video_tag_without_extension_is_found():
    assert find_embeds('<video src="/stream/abc"></video><picture><source src="/a.webp"></picture>',
                       "https://example.com/p") == ["https://example.com/stream/abc"]


@pytest.mark.parametrize("text,feed", [
    ('<?xml version="1.0"?>\n<rss version="2.0"><channel>', True),
    ("<?xml version='1.0'?><!-- c --><feed xmlns='http://www.w3.org/2005/Atom'>", True),
    ('<?xml version="1.0"?><playlist xmlns="http://xspf.org/ns/0/">', True),
    ("<!doctype html><html><head><title>rss</title>", False),
])
def test_feed_detection(text, feed):
    assert bool(FEED.match(text)) is feed


def test_fragment_retries_count_as_fragment_trouble():
    c = Collector()
    c.debug("[download] Got error: HTTP Error 404: Not Found. Retrying fragment 2 (1/5)...")
    assert c.warnings_about_fragments()


def test_page_stops_at_media_without_reading_it(site):
    net = Net({"browser": "none"}, site.base)
    with pytest.raises(MediaResponse) as e:
        net.page(site.url("/stream/x"), media_check=True)
    assert e.value.url.endswith("/stream/x")
    text, _ = net.page(site.url("/page/video-tag"), media_check=True)
    assert "Video tag" in text


def test_claim_name(tmp_path):
    a = Item(title="Lesson", url="https://x.example/a")
    claim_name(a, tmp_path)
    (tmp_path / "Lesson.mp4").write_bytes(b"x")
    same = Item(title="Lesson", url="https://x.example/a#t=3")
    claim_name(same, tmp_path)
    assert same.name == "Lesson"
    other = Item(title="Lesson", url="https://x.example/b")
    claim_name(other, tmp_path)
    assert other.name == "Lesson (2)"
    legacy = Item(title="Old", url="https://x.example/c")
    (tmp_path / "Old.mp4").write_bytes(b"x")
    claim_name(legacy, tmp_path)
    assert legacy.name == "Old"
