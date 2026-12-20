import ctypes
import json
import os
import re
import shutil
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .util import (CANCEL, INCOMPLETE_TAG, VIDEO_EXTS, check_cancel, clock, end_status, item_progress, log_file, safe_name,
                   save_debug, say, size_text, status)

META = ".vgrab"


@dataclass
class Item:
    title: str
    url: str
    page: bool = False
    referer: str = None
    folder: tuple = ()
    name: str = ""
    tag: str = ""
    label: str = ""
    length: float = 0.0
    info: dict = field(default=None, repr=False)
    state: str = ""
    reason: str = ""
    note: str = ""
    seconds: float = 0.0
    failure: str = ""
    temporary: bool = False

    def __post_init__(self):
        self.folder = tuple(self.folder or ())
        if not self.name:
            self.name = safe_name(self.title, 100)
        if not self.label:
            self.label = self.title

    def stem(self, base):
        return Path(base).joinpath(*self.folder, self.name)

    def existing(self, base):
        s = self.stem(base)
        for ext in VIDEO_EXTS:
            p = s.with_name(s.name + ext)
            if p.exists():
                return p
        return None


@dataclass
class Job:
    title: str
    folder: str
    items: list
    kind: str
    origin: str
    page_check: object = None

    def base(self, out):
        return Path(out) / self.folder if self.folder else Path(out)


def meta_dir(base):
    meta = Path(base) / META
    meta.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            ctypes.windll.kernel32.SetFileAttributesW(str(meta), 0x2)
        except Exception:
            pass
    return meta


def source_key(url):
    return re.sub(r"#.*$", "", (url or "").strip()).rstrip("/")


def claim_name(item, base):
    f = meta_dir(base) / "sources.json"
    try:
        names = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        names = {}
    key = source_key(item.url)
    stem = item.name
    n = 1
    while True:
        owner = names.get(item.name.lower())
        if owner == key or item.existing(base) is None or owner is None:
            break
        n += 1
        item.name = f"{stem} ({n})"
    if item.name != stem:
        say(f"Another video is already saved as {stem}, so this one is saved as {item.name}.", "yellow")
    names[item.name.lower()] = key
    f.write_text(json.dumps(names, ensure_ascii=False, indent=1), encoding="utf-8")


