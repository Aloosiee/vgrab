from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox,
                               QTextBrowser, QVBoxLayout)

from core.version import APP_NAME, APP_VERSION, REPO

from .worker import TaskThread


class SettingsDialog(QDialog):
    def __init__(self, parent, settings, busy=False):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(560)
        self.s = settings
        self.busy = busy
        self.threads = []
        lay = QVBoxLayout(self)

        enc = QGroupBox("Converting and quality")
        f = QFormLayout(enc)
        self.crf = QSpinBox()
        self.crf.setRange(10, 35)
        self.crf.setValue(int(settings.get("crf", 20)))
        self.crf.setToolTip("Used when a video has to be converted to H.264. Lower means better quality and bigger files.")
        self.preset = QComboBox()
        self.preset.addItems(["veryfast", "faster", "fast", "medium", "slow", "slower"])
        self.preset.setCurrentText(settings.get("preset", "slow"))
        self.vmaf = QSpinBox()
        self.vmaf.setRange(80, 99)
        self.vmaf.setValue(int(settings.get("shrink_vmaf", 95)))
        self.vmaf.setToolTip("For 'Make files smaller': the lowest VMAF score allowed. 95 looks the same as the original to most people.")
        f.addRow("Conversion quality (CRF)", self.crf)
        f.addRow("Encoding speed", self.preset)
        f.addRow("Smaller files: keep VMAF at least", self.vmaf)
        lay.addWidget(enc)

        net = QGroupBox("Downloads")
        f2 = QFormLayout(net)
        self.rounds = QSpinBox()
        self.rounds.setRange(0, 10)
        self.rounds.setValue(int(settings.get("retry_rounds", 2)))
        self.wait = QSpinBox()
        self.wait.setRange(1, 120)
        self.wait.setSuffix(" min")
        self.wait.setValue(int(float(settings.get("retry_wait_minutes", 10))))
        langs = settings.get("subtitle_languages") or ["all", "-live_chat"]
        self.langs = QLineEdit(", ".join(langs))
        self.langs.setToolTip("Subtitle languages, e.g. en, ar. 'all' means every language the site has.")
        f2.addRow("Retry rounds for server errors", self.rounds)
        f2.addRow("Wait before each retry", self.wait)
        f2.addRow("Subtitle languages", self.langs)
        lay.addWidget(net)

        app = QGroupBox("App")
        v = QVBoxLayout(app)
        self.check_updates = QCheckBox("Check for app updates when it starts")
        self.check_updates.setChecked(bool(settings.get("check_updates", True)))
        self.notify = QCheckBox("Show a notification when downloads finish")
        self.notify.setChecked(bool(settings.get("notify", True)))
        v.addWidget(self.check_updates)
        v.addWidget(self.notify)
        lay.addWidget(app)

        comp = QGroupBox("Components")
        self.cg = QGridLayout(comp)
        self.rows = {}
        for r, (key, name, hint) in enumerate([
            ("yt-dlp", "yt-dlp", "reads video sites; update it when a site stops working"),
            ("ffmpeg", "ffmpeg", "joins picture and sound, converts and checks files"),
            ("deno", "Deno", "needed by YouTube"),
        ]):
            lab = QLabel(name)
            lab.setToolTip(hint)
            ver = QLabel("...")
            ver.setTextInteractionFlags(Qt.TextSelectableByMouse)
            btn = QPushButton("Update" if key == "yt-dlp" else "Download")
            btn.clicked.connect(lambda _=False, k=key: self.component(k))
            self.cg.addWidget(lab, r, 0)
            self.cg.addWidget(ver, r, 1)
            self.cg.addWidget(btn, r, 2)
            self.rows[key] = (ver, btn)
        self.cg.setColumnStretch(1, 1)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        self.cg.addWidget(self.bar, 3, 0, 1, 3)
        lay.addWidget(comp)

        about = QHBoxLayout()
        about.addWidget(QLabel(f"{APP_NAME} {APP_VERSION}"))
        about.addStretch(1)
        gh = QPushButton("GitHub page")
        gh.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://github.com/{REPO}")))
        upd = QPushButton("Check for updates")
        upd.clicked.connect(lambda: parent.check_updates(quiet=False))
        about.addWidget(gh)
        about.addWidget(upd)
        lay.addLayout(about)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.refresh_versions()

    def values(self):
        langs = [x.strip() for x in self.langs.text().split(",") if x.strip()] or ["all", "-live_chat"]
        return {"crf": self.crf.value(), "preset": self.preset.currentText(), "shrink_vmaf": self.vmaf.value(),
                "retry_rounds": self.rounds.value(), "retry_wait_minutes": self.wait.value(),
                "subtitle_languages": langs, "check_updates": self.check_updates.isChecked(),
                "notify": self.notify.isChecked()}

    def run(self, fn, done, *args):
        t = TaskThread(fn, *args)
        t.done.connect(done)
        self.threads.append(t)
        t.start()

    def refresh_versions(self):
        def work():
            from core.updates import ejs_version, tool_version, ytdlp_version
            return {"yt-dlp": (f"{ytdlp_version()}  (solver {ejs_version()})", True),
                    "ffmpeg": tool_version("ffmpeg"), "deno": tool_version("deno")}

        def done(r):
            if isinstance(r, Exception):
                return
            ver, btn = self.rows["yt-dlp"]
            ver.setText(r["yt-dlp"][0])
            for k in ("ffmpeg", "deno"):
                v, path = r[k]
                lab, btn = self.rows[k]
                if v:
                    lab.setText(f"{v}   {path}")
                    btn.setText("Reinstall")
                else:
                    lab.setText("not installed")
                    btn.setText("Download")
        self.run(work, done)

    def progress(self, done, total):
        if total:
            self.bar.setMaximum(100)
            self.bar.setValue(int(done * 100 / total))
        else:
            self.bar.setMaximum(0)

    def update_ytdlp(self):
        self.component("yt-dlp")

    def install_many(self, keys):
        self.queue_keys = list(keys)
        self._next_key()

    def _next_key(self):
        if getattr(self, "queue_keys", None):
            self.component(self.queue_keys.pop(0), chained=True)

    def component(self, key, chained=False):
        if self.busy:
            QMessageBox.information(self, APP_NAME, "Wait until the current downloads finish, or stop them first.")
            return
        for _, b in self.rows.values():
            b.setEnabled(False)
        self.bar.setVisible(True)
        self.bar.setValue(0)
        bridge_progress = self.window_progress()

        def work():
            from core import updates
            if key == "yt-dlp":
                return updates.update_packages(lambda n, d, t: bridge_progress(d, t))
            return updates.install_component(key, bridge_progress)

        def done(r):
            for _, b in self.rows.values():
                b.setEnabled(True)
            self.bar.setVisible(False)
            if isinstance(r, Exception):
                QMessageBox.warning(self, APP_NAME, f"That didn't work:\n\n{r}")
            elif key == "yt-dlp":
                changed = [f"{k} {v}" for k, (v, ch) in r.items() if ch]
                if changed:
                    QMessageBox.information(self, APP_NAME, "Updated: " + ", ".join(changed) + ".\n\nRestart the app to use the new version.")
                else:
                    QMessageBox.information(self, APP_NAME, "yt-dlp is already up to date.")
            elif not chained or not r:
                QMessageBox.information(self, APP_NAME, f"{key} is installed." if r else f"{key} couldn't be installed.")
            self.refresh_versions()
            if chained:
                if getattr(self, "queue_keys", None):
                    self._next_key()
                elif not isinstance(r, Exception):
                    QMessageBox.information(self, APP_NAME, "Done. vgrab is ready to use.")
        self.run(work, done)

    def window_progress(self):
        from PySide6.QtCore import QObject, Signal

        class P(QObject):
            sig = Signal(int, int)
        p = P(self)
        p.sig.connect(self.progress)
        self._p = p
        return lambda d, t: p.sig.emit(int(d), int(t))


