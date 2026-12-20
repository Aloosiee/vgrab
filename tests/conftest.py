import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakesite import Site, have_ffmpeg, make_media  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: takes a minute or more because of server retries")


@pytest.fixture(scope="session")
def site(tmp_path_factory):
    if not have_ffmpeg():
        pytest.skip("ffmpeg and ffprobe are needed")
    root = tmp_path_factory.mktemp("www")
    make_media(root)
    with Site(root) as s:
        yield s


class Run:
    def __init__(self, rc, text, out):
        self.rc = rc
        self.text = text
        self.out = out

    def files(self):
        return sorted(str(f.relative_to(self.out)).replace("\\", "/") for f in self.out.rglob("*")
                      if f.is_file() and ".vgrab" not in f.parts and f.suffix in (".mp4", ".mkv", ".m4a", ".srt", ".zip"))


@pytest.fixture
def vgrab(tmp_path):
    home = tmp_path / "home"
    out = tmp_path / "out"
    home.mkdir()
    out.mkdir()

    def run(url, *args, timeout=600):
        env = dict(os.environ, VGRAB_HOME=str(home), NO_COLOR="1", PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, str(ROOT / "vgrab.py"), url, "-o", str(out), "-y", "--no-retry", *args],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=str(home), timeout=timeout)
        return Run(p.returncode, p.stdout + p.stderr, out)

    run.out = out
    run.home = home
    return run


def probe(path):
    p = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,codec_name,height:format=duration:format_tags=comment", "-of", "json", str(path)],
                       capture_output=True, text=True)
    d = json.loads(p.stdout or "{}")
    v = next((s for s in d.get("streams", []) if s["codec_type"] == "video"), {})
    a = next((s for s in d.get("streams", []) if s["codec_type"] == "audio"), {})
    fmt = d.get("format", {})
    return {"vcodec": v.get("codec_name"), "height": v.get("height"), "acodec": a.get("codec_name"),
            "seconds": float(fmt.get("duration") or 0), "comment": (fmt.get("tags") or {}).get("comment", "")}
