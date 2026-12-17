import json
import os
import re
import shutil
from pathlib import Path

from .util import INCOMPLETE_TAG, clock, ffmpeg, ffprobe, fmt_num, num, say, save_debug

GAP_SECONDS = 0.5
MP4_VIDEO = {"h264", "hevc", "av1", "vp9", "mpeg4"}
MP4_AUDIO = {"aac", "mp3", "opus", "ac3", "eac3", "flac", "alac"}
UNTIMED = {"aac", "mp3", "ac3", "eac3"}


def _streams(path, entries):
    out = ffprobe(["-show_entries", entries, "-of", "json", str(path)])
    try:
        return json.loads(out or "{}")
    except ValueError:
        return {}


def container_name(path):
    out = ffprobe(["-show_entries", "format=format_name", "-of", "default=nw=1:nk=1", str(path)])
    return (out or "").strip().splitlines()[0] if (out or "").strip() else ""


def _comment(fmt):
    tags = fmt.get("tags") or {}
    for k, v in tags.items():
        if k.lower() == "comment":
            return v
    return ""


def check_file(path):
    r = {"ok": False, "reason": "", "seconds": 0.0, "note": ""}
    path = Path(path)
    if not path.exists():
        r["reason"] = "file missing"
        return r
    try:
        data = json.loads(ffprobe(["-count_packets", "-show_entries",
                                   "stream=codec_type,codec_name,avg_frame_rate,sample_rate,duration,nb_read_packets"
                                   ":stream_disposition=attached_pic:format=duration:format_tags=comment",
                                   "-of", "json", str(path)]) or "{}")
    except ValueError:
        data = {}
    if not data.get("streams"):
        r["reason"] = "the file can't be read"
        return r
    fmt = data.get("format") or {}
    r["note"] = _comment(fmt)
    total = num(fmt.get("duration"))
    video = audio = None
    for s in data.get("streams") or []:
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic") and video is None:
            video = s
        if s.get("codec_type") == "audio" and audio is None:
            audio = s
    audio_only = path.suffix.lower() == ".m4a"
    if video is None and not audio_only:
        r["reason"] = "no video track"
        return r
    if audio is None:
        r["reason"] = "no sound track"
        return r
    vd = num(video.get("duration")) or total if video else 0.0
    ad = num(audio.get("duration")) or total
    r["seconds"] = vd or ad
    if video:
        if vd > 0 and ad > 0 and vd - ad > 1.5:
            r["reason"] = f"sound stops {vd - ad:.0f}s before the picture"
            return r
        fps = num(video.get("avg_frame_rate"))
        vp = num(video.get("nb_read_packets"))
        if fps > 0 and vd > 0 and vp > 0:
            missing = (vd * fps - vp) / fps
            if missing > 1.5:
                r["reason"] = f"about {missing:.0f} seconds of picture missing"
                return r
    rate = num(audio.get("sample_rate"))
    ap = num(audio.get("nb_read_packets"))
    frame = {"mp3": 1152, "opus": 960}.get(audio.get("codec_name"), 1024)
    if audio.get("codec_name") in ("aac", "mp3", "opus", "ac3", "eac3") and rate > 0 and ad > 0 and ap > 0:
        frame = 1536 if audio.get("codec_name") in ("ac3", "eac3") else frame
        missing = ad - ap * frame / rate
        if missing > 1.5:
            r["reason"] = f"about {missing:.0f} seconds of sound missing"
            return r
    r["ok"] = True
    return r


class Track:
    def __init__(self, file, kind):
        self.file = str(file)
        self.kind = kind
        self.ok = False
        self.label = ""
        self.height = 0
        self.width = 0
        self.fps = ""
        self.rate = 0
        self.channels = 0
        self.bitrate = 0
        self.codec = ""
        self.start = 0.0
        self.end = 0.0
        self.gaps = []

    @property
    def missing(self):
        return sum(b - a for a, b in self.gaps)