class UpdateDialog(QDialog):
    def __init__(self, parent, release):
        super().__init__(parent)
        self.r = release
        self.setWindowTitle(f"Update to {APP_NAME} {release['version']}")
        self.setMinimumSize(520, 380)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"<b>{APP_NAME} {release['version']}</b> is available. You have {APP_VERSION}."))
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(release.get("notes") or "No release notes.")
        lay.addWidget(notes, 1)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        page = QPushButton("Open the release page")
        page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(release["page"])))
        row.addWidget(page)
        row.addStretch(1)
        self.go = QPushButton("Download and install")
        self.go.setDefault(True)
        self.go.setEnabled(bool(release.get("installer")))
        if not release.get("installer"):
            self.go.setToolTip("This release has no installer attached. Use the release page.")
        self.go.clicked.connect(self.install)
        later = QPushButton("Later")
        later.clicked.connect(self.reject)
        row.addWidget(self.go)
        row.addWidget(later)
        lay.addLayout(row)
        self.threads = []

    def install(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtCore import QObject, Signal
        self.go.setEnabled(False)
        self.bar.setVisible(True)

        class P(QObject):
            sig = Signal(int, int)
        p = P(self)
        p.sig.connect(lambda d, t: (self.bar.setMaximum(100 if t else 0), self.bar.setValue(int(d * 100 / t) if t else 0)))
        self._p = p
        dest = Path(tempfile.gettempdir()) / (self.r.get("installer_name") or f"{APP_NAME}-setup.exe")

        def work():
            from core.updates import download
            return download(self.r["installer"], dest, lambda d, t: p.sig.emit(int(d), int(t)))

        def done(res):
            if isinstance(res, Exception):
                self.go.setEnabled(True)
                QMessageBox.warning(self, APP_NAME, f"The download failed:\n\n{res}")
                return
            from core.updates import start_installer
            from PySide6.QtWidgets import QApplication
            start_installer(res)
            QApplication.quit()
        t = TaskThread(work)
        t.done.connect(done)
        self.threads.append(t)
        t.start()
