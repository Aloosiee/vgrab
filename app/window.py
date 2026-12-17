import html
import json
import re
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSplitter,
                               QSystemTrayIcon, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from core.main import DEFAULTS, SETTINGS_FILE, load_settings
from core.util import CANCEL, DATA, LOGS
from core.version import APP_NAME, APP_VERSION, REPO

from .dialogs import SettingsDialog, UpdateDialog
from .worker import Bridge, DownloadWorker, Entry, TaskThread

HISTORY = DATA / "history.json"
COLORS = {"red": "#e5484d", "green": "#30a46c", "yellow": "#d4a72c", "cyan": "#3e95e6", "gray": "#8b8d98"}
QUALITIES = [("Best available", 0), ("4K (2160p)", 2160), ("1440p", 1440), ("1080p", 1080), ("720p", 720),
             ("480p", 480), ("360p", 360)]
STATE_TEXT = {"queued": "Waiting", "running": "Downloading", "done": "Done", "partial": "Partly done",
              "failed": "Failed", "stopped": "Stopped"}
STATE_COLOR = {"done": "green", "partial": "yellow", "failed": "red", "stopped": "gray", "running": "cyan"}
LINK_RX = re.compile(r"(?:https?://|www\.)[^\s<>\"']+", re.I)


def save_settings(s):
    keep = set(DEFAULTS) | {"check_updates", "notify", "browser"}
    data = {k: v for k, v in s.items() if k in keep}
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_history():
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_history(h):
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(h[-500:], indent=1, ensure_ascii=False), encoding="utf-8")


class LinkBox(QPlainTextEdit):
    def __init__(self, on_submit):
        super().__init__()
        self.on_submit = on_submit
        self.setPlaceholderText("Paste one or more links here: a video, a playlist, a channel, a course, or any page with a video on it")
        self.setFixedHeight(64)
        self.setTabChangesFocus(True)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            self.on_submit()
            return
        super().keyPressEvent(e)