def get_track(file, kind):
    t = Track(file, kind)
    sel = "a:0" if kind == "audio" else "v:0"
    raw = ffprobe(["-select_streams", sel, "-show_entries", "stream=codec_name,width,height,r_frame_rate,sample_rate,channels,bit_rate",
                   "-of", "json", str(file)])
    try:
        streams = json.loads(raw or "{}").get("streams") or []
    except ValueError:
        streams = []
    if not streams:
        return t
    s = streams[0]
    t.codec = s.get("codec_name") or ""
    t.width = int(num(s.get("width")))
    t.height = int(num(s.get("height")))
    t.fps = s.get("r_frame_rate") or ""
    t.rate = int(num(s.get("sample_rate")))
    t.channels = int(num(s.get("channels")))
    t.bitrate = int(num(s.get("bit_rate")))
    lines = ffprobe(["-select_streams", sel, "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(file)])
    pk = []
    for ln in (lines or "").splitlines():
        f = ln.strip().split(",")
        try:
            p = float(f[0])
        except (ValueError, IndexError):
            continue
        try:
            d = float(f[1]) if len(f) > 1 else 0.0
        except ValueError:
            d = 0.0
        pk.append((p, d))
    if len(pk) < 2:
        return t
    pk.sort()
    step = 0.0
    if kind == "audio" and t.rate > 0:
        step = 1024.0 / t.rate
    elif num(t.fps) > 0:
        step = 1.0 / num(t.fps)
    gaps = []
    dur = pk[0][1] if pk[0][1] > 0 else step
    end = pk[0][0] + dur
    for p, d in pk[1:]:
        if p - end > GAP_SECONDS:
            gaps.append((end, p))
        dur = d if d > 0 else step
        if p + dur > end:
            end = p + dur
    t.start = pk[0][0]
    t.end = end
    t.gaps = gaps
    t.ok = True
    return t


def get_plan(tracks, t0, t1):
    pts = [t0, t1]
    for tr in tracks:
        xs = [tr.start, tr.end] + [x for g in tr.gaps for x in g]
        pts += [x for x in xs if t0 < x < t1]
    pts.sort()
    raw = []
    for a, b in zip(pts, pts[1:]):
        if b - a < 0.001:
            continue
        mid = (a + b) / 2
        src = -1
        for k, tr in enumerate(tracks):
            if mid < tr.start or mid >= tr.end:
                continue
            if any(ga <= mid < gb for ga, gb in tr.gaps):
                continue
            src = k
            break
        raw.append([src, a, b])
    out = []
    for pc in raw:
        if out and (out[-1][0] == pc[0] or pc[2] - pc[1] < 0.2):
            out[-1][2] = pc[2]
            continue
        out.append(pc)
    if len(out) > 1 and out[0][2] - out[0][1] < 0.2:
        out[1][1] = out[0][1]
        out.pop(0)
    if len(out) > 1 and out[0][0] < 0 and out[0][2] - out[0][1] < 1.5:
        out.pop(0)
    if len(out) > 1 and out[-1][0] < 0 and out[-1][2] - out[-1][1] < 1.5:
        out.pop()
    return out


def kind_plan(tracks, everything):
    if not tracks:
        return []
    g = min(t.start for t in everything)
    e = max(t.end for t in everything)
    t0 = min(t.start for t in tracks)
    if t0 - g > 3:
        t0 = g
    return get_plan(tracks, t0, e)


def has_hole(plan):
    return not plan or any(pc[0] < 0 for pc in plan)


def plan_note(plan, tracks, kind):
    groups = {}
    for src, a, b in plan:
        if src == 0 or (kind == "audio" and src >= 0):
            continue
        if src < 0:
            key = "sound silent" if kind == "audio" else "picture black"
        else:
            key = f"picture at {tracks[src].height}p"
        g = groups.setdefault(key, {"sec": 0.0, "at": []})
        g["sec"] += b - a
        g["at"].append(clock(a - plan[0][1]))
    parts = []
    for key, g in groups.items():
        at = g["at"]
        more = f" and {len(at) - 8} more" if len(at) > 8 else ""
        parts.append(f"{key} {max(1, round(g['sec']))}s at {' '.join(at[:8])}{more}")
    return parts


def note_loss(note):
    if not note.startswith(INCOMPLETE_TAG):
        return 0.0
    bad = sum(float(m) for m in re.findall(r"(?:sound silent|picture black) (\d+)s", note))
    low = sum(float(m) for m in re.findall(r"picture at \d+p (\d+)s", note))
    return bad * 1000 + low


def _graph(parts, plan, tracks, kind, input_of, out_label):
    uses = {}
    for src, _, _ in plan:
        if src >= 0:
            uses[src] = uses.get(src, 0) + 1
    pre, sel = ("a", "a:0") if kind == "audio" else ("v", "v:0")
    nxt = {}
    for k, n in uses.items():
        labels = "".join(f"[{pre}{k}_{i}]" for i in range(n))
        split, passthru = ("asplit", "anull") if kind == "audio" else ("split", "null")
        parts.append(f"[{input_of[k]}:{sel}]{passthru}{labels}" if n == 1 else f"[{input_of[k]}:{sel}]{split}={n}{labels}")
        nxt[k] = 0
    best = tracks[0]
    outs = ""
    j = 0
    for src, a0, b0 in plan:
        a = fmt_num(a0 - 0.001)
        b = fmt_num(b0 - 0.001)
        length = fmt_num(b0 - a0)
        o = f"[{pre}p{j}]"
        if kind == "audio":
            cl = "mono" if best.channels == 1 else (f"{best.channels}c" if best.channels > 2 else "stereo")
            rate = best.rate if best.rate > 0 else 48000
            tail = f"aresample={rate},aformat=sample_fmts=fltp:channel_layouts={cl}"
            if src >= 0:
                inp = f"[{pre}{src}_{nxt[src]}]"
                nxt[src] += 1
                parts.append(f"{inp}atrim=start={a}:end={b},asetpts=PTS-STARTPTS,{tail}{o}")
            else:
                parts.append(f"anullsrc=r={rate}:cl={cl},atrim=duration={length},{tail}{o}")
        else:
            w = best.width - best.width % 2
            h = best.height - best.height % 2
            fps = best.fps if num(best.fps) > 0 else "25"
            tail = f"scale={w}:{h}:flags=lanczos,setsar=1,format=yuv420p"
            if src >= 0:
                inp = f"[{pre}{src}_{nxt[src]}]"
                nxt[src] += 1
                parts.append(f"{inp}trim=start={a}:end={b},setpts=PTS-STARTPTS,{tail}{o}")
            else:
                parts.append(f"color=c=black:s={w}x{h}:r={fps}:d={length},{tail}{o}")
        outs += o
        j += 1
    if kind == "audio":
        parts.append(f"{outs}concat=n={j}:v=0:a=1{out_label}")
    else:
        parts.append(f"{outs}concat=n={j}:v=1:a=0{out_label}")


def x264_args(settings, crf):
    return ["-c:v", "libx264", "-preset", settings.get("preset", "slow"), "-pix_fmt", "yuv420p", "-crf", str(crf)]


def audio_kbps(track):
    k = round(track.bitrate / 1000) if track.bitrate else 0
    if k < 128:
        k = 192
    return min(k, 320)


def compose(vt, at, vplan, aplan, note, crf, out, settings):
    inputs = []
    index = {}

    def input_for(tr):
        if tr.file not in index:
            index[tr.file] = len(inputs)
            inputs.append(tr.file)
        return index[tr.file]

    v_in = {src: input_for(vt[src]) for src, _, _ in vplan if src >= 0}
    a_in = {src: input_for(at[src]) for src, _, _ in aplan if src >= 0}
    parts = []
    _graph(parts, vplan, vt, "video", v_in, "[vout]")
    _graph(parts, aplan, at, "audio", a_in, "[aout]")
    graph = ";".join(parts)
    save_debug("last-filter.txt", graph)
    args = ["-copyts"]
    for f in inputs:
        args += ["-i", f]
    args += ["-filter_complex", graph, "-map", "[vout]", "-map", "[aout]"] + x264_args(settings, crf)
    args += ["-c:a", "aac", "-b:a", f"{audio_kbps(at[0])}k", "-movflags", "+faststart"]
    if note:
        args += ["-metadata", f"comment={note}"]
    args.append(str(out))
    say(f"  Encoding (h264, CRF {crf})...", "cyan")
    total = vplan[-1][2] - vplan[0][1] if vplan else 0.0
    return ffmpeg(args, show_stats=True, total=total) == 0 and Path(out).exists()


def mux(vtrack, atrack, out_stem, settings, crf):
    mode = settings.get("format", "h264")
    vcodec, acodec = vtrack.codec, atrack.codec
    if mode == "h264":
        vcopy = vcodec == "h264"
        acopy = acodec in ("aac", "mp3")
        ext = ".mp4"
    else:
        vcopy = acopy = True
        ext = ".mp4" if vcodec in MP4_VIDEO and acodec in MP4_AUDIO else ".mkv"
    out = Path(str(out_stem) + ext)
    args = ["-i", vtrack.file]
    same = vtrack.file == atrack.file
    if not same:
        args += ["-i", atrack.file]
    args += ["-map", "0:v:0", "-map", ("0" if same else "1") + ":a:0"]
    vargs = ["-c:v", "copy"] if vcopy else x264_args(settings, crf) + ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    aargs = ["-c:a", "copy"] if acopy else ["-c:a", "aac", "-b:a", f"{audio_kbps(atrack)}k"]
    tail = ["-movflags", "+faststart"] if ext == ".mp4" else []
    if not vcopy:
        say(f"  Converting the {vcodec or 'video'} picture to h264 (CRF {crf})...", "cyan")
    total = max(0.0, vtrack.end - vtrack.start)
    rc = ffmpeg(args + vargs + aargs + tail + [str(out)], show_stats=not vcopy, total=total, label="converting")
    if rc != 0 and acopy:
        rc = ffmpeg(args + vargs + ["-c:a", "aac", "-b:a", f"{audio_kbps(atrack)}k"] + tail + [str(out)],
                    show_stats=not vcopy, total=total, label="converting")
    if rc != 0 or not out.exists():
        return None, False
    return out, not vcopy


def mux_audio_only(atrack, out_stem):
    out = Path(str(out_stem) + ".m4a")
    acopy = atrack.codec in ("aac", "alac")
    aargs = ["-c:a", "copy"] if acopy else ["-c:a", "aac", "-b:a", f"{audio_kbps(atrack)}k"]
    rc = ffmpeg(["-i", atrack.file, "-map", "0:a:0", "-vn"] + aargs + ["-movflags", "+faststart", str(out)])
    return out if rc == 0 and out.exists() else None


def duration(file):
    return num((ffprobe(["-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(file)]) or "").strip())


def has_vmaf():
    from .util import run
    try:
        return "libvmaf" in run(["ffmpeg", "-hide_banner", "-filters"]).stdout
    except OSError:
        return False


def _vmaf(distorted, reference):
    from .util import run
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(distorted), "-i", str(reference), "-lavfi",
             f"[0:v][1:v]libvmaf=n_threads={os.cpu_count() or 4}", "-f", "null", "-"])
    m = re.search(r"VMAF score[:=]\s*([\d.]+)", p.stderr or "")
    return float(m[1]) if m else -1.0


def find_crf(src, work, settings):
    target = float(settings.get("shrink_vmaf", 95))
    crfs = [16, 18, 20, 22, 24, 26, 28]
    cal = Path(work) / "calibrate"
    shutil.rmtree(cal, ignore_errors=True)
    cal.mkdir(parents=True)
    say(f"  Finding the smallest setting that still scores VMAF {target:g} or higher...", "cyan")
    total = duration(src)
    sample = 20
    length = min(sample, max(1, int(total)))
    starts = [max(0, total * x - length / 2) for x in (0.2, 0.5, 0.8)] if total >= 3 * sample else [0]
    refs = []
    for i, s in enumerate(starts):
        ref = cal / f"ref{i}.mkv"
        if ffmpeg(["-ss", f"{s:.3f}", "-i", str(src), "-t", str(length), "-an", "-c:v", "libx264", "-preset", "ultrafast",
                   "-qp", "0", "-pix_fmt", "yuv420p", str(ref)]) == 0 and ref.exists():
            refs.append(ref)
    if not refs:
        say("  Couldn't cut test clips.", "yellow")
        return None
    lo, hi, best = 0, len(crfs) - 1, -1
    while lo <= hi:
        mid = (lo + hi) // 2
        worst = 101.0
        for i, ref in enumerate(refs):
            cand = cal / f"crf{crfs[mid]}-{i}.mkv"
            if ffmpeg(["-i", str(ref), "-an"] + x264_args(settings, crfs[mid]) + [str(cand)]) != 0:
                return None
            score = _vmaf(cand, ref)
            cand.unlink(missing_ok=True)
            if score < 0:
                say("  VMAF test failed.", "red")
                return None
            worst = min(worst, score)
        say(f"  CRF {crfs[mid]}: lowest sample VMAF {worst:.2f}")
        if worst >= target:
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    shutil.rmtree(cal, ignore_errors=True)
    crf = crfs[best] if best >= 0 else crfs[0]
    say(f"  Using CRF {crf}.", "green")
    return crf


def shrink(src, crf, settings):
    out = Path(src).with_name("shrunk.mp4")
    say(f"  Encoding (h264, CRF {crf})...", "cyan")
    args = ["-i", str(src), "-map", "0:v:0", "-map", "0:a?"] + x264_args(settings, crf) + ["-c:a", "copy", "-movflags", "+faststart", str(out)]
    if ffmpeg(args, show_stats=True, total=duration(src)) != 0 or not out.exists():
        say("  Encoding failed. Keeping the original.", "yellow")
        return Path(src)
    before, after = Path(src).stat().st_size, out.stat().st_size
    if after >= before * 0.95:
        say("  The encoded file wasn't smaller. Keeping the original.", "yellow")
        out.unlink(missing_ok=True)
        return Path(src)
    say(f"  {before / 2**20:.1f} MB -> {after / 2**20:.1f} MB", "green")
    return out