def save_meta(job, base):
    if not job.folder:
        return
    meta = meta_dir(base)
    keep = ("title", "url", "page", "referer", "folder", "name", "tag", "label", "length")
    data = {"title": job.title, "kind": job.kind, "origin": job.origin,
            "items": [{k: v for k, v in asdict(i).items() if k in keep} for i in job.items]}
    (meta / "items.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def load_meta(base):
    p = Path(base) / META / "items.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    items = [Item(**i) for i in data["items"]]
    return Job(data["title"], Path(base).name, items, data.get("kind", "list"), data.get("origin", ""))


def update_state(item, base):
    from .media import check_file
    item.reason = item.note = ""
    item.seconds = 0.0
    f = item.existing(base)
    if not f:
        item.state = "missing"
        return
    c = check_file(f)
    item.seconds = c["seconds"]
    item.note = c["note"]
    if not c["ok"]:
        item.state, item.reason = "broken", c["reason"]
    elif c["note"].startswith(INCOMPLETE_TAG):
        item.state = "incomplete"
    else:
        item.state = "ok"


def move_extra_files(job, base):
    base = Path(base)
    if not job.folder or not base.is_dir():
        return
    stems = {str(i.stem(base)).lower() for i in job.items}
    files = [f for f in base.rglob("*") if f.is_file() and META not in f.parts and f.name not in ("desktop.ini", "Thumbs.db")]

    def expected(f):
        s = str(f).lower()
        return any(s.startswith(st + ".") for st in stems)

    extra = [f for f in files if not expected(f)]
    if not extra:
        return
    if len(extra) > 5 and len(extra) > len(files) / 2:
        say(f"{len(extra)} of the {len(files)} saved files don't match the video list, so nothing was moved.", "yellow")
        return
    dest = Path(str(base) + " - extra files")
    for f in extra:
        rel = f.relative_to(base)
        to = dest / rel
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), str(to))
    for d in sorted((d for d in base.rglob("*") if d.is_dir() and META not in d.parts), key=lambda d: len(str(d)), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass
    say(f"Moved {len(extra)} file(s) that aren't in the video list (or have an old name) to:", "yellow")
    say(f"  {dest}")
    for f in extra:
        say(f"  {f.relative_to(base)}")
    say()


def show_states(items, noun="Videos"):
    ok = [i for i in items if i.state == "ok"]
    inc = [i for i in items if i.state == "incomplete"]
    missing = [i for i in items if i.state == "missing"]
    broken = [i for i in items if i.state == "broken"]
    say()
    say(f"{noun}: {len(items)}   complete: {len(ok)}   saved with pieces the server can't send: {len(inc)}   "
        f"not downloaded: {len(missing)}   saved with gaps: {len(broken)}", "green")
    if inc:
        say("Saved, but the server is missing pieces of these (filled from a lower quality or with silence):", "yellow")
        for i in inc:
            say(f"  {i.label}: {i.note[len(INCOMPLETE_TAG):]}")
    if broken:
        say("Saved with gaps, will be downloaded again:", "yellow")
        for i in broken:
            say(f"  {i.label}: {i.reason}")
    if missing and len(missing) < len(items):
        say("Not downloaded yet:", "yellow")
        for i in missing[:15]:
            say(f"  {i.label}")
        if len(missing) > 15:
            say(f"  ...and {len(missing) - 15} more")


def length_warnings(items):
    out = []
    for i in items:
        if i.state in ("ok", "incomplete") and i.length and i.seconds:
            if i.length - i.seconds > max(3.0, i.length * 0.02):
                out.append(f"  {i.label}: {clock(i.seconds)} (the site lists {clock(i.length)})")
    return out


def process_item(item, job, base, ctx, label):
    from .find import find_embeds
    from .media import note_loss
    from .net import PageError
    from .video import save_subs, save_video
    say()
    say(label, "cyan")
    url, referer = item.url, item.referer
    item.failure = ""

    def fail(msg, temporary):
        item.failure, item.temporary = msg, temporary
        say(f"  Failed: {msg}", "red")
        log_file("failures.txt", f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {item.label}\n  page: {item.url}\n  video: {url}\n  reason: {msg}\n\n")
        shutil.rmtree(ctx.tmp, ignore_errors=True)

    if item.page:
        try:
            text, final = ctx.net.page(item.url)
        except PageError as e:
            return fail(f"couldn't open the page ({e})", True)
        if job.page_check and not job.page_check(text):
            say("  The site logged the session out. Reading the login from the browser again...", "yellow")
            ctx.net.reload_cookies()
            try:
                text, final = ctx.net.page(item.url)
            except PageError as e:
                return fail(f"couldn't open the page ({e})", True)
            if not job.page_check(text):
                b = ctx.net.browser.name if ctx.net.browser else "your browser"
                return fail(f"logged out. Open the site in {b} so it refreshes your login, then run this again", False)
        embeds = find_embeds(text, final)
        if not embeds:
            p = save_debug(f"novideo-{safe_name(item.tag or item.name, 40)}.html", text)
            return fail(f"no video found on the page (saved to {p})", False)
        if len(embeds) > 1:
            say(f"  This page has {len(embeds)} videos. Only the first is saved.", "yellow")
        url, referer = embeds[0], final

    saved = save_video(url, referer, ctx, info=item.info)
    item.info = None
    if not saved.path or not Path(saved.path).exists():
        return fail(saved.error or "the download failed", saved.temporary)
    ctx.bytes_in += saved.bytes_in
    if item.state == "incomplete" and saved.note and note_loss(saved.note) >= note_loss(item.note):
        say("  Still the same pieces missing. Keeping the copy already saved.", "yellow")
        shutil.rmtree(ctx.tmp, ignore_errors=True)
        return
    stem = item.stem(base)
    stem.parent.mkdir(parents=True, exist_ok=True)
    dest = stem.with_name(stem.name + Path(saved.path).suffix)
    for ext in VIDEO_EXTS:
        old = stem.with_name(stem.name + ext)
        if old.exists() and old != dest:
            old.unlink()
    ctx.bytes_out += Path(saved.path).stat().st_size
    shutil.move(str(saved.path), str(dest))
    shutil.rmtree(ctx.tmp, ignore_errors=True)
    if ctx.settings.get("subtitles") and saved.info:
        n = save_subs(saved.info, stem, ctx)
        if n:
            say(f"  Saved {n} subtitle file(s).")
    if not item.length and saved.expected:
        item.length = saved.expected
    update_state(item, base)
    if item.state == "ok":
        say(f"  Saved and checked: complete.  {dest}", "green")
    elif item.state == "incomplete":
        say(f"  Saved, with pieces missing on the server: {item.note[len(INCOMPLETE_TAG):]}", "yellow")
    else:
        say(f"  Saved, but the check found a problem: {item.reason}", "red")
    if item.length and item.seconds and item.length - item.seconds > max(3.0, item.length * 0.02):
        say(f"  Note: the file is {clock(item.seconds)} long but the site lists {clock(item.length)}.", "yellow")


def run_job(job, ctx):
    from .util import ask_yes
    base = job.base(ctx.out)
    base.mkdir(parents=True, exist_ok=True)
    ctx.job_base = base
    ctx.bytes_in = ctx.bytes_out = 0
    save_meta(job, base)
    move_extra_files(job, base)
    if not job.folder and len(job.items) == 1:
        claim_name(job.items[0], base)
    many = len(job.items) > 1
    if many:
        say("Checking the videos that are already saved...", "cyan")
    for n, i in enumerate(job.items, 1):
        if many:
            status(f"  {n}/{len(job.items)} {i.label}")
        update_state(i, base)
    if many:
        end_status()
        show_states(job.items)
    force = ctx.settings.get("force")
    retry_inc = False
    inc = [i for i in job.items if i.state == "incomplete"]
    if inc and not force:
        say()
        retry_inc = ask_yes(f"Try the {len(inc)} video(s) with missing pieces again, in case the server has fixed them?")
    todo = [i for i in job.items if force or i.state in ("missing", "broken") or (retry_inc and i.state == "incomplete")]
    if ctx.settings.get("items"):
        from .util import parse_items
        keep = parse_items(ctx.settings["items"], len(job.items))
        todo = [i for n, i in enumerate(job.items, 1) if n in keep and i in todo]
    if not todo:
        if not many:
            say(f"Already saved and complete: {job.items[0].existing(base)}", "green")
            say("To download it again, add --force.", "gray")
        else:
            say("Everything is already saved.", "green")
        return finish(job, base, ctx, todo)
    if many:
        say()
        say(f"Downloading {len(todo)} video(s) into {base}", "green")
    for n, i in enumerate(todo, 1):
        check_cancel()
        item_progress(n, len(todo), i.label)
        process_item(i, job, base, ctx, f"[{n}/{len(todo)}] {i.label}" if many else i.label)
    rounds = int(ctx.settings.get("retry_rounds", 2))
    wait = float(ctx.settings.get("retry_wait_minutes", 10))
    for r in range(1, rounds + 1):
        again = [i for i in todo if (i.state != "ok" and i.temporary and i.failure) or i.state in ("incomplete", "broken")]
        if not again:
            break
        say()
        say(f"{len(again)} video(s) failed or came out with pieces missing. Servers often send those pieces after a while.", "yellow")
        say(f"Waiting {wait:g} minutes, then trying again (retry {r} of {rounds}). Press Ctrl+C to stop; everything saved so far stays saved.", "yellow")
        CANCEL.wait(wait * 60)
        check_cancel()
        for n, i in enumerate(again, 1):
            check_cancel()
            item_progress(n, len(again), i.label)
            process_item(i, job, base, ctx, f"[retry {r}, {n}/{len(again)}] {i.label}")
    return finish(job, base, ctx, todo)


def finish(job, base, ctx, todo):
    save_meta(job, base)
    say()
    if ctx.bytes_in:
        say(f"This run: downloaded {size_text(ctx.bytes_in)}, saved {size_text(ctx.bytes_out)}.", "green")
    if len(job.items) > 1:
        show_states(job.items)
    warn = length_warnings(job.items)
    if warn:
        say("Shorter than the site says (worth a look):", "yellow")
        for w in warn:
            say(w)
    failed = [i for i in todo if i.state in ("missing", "broken") and i.failure]
    if failed:
        say(f"Failed ({len(failed)}), reasons also in logs\\failures.txt:", "red")
        for i in failed:
            say(f"  {i.label}: {i.failure}")
    if job.folder and ctx.settings.get("zip"):
        left = [i for i in job.items if i.state in ("missing", "broken")]
        from .util import ask_yes
        if not left or ask_yes(f"{len(left)} video(s) still have no usable copy. Make the zip now without them?"):
            make_zip(base)
    if job.folder and len(job.items) > 1:
        say(f"Folder: {base}", "gray")
    return not any(i.state in ("missing", "broken") for i in todo)


def make_zip(base):
    base = Path(base)
    files = [f for f in base.rglob("*") if f.is_file() and META not in f.relative_to(base).parts]
    if not files:
        return
    total = sum(f.stat().st_size for f in files)
    z = Path(str(base) + ".zip")
    if z.exists():
        newest = max(f.stat().st_mtime for f in files)
        if z.stat().st_mtime > newest and z.stat().st_size >= total:
            say(f"The zip is already up to date: {z}", "green")
            return
    if shutil.disk_usage(base.parent).free < total + 500 * 2**20:
        say(f"Not enough free space to make the zip (needs about {total / 2**30:.1f} GB).", "yellow")
        return
    say("Making the zip...", "cyan")
    tmpz = z.with_name(z.name + ".part")
    done = 0
    with zipfile.ZipFile(tmpz, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for f in sorted(files):
            zf.write(f, str(Path(base.name) / f.relative_to(base)))
            done += f.stat().st_size
            check_cancel()
            status(f"  zip: {done * 100 // max(total, 1)}%  {f.name}", done * 100 / max(total, 1))
    end_status()
    tmpz.replace(z)
    say(f"Zip saved: {z} ({size_text(z.stat().st_size)})", "green")


def check_folder(folder, ctx_settings):
    base = Path(folder)
    if (base / META / "items.json").exists():
        job = load_meta(base)
        items = job.items
        for n, i in enumerate(items, 1):
            status(f"  checking {n}/{len(items)} {i.label}")
            update_state(i, base)
        end_status()
        stems = {str(i.stem(base)).lower() for i in items}
        stray = [f for f in base.rglob("*") if f.is_file() and META not in f.relative_to(base).parts
                 and not any(str(f).lower().startswith(s + ".") for s in stems) and f.name not in ("desktop.ini", "Thumbs.db")]
        lines = []
        for i in items:
            where = i.existing(base) or i.stem(base)
            ln = f"{i.tag or '-'} | {i.state} | {clock(i.seconds)}"
            if i.length:
                ln += f" (site lists {clock(i.length)})"
            ln += f" | {i.label} | {where}"
            if i.reason:
                ln += f" | {i.reason}"
            if i.note:
                ln += f" | {i.note}"
            lines.append(ln)
        report = base / META / "check-report.txt"
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        say(f"{job.title}", "green")
        show_states(items)
        warn = length_warnings(items)
        if warn:
            say("Shorter than the site says (worth a look):", "yellow")
            for w in warn:
                say(w)
        if stray:
            say("Files that aren't in the video list:", "yellow")
            for f in stray:
                say(f"  {f.relative_to(base)}")
        say(f"Report: {report}", "gray")
        return all(i.state == "ok" for i in items)
    from .media import check_file
    vids = sorted(f for f in base.rglob("*") if f.suffix.lower() in VIDEO_EXTS + (".webm", ".mov") and META not in f.parts)
    if not vids:
        say("No videos in that folder.", "yellow")
        return False
    bad = 0
    for f in vids:
        c = check_file(f)
        rel = f.relative_to(base)
        if not c["ok"]:
            bad += 1
            say(f"  problem   {rel}: {c['reason']}", "red")
        elif c["note"].startswith(INCOMPLETE_TAG):
            say(f"  pieces    {rel}: {c['note'][len(INCOMPLETE_TAG):]}", "yellow")
        else:
            say(f"  ok        {rel}  ({clock(c['seconds'])})")
    say(f"{len(vids)} file(s) checked, {bad} with problems.", "green" if not bad else "yellow")
    return bad == 0