class MainWindow(QMainWindow):
    def __init__(self, icon):
        super().__init__()
        self.icon = icon
        self.settings = load_settings()
        self.settings.setdefault("check_updates", True)
        self.settings.setdefault("notify", True)
        self.entries = []
        self.lock = threading.Lock()
        self.worker = None
        self.task = None
        self.release = None
        self.history = load_history()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION}")
        self.setWindowIcon(icon)
        self.resize(1100, 760)
        self.setAcceptDrops(True)

        self.bridge = Bridge()
        self.bridge.line.connect(self.add_log)
        self.bridge.status.connect(self.on_status)
        self.bridge.item.connect(self.on_item)
        self.bridge.ask.connect(self.on_ask)
        from core.util import set_hooks
        set_hooks(self.bridge.sink, self.bridge.asker)

        self.build_menu()
        self.build_ui()
        self.load_options()
        self.refresh_history()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda *_: (self.showNormal(), self.activateWindow()))
        self.tray.show()
        if self.settings.get("check_updates", True):
            QTimer.singleShot(1500, lambda: self.check_updates(quiet=True))
        QTimer.singleShot(800, self.check_components)

    def check_components(self):
        import shutil
        missing = []
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            missing.append("ffmpeg")
        if not shutil.which("deno"):
            missing.append("deno")
        if not missing:
            return
        sizes = {"ffmpeg": "about 200 MB, needed for every download", "deno": "about 45 MB, needed for YouTube"}
        text = "vgrab needs these free tools, which aren't on this computer yet:\n\n" + "\n".join(f"  {m}: {sizes[m]}" for m in missing)
        text += "\n\nDownload them now from their official GitHub releases?"
        if QMessageBox.question(self, APP_NAME, text) == QMessageBox.Yes:
            dlg = SettingsDialog(self, self.settings, busy=self.busy())
            QTimer.singleShot(200, lambda: dlg.install_many(missing))
            if dlg.exec():
                self.settings.update(dlg.values())
                save_settings(self.settings)

    def build_menu(self):
        m = self.menuBar()
        f = m.addMenu("&File")
        self.act(f, "Paste link from clipboard", self.paste_clipboard, "Ctrl+Shift+V")
        self.act(f, "Open download folder", lambda: self.open_path(self.out_edit.text()), "Ctrl+O")
        f.addSeparator()
        self.act(f, "Settings...", self.open_settings, "Ctrl+,")
        f.addSeparator()
        self.act(f, "Quit", self.close, "Ctrl+Q")
        t = m.addMenu("&Tools")
        self.act(t, "Check a folder of videos...", self.check_folder)
        self.act(t, "Update yt-dlp (site support)", lambda: self.open_settings(update_ytdlp=True))
        self.act(t, "Open logs folder", lambda: self.open_path(LOGS))
        h = m.addMenu("&Help")
        self.act(h, "Check for updates", lambda: self.check_updates(quiet=False))
        self.act(h, "GitHub page", lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{REPO}")))
        self.act(h, "Report a problem", lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{REPO}/issues")))
        h.addSeparator()
        self.act(h, f"About {APP_NAME}", self.about)

    def act(self, menu, text, fn, key=None):
        a = QAction(text, self)
        if key:
            a.setShortcut(QKeySequence(key))
        a.triggered.connect(fn)
        menu.addAction(a)
        return a

    def build_ui(self):
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(14, 10, 14, 8)
        lay.setSpacing(10)

        top = QHBoxLayout()
        self.link_box = LinkBox(self.add_links)
        top.addWidget(self.link_box, 1)
        col = QVBoxLayout()
        self.add_btn = QPushButton("Download")
        self.add_btn.setDefault(True)
        self.add_btn.setMinimumWidth(130)
        self.add_btn.setMinimumHeight(34)
        f = self.add_btn.font()
        f.setBold(True)
        self.add_btn.setFont(f)
        self.add_btn.clicked.connect(self.add_links)
        paste = QPushButton("Paste")
        paste.clicked.connect(self.paste_clipboard)
        col.addWidget(self.add_btn)
        col.addWidget(paste)
        top.addLayout(col)
        lay.addLayout(top)

        opts = QGroupBox("Options")
        g = QGridLayout(opts)
        g.setHorizontalSpacing(12)
        self.out_edit = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.pick_folder)
        g.addWidget(QLabel("Save to"), 0, 0)
        g.addWidget(self.out_edit, 0, 1, 1, 4)
        g.addWidget(browse, 0, 5)
        self.quality = QComboBox()
        for name, _ in QUALITIES:
            self.quality.addItem(name)
        self.fmt = QComboBox()
        self.fmt.addItems(["MP4 (H.264), plays everywhere", "Original format (no conversion)"])
        self.browser = QComboBox()
        self.browser.addItem("Automatic", "auto")
        try:
            from core.browsers import find_browsers
            for b in find_browsers():
                self.browser.addItem(b.name, b.name.lower())
        except Exception:
            pass
        g.addWidget(QLabel("Quality"), 1, 0)
        g.addWidget(self.quality, 1, 1)
        g.addWidget(QLabel("Format"), 1, 2)
        g.addWidget(self.fmt, 1, 3)
        g.addWidget(QLabel("Logins from"), 1, 4)
        g.addWidget(self.browser, 1, 5)
        checks = QHBoxLayout()
        self.subs = QCheckBox("Subtitles")
        self.shrink = QCheckBox("Make files smaller (same look)")
        self.playlist = QCheckBox("Whole playlist from a video link")
        self.zipit = QCheckBox("Zip playlists and courses")
        for c in (self.subs, self.shrink, self.playlist, self.zipit):
            checks.addWidget(c)
        checks.addStretch(1)
        g.addLayout(checks, 2, 0, 1, 6)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        lay.addWidget(opts)
        for w in (self.quality, self.fmt, self.browser):
            w.currentIndexChanged.connect(self.store_options)
        for c in (self.subs, self.shrink, self.playlist, self.zipit):
            c.toggled.connect(self.store_options)
        self.out_edit.editingFinished.connect(self.store_options)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)

        dl = QWidget()
        dlay = QVBoxLayout(dl)
        dlay.setContentsMargins(0, 8, 0, 0)
        split = QSplitter(Qt.Vertical)
        self.queue = QTreeWidget()
        self.queue.setHeaderLabels(["Link", "Status", "Result"])
        self.queue.setRootIsDecorated(False)
        self.queue.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.queue.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.queue.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.queue.header().setSectionResizeMode(2, QHeaderView.Interactive)
        self.queue.setColumnWidth(2, 320)
        self.queue.itemDoubleClicked.connect(self.open_entry)
        self.queue.setContextMenuPolicy(Qt.CustomContextMenu)
        self.queue.customContextMenuRequested.connect(self.queue_menu)
        split.addWidget(self.queue)

        logw = QWidget()
        ll = QVBoxLayout(logw)
        ll.setContentsMargins(0, 0, 0, 0)
        self.current = QLabel("Ready.")
        self.current.setWordWrap(True)
        self.item_bar = QProgressBar()
        self.item_bar.setTextVisible(True)
        self.item_bar.setFormat("%p%")
        self.total_label = QLabel("")
        self.total_label.setStyleSheet(f"color: {COLORS['gray']}")
        ll.addWidget(self.current)
        ll.addWidget(self.item_bar)
        ll.addWidget(self.total_label)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(8000)
        mono = QFont("Cascadia Mono")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(9)
        self.log.setFont(mono)
        ll.addWidget(self.log, 1)
        split.addWidget(logw)
        split.setSizes([220, 380])
        dlay.addWidget(split, 1)

        btns = QHBoxLayout()
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        rm = QPushButton("Remove selected")
        rm.clicked.connect(self.remove_selected)
        clear = QPushButton("Clear finished")
        clear.clicked.connect(self.clear_finished)
        retry = QPushButton("Retry failed")
        retry.clicked.connect(self.retry_failed)
        openf = QPushButton("Open folder")
        openf.clicked.connect(lambda: self.open_entry(self.queue.currentItem()))
        for b in (self.stop_btn, rm, clear, retry):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(openf)
        dlay.addLayout(btns)
        self.tabs.addTab(dl, "Downloads")

        hw = QWidget()
        hl = QVBoxLayout(hw)
        hl.setContentsMargins(0, 8, 0, 0)
        self.hist = QTreeWidget()
        self.hist.setHeaderLabels(["When", "Title", "Result", "Saved to"])
        self.hist.setRootIsDecorated(False)
        self.hist.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.hist.setColumnWidth(0, 140)
        self.hist.setColumnWidth(2, 220)
        self.hist.itemDoubleClicked.connect(self.open_history)
        hl.addWidget(self.hist, 1)
        hb = QHBoxLayout()
        ho = QPushButton("Open folder")
        ho.clicked.connect(lambda: self.open_history(self.hist.currentItem()))
        hd = QPushButton("Download again")
        hd.clicked.connect(self.history_again)
        hc = QPushButton("Copy link")
        hc.clicked.connect(self.history_copy)
        hx = QPushButton("Clear history")
        hx.clicked.connect(self.history_clear)
        for b in (ho, hd, hc):
            hb.addWidget(b)
        hb.addStretch(1)
        hb.addWidget(hx)
        hl.addLayout(hb)
        self.tabs.addTab(hw, "History")

        self.setCentralWidget(root)
        sb = self.statusBar()
        self.ver_label = QLabel(f"{APP_NAME} {APP_VERSION}")
        sb.addWidget(self.ver_label)
        self.update_btn = QPushButton("")
        self.update_btn.setVisible(False)
        self.update_btn.setStyleSheet("QPushButton { background: #30a46c; color: white; border-radius: 4px; padding: 3px 12px; font-weight: bold; }")
        self.update_btn.clicked.connect(self.show_update)
        sb.addPermanentWidget(self.update_btn)
        self.link_box.setFocus()

    def load_options(self):
        s = self.settings
        self.out_edit.setText(str(Path(s["output_folder"]).expanduser()))
        mh = int(s.get("max_height") or 0)
        idx = next((i for i, (_, h) in enumerate(QUALITIES) if h == mh), 0)
        self.quality.setCurrentIndex(idx)
        self.fmt.setCurrentIndex(0 if s.get("format", "h264") == "h264" else 1)
        bi = self.browser.findData((s.get("browser") or "auto").lower())
        self.browser.setCurrentIndex(bi if bi >= 0 else 0)
        self.subs.setChecked(bool(s.get("subtitles")))
        self.shrink.setChecked(bool(s.get("shrink")))
        self.playlist.setChecked(bool(s.get("playlist")))
        self.zipit.setChecked(bool(s.get("zip")))

    def store_options(self):
        s = self.settings
        s["output_folder"] = self.out_edit.text().strip() or DEFAULTS["output_folder"]
        s["max_height"] = QUALITIES[self.quality.currentIndex()][1]
        s["format"] = "h264" if self.fmt.currentIndex() == 0 else "original"
        s["browser"] = self.browser.currentData() or "auto"
        s["subtitles"] = self.subs.isChecked()
        s["shrink"] = self.shrink.isChecked()
        s["playlist"] = self.playlist.isChecked()
        s["zip"] = self.zipit.isChecked()
        save_settings(s)

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Save videos to", self.out_edit.text())
        if d:
            self.out_edit.setText(str(Path(d)))
            self.store_options()

    def paste_clipboard(self):
        text = QGuiApplication.clipboard().text()
        if text:
            cur = self.link_box.toPlainText().strip()
            self.link_box.setPlainText((cur + "\n" + text).strip() if cur else text.strip())
            self.link_box.setFocus()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            e.acceptProposedAction()

    def dropEvent(self, e):
        md = e.mimeData()
        links = [u.toString() for u in md.urls() if u.scheme().startswith("http")] if md.hasUrls() else []
        if not links and md.hasText():
            links = LINK_RX.findall(md.text())
        if links:
            self.queue_links(links)

    def add_links(self):
        text = self.link_box.toPlainText()
        links = LINK_RX.findall(text)
        if not links:
            if text.strip():
                QMessageBox.information(self, APP_NAME, "That doesn't look like a link. Links start with http:// or https://")
            return
        self.link_box.clear()
        self.queue_links(links)

    def queue_links(self, links):
        self.store_options()
        for link in links:
            link = link.rstrip(").,;")
            e = Entry(link, dict(self.settings))
            item = QTreeWidgetItem([link, STATE_TEXT["queued"], ""])
            item.setData(0, Qt.UserRole, e.id)
            item.setToolTip(0, link)
            e.item = item
            self.queue.addTopLevelItem(item)
            self.entries.append(e)
        self.tabs.setCurrentIndex(0)
        self.start_worker()

    def start_worker(self):
        if self.worker and self.worker.isRunning():
            return
        if self.task and self.task.isRunning():
            return
        CANCEL.clear()
        self.worker = DownloadWorker(self.take_next)
        self.worker.started_entry.connect(self.on_started)
        self.worker.finished_entry.connect(self.on_finished)
        self.worker.titled.connect(self.on_titled)
        self.worker.finished.connect(self.on_worker_done)
        self.stop_btn.setEnabled(True)
        self.worker.start()

    def take_next(self):
        with self.lock:
            for e in self.entries:
                if e.state == "queued":
                    e.state = "running"
                    return e
        return None

    def entry_of(self, item):
        if item is None:
            return None
        eid = item.data(0, Qt.UserRole)
        return next((e for e in self.entries if e.id == eid), None)

    def paint_entry(self, e):
        it = e.item
        it.setText(0, e.title or e.link)
        it.setToolTip(0, e.link)
        it.setText(1, STATE_TEXT.get(e.state, e.state))
        it.setText(2, e.result)
        it.setToolTip(2, e.result)
        col = STATE_COLOR.get(e.state)
        it.setForeground(1, QColor(COLORS[col]) if col else QColor())

    def on_started(self, e):
        self.paint_entry(e)
        self.current.setText(f"Working on: {e.link}")
        self.item_bar.setValue(0)
        self.total_label.setText("")

    def on_titled(self, e):
        self.paint_entry(e)
        self.current.setText(f"Working on: {e.title}")

    def on_finished(self, e):
        self.paint_entry(e)
        self.history.append({"when": time.strftime("%Y-%m-%d %H:%M"), "title": e.title or e.link, "link": e.link,
                             "result": e.result, "folder": e.folder, "state": e.state})
        save_history(self.history)
        self.refresh_history()

    def on_worker_done(self):
        self.stop_btn.setEnabled(False)
        self.item_bar.setValue(0 if CANCEL.is_set() else 100)
        stopped = CANCEL.is_set()
        CANCEL.clear()
        if stopped:
            with self.lock:
                for e in self.entries:
                    if e.state == "running":
                        e.state, e.result = "stopped", "Stopped"
                        self.paint_entry(e)
            self.current.setText("Stopped.")
            return
        finished = [e for e in self.entries if e.state in ("done", "partial", "failed")]
        good = sum(1 for e in finished if e.state == "done")
        self.current.setText("All done." if finished else "Ready.")
        if finished and self.settings.get("notify", True) and not self.isActiveWindow():
            self.tray.showMessage(APP_NAME, f"Finished: {good} of {len(finished)} link(s) saved.", self.icon, 8000)

    def stop(self):
        CANCEL.set()
        self.stop_btn.setEnabled(False)
        self.current.setText("Stopping...")

    def on_status(self, text, pct):
        if text:
            self.current.setText(text.strip())
        if pct >= 0:
            self.item_bar.setValue(int(pct))

    def on_item(self, label, n, total):
        self.total_label.setText(f"Video {n} of {total}: {label}" if total > 1 else label)
        self.item_bar.setValue(0)

    def on_ask(self, question, default, holder):
        box = QMessageBox(QMessageBox.Question, APP_NAME, question, QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.Yes if default else QMessageBox.No)
        holder["answer"] = box.exec() == QMessageBox.Yes
        holder["done"].set()

    def add_log(self, text, color):
        esc = html.escape(text).replace("  ", "&nbsp;&nbsp;") or "&nbsp;"
        if color in COLORS:
            esc = f'<span style="color:{COLORS[color]}">{esc}</span>'
        self.log.appendHtml(esc)
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())
        if text.strip() and not text.startswith(" "):
            self.current.setText(text.strip())

    def queue_menu(self, pos):
        e = self.entry_of(self.queue.itemAt(pos))
        if not e:
            return
        m = QMenu(self)
        m.addAction("Open folder", lambda: self.open_entry(e.item))
        m.addAction("Copy link", lambda: QGuiApplication.clipboard().setText(e.link))
        if e.state in ("failed", "stopped", "partial"):
            m.addAction("Try again", lambda: self.requeue([e]))
        if e.state != "running":
            m.addAction("Remove", lambda: self.remove_entries([e]))
        m.exec(self.queue.viewport().mapToGlobal(pos))

    def open_entry(self, item, *_):
        e = self.entry_of(item)
        if not e:
            return
        target = e.folder or self.settings["output_folder"]
        self.open_path(target)

    def open_path(self, p):
        p = Path(str(p)).expanduser()
        if p.is_file():
            import subprocess
            subprocess.Popen(["explorer", "/select,", str(p)])
            return
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def remove_selected(self):
        self.remove_entries([self.entry_of(i) for i in self.queue.selectedItems()])

    def remove_entries(self, es):
        with self.lock:
            for e in es:
                if e and e.state != "running":
                    self.entries.remove(e)
                    self.queue.takeTopLevelItem(self.queue.indexOfTopLevelItem(e.item))

    def clear_finished(self):
        self.remove_entries([e for e in self.entries if e.state in ("done", "partial", "failed", "stopped")])

    def requeue(self, es):
        with self.lock:
            for e in es:
                if e.state in ("failed", "stopped", "partial"):
                    e.state, e.result = "queued", ""
                    self.paint_entry(e)
        self.start_worker()

    def retry_failed(self):
        self.requeue([e for e in self.entries if e.state in ("failed", "stopped", "partial")])

    def refresh_history(self):
        self.hist.clear()
        for h in reversed(self.history):
            it = QTreeWidgetItem([h.get("when", ""), h.get("title", ""), h.get("result", ""), h.get("folder", "")])
            it.setData(0, Qt.UserRole, h)
            it.setToolTip(1, h.get("link", ""))
            col = STATE_COLOR.get(h.get("state"))
            if col:
                it.setForeground(2, QColor(COLORS[col]))
            self.hist.addTopLevelItem(it)

    def open_history(self, item, *_):
        if item:
            h = item.data(0, Qt.UserRole)
            self.open_path(h.get("folder") or self.settings["output_folder"])

    def history_again(self):
        links = [i.data(0, Qt.UserRole).get("link") for i in self.hist.selectedItems()]
        links = [l for l in links if l]
        if links:
            self.queue_links(links)

    def history_copy(self):
        it = self.hist.currentItem()
        if it:
            QGuiApplication.clipboard().setText(it.data(0, Qt.UserRole).get("link", ""))

    def history_clear(self):
        if QMessageBox.question(self, APP_NAME, "Clear the download history? Your videos are not touched.") == QMessageBox.Yes:
            self.history = []
            save_history(self.history)
            self.refresh_history()

    def busy(self):
        return bool((self.worker and self.worker.isRunning()) or (self.task and self.task.isRunning()))

    def check_folder(self):
        if self.busy():
            QMessageBox.information(self, APP_NAME, "Wait until the current downloads finish, or stop them first.")
            return
        d = QFileDialog.getExistingDirectory(self, "Folder to check", self.out_edit.text())
        if not d:
            return
        from core.job import check_folder
        self.tabs.setCurrentIndex(0)
        self.add_log("", "")
        self.add_log(f"Checking {d}...", "cyan")
        CANCEL.clear()
        self.stop_btn.setEnabled(True)
        self.task = TaskThread(check_folder, d, dict(self.settings))
        self.task.done.connect(lambda r: (self.stop_btn.setEnabled(False), CANCEL.clear(),
                                          self.current.setText("Check finished: everything is complete." if r is True else "Check finished. See the log.")))
        self.task.start()

    def open_settings(self, update_ytdlp=False):
        dlg = SettingsDialog(self, self.settings, busy=self.busy())
        if update_ytdlp:
            QTimer.singleShot(200, dlg.update_ytdlp)
        if dlg.exec():
            self.settings.update(dlg.values())
            save_settings(self.settings)

    def check_updates(self, quiet):
        def work():
            from core.updates import latest_release
            try:
                return latest_release()
            except Exception as e:
                return e
        t = TaskThread(work)
        t.done.connect(lambda r: self.on_release(r, quiet))
        t.start()
        self._upd_thread = t

    def on_release(self, r, quiet):
        if isinstance(r, Exception) or not isinstance(r, dict):
            if not quiet:
                QMessageBox.information(self, APP_NAME, f"Couldn't check for updates.\n\n{r}\n\nThe releases page is https://github.com/{REPO}/releases")
            return
        self.release = r
        if r["newer"]:
            self.update_btn.setText(f"Update to {r['version']}")
            self.update_btn.setVisible(True)
            if not quiet:
                self.show_update()
        elif not quiet:
            QMessageBox.information(self, APP_NAME, f"You have the latest version ({APP_VERSION}).")

    def show_update(self):
        if not self.release:
            return
        if self.busy():
            if QMessageBox.question(self, APP_NAME, "Downloads are running. Stop them and update now?") != QMessageBox.Yes:
                return
            self.stop()
        UpdateDialog(self, self.release).exec()

    def about(self):
        from core.updates import ytdlp_version
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<b>{APP_NAME} {APP_VERSION}</b><br>Download videos, playlists and courses from a link.<br><br>"
                          f"yt-dlp {ytdlp_version()}<br>"
                          f'<a href="https://github.com/{REPO}">github.com/{REPO}</a>')

    def closeEvent(self, e):
        if self.busy():
            if QMessageBox.question(self, APP_NAME, "Downloads are still running. Stop them and quit?\n\nEverything saved so far stays saved, "
                                    "and the next run picks up where this one stopped.") != QMessageBox.Yes:
                e.ignore()
                return
            CANCEL.set()
            for t in (self.worker, self.task):
                if t:
                    t.wait(8000)
        self.tray.hide()
        e.accept()
