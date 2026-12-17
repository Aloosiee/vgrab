import os
import re
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"


def find_iscc():
    for p in (shutil.which("ISCC"), os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"),
              r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe"):
        if p and Path(p).exists():
            return p
    sys.exit("Inno Setup 6 was not found. Install it: winget install --id JRSoftware.InnoSetup -e")


def stamp_versions():
    vf = ROOT / "core" / "version.py"
    text = vf.read_text(encoding="utf-8")
    text = re.sub(r'BUNDLED_YTDLP = "[^"]*"', f'BUNDLED_YTDLP = "{version("yt-dlp")}"', text)
    text = re.sub(r'BUNDLED_EJS = "[^"]*"', f'BUNDLED_EJS = "{version("yt-dlp-ejs")}"', text)
    tag = os.environ.get("VGRAB_VERSION") or os.environ.get("GITHUB_REF_NAME", "")
    if re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        text = re.sub(r'APP_VERSION = "[^"]*"', f'APP_VERSION = "{tag.lstrip("v")}"', text)
    vf.write_text(text, encoding="utf-8")
    return re.search(r'APP_VERSION = "([^"]+)"', text)[1]


def version_info(app_version):
    nums = (app_version.split(".") + ["0", "0", "0"])[:4]
    t = ", ".join(n if n.isdigit() else "0" for n in nums)
    (BUILD / "version_info.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({t}), prodvers=({t}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('CompanyName', 'Aloosiee'),
    StringStruct('FileDescription', 'vgrab video downloader'),
    StringStruct('FileVersion', '{app_version}'),
    StringStruct('ProductName', 'vgrab'),
    StringStruct('ProductVersion', '{app_version}')])]),
  VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
""", encoding="utf-8")


def main():
    app_version = stamp_versions()
    version_info(app_version)
    subprocess.check_call([sys.executable, str(BUILD / "make_icon.py"), str(ROOT / "assets")])
    shutil.rmtree(DIST / "vgrab", ignore_errors=True)
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
                           "--workpath", str(BUILD / "work"), str(BUILD / "vgrab.spec")])
    subprocess.check_call([find_iscc(), f"/DAppVersion={app_version}", str(BUILD / "installer.iss")])
    out = DIST / f"vgrab-setup-{app_version}.exe"
    print(f"\nInstaller: {out} ({out.stat().st_size / 2**20:.1f} MB)")


if __name__ == "__main__":
    main()
