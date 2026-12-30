"""Package a standalone Windows folder and test the archive before distribution."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
from queue_utils import APP_VERSION
from version_resource import version_resource

NAME = f"RenderStride-{APP_VERSION}-Windows-x64"
DIST = ROOT / "dist"


def check():
    if not re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION):
        raise SystemExit("Invalid APP_VERSION")
    tag = os.environ.get("RELEASE_TAG")
    if tag and tag != "v" + APP_VERSION:
        raise SystemExit(f"Expected tag v{APP_VERSION}, got {tag!r}")
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise SystemExit("Use 64-bit Windows Python")
    print(NAME)


def freeze(stage):
    metadata=stage / "version.txt"
    metadata.write_text(version_resource(APP_VERSION),encoding="utf8")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onedir", "--windowed", "--noupx", "--name", "RenderStride",
        "--contents-directory", "runtime", "--version-file", str(metadata), "--icon", str(ROOT / "image/logo.ico"),
        "--paths", str(SRC), "--distpath", str(stage), "--workpath", str(stage / "work"),
        "--specpath", str(stage), "--add-data", f"{SRC / 'locales.json'}:.",
        "--add-data", f"{SRC / 'blender_worker.py'}:.",
        "--copy-metadata", "cryptography", "--copy-metadata", "Pillow",
        str(ROOT / "scripts/portable.py")
    ], cwd=SRC, check=True)
    folder = stage / "RenderStride"
    for name in ("image/mark.png", "image/mark-dark.png", "image/logo.ico",
                 "LICENSE", "NOTICE.md", "licenses/GPL-3.0.txt", "WIFI.en.md", "WIFI.zh-TW.md"):
        (folder / name).parent.mkdir(exist_ok=True)
        shutil.copy2(ROOT / name, folder / name)
    shutil.copy2(ROOT / "scripts/PORTABLE.txt", folder / "START_HERE.txt")
    return folder


def archive(folder, destination):
    with ZipFile(destination, "w", ZIP_DEFLATED) as out:
        for item in sorted(folder.rglob("*")):
            if item.is_file():
                out.write(item, Path(NAME) / item.relative_to(folder))


def verify(package, stage):
    extracted = stage / "ZIP test"
    with ZipFile(package) as source:
        source.extractall(extracted)
    app = extracted / NAME
    exe = app / "RenderStride.exe"
    from PyInstaller.utils.win32.versioninfo import read_version_info_from_executable
    info=read_version_info_from_executable(str(exe))
    fields={item.name:item.val for block in info.kids if hasattr(block,'kids')
            for table in block.kids if hasattr(table,'kids') for item in table.kids if hasattr(item,'val')}
    if fields.get('FileDescription')!='RenderStride' or fields.get('ProductVersion')!=APP_VERSION:
        raise RuntimeError("Incorrect Windows executable identity")
    for filename in ("blender_worker.py", "locales.json"):
        if (app / "runtime" / filename).read_bytes() != (SRC / filename).read_bytes():
            raise RuntimeError(f"Incorrect {filename}")
    env = os.environ.copy()
    for key in ("PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY"):
        env.pop(key, None)
    result = subprocess.run([str(exe), "--smoke-test"], cwd=extracted, env=env, timeout=90)
    if (extracted / "smoke.error").exists():
        raise RuntimeError((extracted / "smoke.error").read_text(encoding="utf8"))
    result.check_returncode()
    if (extracted / "smoke.ok").read_text(encoding="utf8") != APP_VERSION:
        raise RuntimeError("Wrong version in EXE")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    check()
    if args.check:
        return
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        stage = Path(tmp)
        package = stage / (NAME + ".zip")
        archive(freeze(stage), package)
        verify(package, stage)
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        checksum = stage / (package.name + ".sha256")
        checksum.write_text(f"{digest}  {package.name}\n", encoding="ascii", newline="\n")
        package.replace(DIST / package.name)
        checksum.replace(DIST / checksum.name)
        print(DIST / package.name)


if __name__ == "__main__":
    main()
