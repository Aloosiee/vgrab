import shutil
from pathlib import Path

from .media import (compose, find_crf, get_track, has_hole, has_vmaf, kind_plan, mux, mux_audio_only,
                    plan_note, shrink)
from .net import Collector, VideoError, fresh, is_temporary
from .sources import list_sources, save_source
from .util import INCOMPLETE_TAG, say


class Saved:
    def __init__(self):
        self.path = None
        self.note = ""
        self.error = ""
        self.temporary = False
        self.bytes_in = 0
        self.expected = 0.0
        self.info = None


def reset(tmp):
    shutil.rmtree(tmp, ignore_errors=True)
    Path(tmp).mkdir(parents=True, exist_ok=True)


def save_video(url, referer, ctx, info=None):
    r = Saved()
    tmp = ctx.tmp
    reset(tmp)
    try:
        vs, aus, info = list_sources(url, referer, ctx.net, ctx.settings, info)
    except VideoError as e:
        r.error, r.temporary = str(e), e.temporary
        return r
    r.info = info
    r.expected = float((info or {}).get("duration") or 0)
    say("  Available: " + ", ".join(s.label for s in vs + aus))
    audio_only = not vs
    vt, at = [], []
    vi = ai = 0
    errors = []
    while True:
        both = vt + at
        vhole = not audio_only and (not vt or has_hole(kind_plan(vt, both)))
        ahole = not at or has_hole(kind_plan(at, both))
        if vhole and vi < len(vs):
            s = vs[vi]
            vi += 1
            if vt:
                say(f"  Downloading the {s.label} video to fill the pieces missing above...", "yellow")
            f, err = save_source(s, f"video{vi}", tmp, ctx.net, f"video {s.label}")
            if err == "DRM":
                r.error = "this video is DRM protected, so it can't be saved"
                return r
            if not f:
                errors.append(err)
                say(f"  The server didn't send the {s.label} video ({err}).", "yellow")
                continue
            tr = get_track(f, "video")
            if not tr.ok:
                say(f"  The {s.label} video came back empty.", "yellow")
                continue
            tr.label = s.label
            if tr.gaps:
                say(f"  The {s.label} video is missing {len(tr.gaps)} piece(s) on the server ({tr.missing:.0f}s).", "yellow")
            vt.append(tr)
            continue
        if ahole and ai < len(aus):
            s = aus[ai]
            ai += 1
            if at:
                say(f"  Downloading {s.label} to fill the pieces missing above...", "yellow")
            f, err = save_source(s, f"audio{ai}", tmp, ctx.net, s.label)
            if err == "DRM":
                r.error = "this video is DRM protected, so it can't be saved"
                return r
            if not f:
                errors.append(err)
                say(f"  The server didn't send the {s.label} track ({err}).", "yellow")
                continue
            tr = get_track(f, "audio")
            if not tr.ok:
                say(f"  The {s.label} track came back empty.", "yellow")
                continue
            tr.label = s.label
            if tr.gaps:
                say(f"  The {s.label} track is missing {len(tr.gaps)} piece(s) on the server ({tr.missing:.0f}s).", "yellow")
            at.append(tr)
            continue
        if ahole and vt and ai >= len(aus):
            added = False
            for v in vt:
                if any(a.file == v.file for a in at):
                    continue
                tr = get_track(v.file, "audio")
                if tr.ok:
                    tr.label = "sound"
                    at.append(tr)
                    added = True
                    break
            if added:
                continue
        break

    def fail(msg):
        r.error = msg
        r.temporary = any(is_temporary(e) for e in errors) or not errors
        return r

    r.bytes_in = sum(Path(f).stat().st_size for f in {t.file for t in vt + at} if Path(f).exists())
    if not audio_only and not vt:
        return fail("the server didn't send any quality of the video" + (f" ({errors[-1]})" if errors else ""))
    if not at:
        if audio_only:
            return fail("the server didn't send the sound" + (f" ({errors[-1]})" if errors else ""))
        return fail("the server didn't send the sound for this video" + (f" ({errors[-1]})" if errors else ""))

    settings = ctx.settings
    crf = int(settings.get("crf", 20))
    if audio_only:
        aplan = kind_plan(at, at)
        if len(aplan) == 1 and aplan[0][0] == 0:
            r.path = mux_audio_only(at[0], Path(tmp) / "merged")
            if not r.path:
                return fail("saving the sound failed (see logs\\ffmpeg-errors.txt)")
            return r
        return fail("the sound has pieces missing on the server")

    both = vt + at
    vplan = kind_plan(vt, both)
    aplan = kind_plan(at, both)
    if len(vplan) == 1 and vplan[0][0] == 0 and len(aplan) == 1 and aplan[0][0] == 0:
        out, encoded = mux(vt[0], at[0], Path(tmp) / "merged", settings, crf)
        if not out:
            return fail("joining picture and sound failed (see logs\\ffmpeg-errors.txt)")
        if settings.get("shrink") and not encoded and out.suffix == ".mp4" and vt[0].codec == "h264":
            scrf = ctx.shrink_crf(out)
            if scrf:
                out = shrink(out, scrf, settings)
        r.path = out
        return r

    notes = plan_note(vplan, vt, "video") + plan_note(aplan, at, "audio")
    note = INCOMPLETE_TAG + "; ".join(notes) if notes else ""
    say("  Putting the pieces together...", "cyan")
    if note:
        say("  " + note[len(INCOMPLETE_TAG):], "yellow")
    else:
        say("  Every missing piece was found in another copy on the server.", "green")
    if settings.get("shrink"):
        crf = ctx.shrink_crf(vt[0].file) or crf
    out = Path(tmp) / "composed.mp4"
    if not compose(vt, at, vplan, aplan, note, crf, out, settings):
        return fail("putting the pieces together failed (see logs\\ffmpeg-errors.txt)")
    r.path = out
    r.note = note
    return r


def save_subs(info, stem, ctx):
    if not info:
        return 0
    if not (info.get("subtitles") or {}):
        return 0
    col = Collector()
    extra = {
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": False,
        "subtitleslangs": ctx.settings.get("subtitle_languages") or ["all", "-live_chat"],
        "subtitlesformat": "srt/vtt/best",
        "outtmpl": {"default": str(stem) + ".%(ext)s"},
        "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"}],
    }
    y = ctx.net.ydl(extra, login=True, collector=col)
    try:
        y.process_ie_result(fresh(info, subtitles=True), download=True)
    except Exception:
        return 0
    return len(list(Path(stem).parent.glob(Path(stem).name + ".*.srt")))


def calibrate(src, ctx, cache_file):
    s = ctx.settings.get("shrink_crf", "auto")
    if str(s).isdigit():
        return int(s)
    if cache_file and cache_file.exists():
        t = cache_file.read_text().strip()
        if t.isdigit():
            return int(t)
    if not has_vmaf():
        say("  This ffmpeg has no VMAF support, so CRF 23 is used. For VMAF: winget install --id Gyan.FFmpeg -e", "yellow")
        return 23
    crf = find_crf(src, ctx.work, ctx.settings)
    if crf and cache_file:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(str(crf))
    return crf
