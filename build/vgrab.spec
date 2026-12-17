from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = Path(SPECPATH).parent
datas = [(str(ROOT / "assets"), "assets")]
binaries = []
hidden = []
for pkg in ("yt_dlp_ejs", "curl_cffi"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
datas += collect_data_files("certifi")

excludes = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtDesigner", "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtLocation",
    "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtRemoteObjects", "PySide6.QtScxml",
    "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech", "PySide6.QtHttpServer", "PySide6.QtWebSockets",
    "tkinter", "PIL", "pyinstaller", "pytest",
]

gui = Analysis([str(ROOT / "vgrab-app.pyw")], pathex=[str(ROOT)], binaries=binaries, datas=datas,
               hiddenimports=hidden + ["core.find", "core.tutor", "core.job", "core.video", "core.media"],
               excludes=excludes, noarchive=False)
cli = Analysis([str(ROOT / "vgrab.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas,
               hiddenimports=hidden + ["core.find", "core.tutor", "core.job", "core.video", "core.media"],
               excludes=excludes + ["PySide6", "shiboken6"], noarchive=False)

gui_pyz = PYZ(gui.pure)
cli_pyz = PYZ(cli.pure)
gui_exe = EXE(gui_pyz, gui.scripts, [], exclude_binaries=True, name="vgrab", console=False,
              icon=str(ROOT / "assets" / "icon.ico"), version=str(ROOT / "build" / "version_info.txt"))
cli_exe = EXE(cli_pyz, cli.scripts, [], exclude_binaries=True, name="vgrab-cli", console=True,
              icon=str(ROOT / "assets" / "icon.ico"), version=str(ROOT / "build" / "version_info.txt"))
coll = COLLECT(gui_exe, gui.binaries, gui.datas, cli_exe, cli.binaries, cli.datas, name="vgrab")
