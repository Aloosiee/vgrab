import shutil
import threading
import traceback

from PySide6.QtCore import QObject, QThread, Signal

from core.util import CANCEL, Cancelled, log_file, say


class Bridge(QObject):
    line = Signal(str, str)
    status = Signal(str, float)
    item = Signal(str, int, int)
    ask = Signal(str, bool, object)

    def sink(self, kind, text, extra):
        if kind == "line":
            self.line.emit(text, extra or "")
        elif kind == "status":
            self.status.emit(text, -1.0 if extra is None else float(extra))
        elif kind == "item":
            n, total = extra
            self.item.emit(text, n, total)

    def asker(self, question, default):
        holder = {"answer": default, "done": threading.Event()}
        self.ask.emit(question, default, holder)
        while not holder["done"].wait(0.2):
            if CANCEL.is_set():
                return default
        return holder["answer"]


class Entry:
    _next = 1

    def __init__(self, link, settings):
        self.id = Entry._next
        Entry._next += 1
        self.link = link
        self.settings = settings
        self.state = "queued"
        self.title = ""
        self.result = ""
        self.folder = ""
        self.done = 0
        self.total = 0


class DownloadWorker(QThread):
    started_entry = Signal(object)
    finished_entry = Signal(object)
    titled = Signal(object)

    def __init__(self, take_next):
        super().__init__()
        self.take_next = take_next

    def run(self):
        while not CANCEL.is_set():
            entry = self.take_next()
            if entry is None:
                break
            self.started_entry.emit(entry)
            self.process(entry)
            self.finished_entry.emit(entry)

    def process(self, entry):
        from core.find import resolve
        from core.job import run_job
        from core.main import Ctx
        from core.net import Net, VideoError
        settings = dict(entry.settings)
        settings["yes"] = False
        ctx = None
        say()
        say(f"Link: {entry.link}", "cyan")
        try:
            link = entry.link if "://" in entry.link else "https://" + entry.link
            net = Net(settings, link)
            ctx = Ctx(settings, net)
            job = resolve(link, ctx)
            entry.title = job.title
            self.titled.emit(entry)
            run_job(job, ctx)
            base = job.base(ctx.out)
            items = job.items
            ok = sum(1 for i in items if i.state == "ok")
            inc = sum(1 for i in items if i.state == "incomplete")
            entry.done, entry.total = ok + inc, len(items)
            if len(items) == 1:
                f = items[0].existing(base)
                entry.folder = str(f) if f else str(base)
            else:
                entry.folder = str(base)
            picked = settings.get("items")
            if ok == len(items):
                entry.state, entry.result = "done", "Complete"
            elif ok + inc == len(items):
                entry.state, entry.result = "done", f"Saved ({inc} with pieces missing on the server)"
            elif picked and ok + inc > 0:
                entry.state, entry.result = "done", f"Saved the chosen videos ({ok + inc} of {len(items)} in the list)"
            elif ok + inc == 0:
                fails = [i.failure for i in items if i.failure]
                entry.state, entry.result = "failed", fails[0] if fails else "Nothing was saved"
            else:
                entry.state, entry.result = "partial", f"{ok + inc} of {len(items)} saved"
        except Cancelled:
            entry.state, entry.result = "stopped", "Stopped"
            say("Stopped. Everything saved so far stays saved.", "yellow")
        except VideoError as e:
            entry.state, entry.result = "failed", str(e)
            say(f"Couldn't download this link: {e}", "red")
        except Exception as e:
            entry.state, entry.result = "failed", f"Unexpected error: {e}"
            log_file("errors.txt", traceback.format_exc() + "\n")
            say(f"Unexpected error (details in the errors log): {e}", "red")
        finally:
            if ctx is not None:
                shutil.rmtree(ctx.work, ignore_errors=True)


class TaskThread(QThread):
    done = Signal(object)

    def __init__(self, fn, *args):
        super().__init__()
        self.fn = fn
        self.args = args

    def run(self):
        try:
            result = self.fn(*self.args)
        except Cancelled:
            result = Cancelled()
        except Exception as e:
            log_file("errors.txt", traceback.format_exc() + "\n")
            result = e
        self.done.emit(result)
