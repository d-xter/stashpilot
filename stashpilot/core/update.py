"""Newer releases on GitHub: is there one, and putting it in place of this one."""
import io
import json
import re
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from .. import VERSION
from ..paths import ROOT
from . import prices

REPO = "https://github.com/d-xter/stashpilot"
LATEST = "https://api.github.com/repos/d-xter/stashpilot/releases/latest"       # no drafts and no test versions
START = "Start StashPilot.bat"
NEEDED = {START, "requirements.txt", "stashpilot/__main__.py", "stashpilot/__init__.py"}
YOURS = {"settings.json", "cache", "local", ".git", ".venv", ".python"}         # never touched
MOST = 200_000_000          # bytes


@dataclass
class Release:
    tag: str                # like v1.2.6
    notes: str              # Markdown

    @property
    def version(self):
        return self.tag.removeprefix("v")

    @property
    def page(self):
        return f"{REPO}/releases/tag/{self.tag}"

    @property
    def zip(self):
        return f"{REPO}/archive/refs/tags/{self.tag}.zip"


def number(version):
    """1.10 is newer than 1.9, and 1.2 is the same as 1.2.0"""
    some = [int(n) for n in version.removeprefix("v").split(".")]
    while some and not some[-1]:
        some.pop()
    return some


def newer(have=VERSION):
    """-> the newest Release, or None when you have it"""
    data = json.loads(prices.fetch(LATEST, timeout=20))
    tag = data["tag_name"]
    if not re.fullmatch(r"v?\d+(\.\d+)*", tag) or number(tag) <= number(have):
        return None
    # how to update by hand is of no use here
    return Release(tag, re.split(r"^#+ *Updating\b", data.get("body") or "", flags=re.M | re.I)[0].strip())


def by_hand():
    """Whether this folder is a copy of git, which has its own way to update"""
    return (ROOT / ".git").exists()


def download(release, step=lambda done: None):
    """-> {path inside the folder: bytes}. step gets the number of bytes so far, and can stop it by raising."""
    ask = urllib.request.Request(release.zip, headers={"User-Agent": "stash-price-tool/1.0"})
    raw = bytearray()
    with urllib.request.urlopen(ask, timeout=30, context=prices.trust()) as r:
        while part := r.read(1 << 16):
            raw += part
            if len(raw) > MOST:
                raise ValueError("The download is much larger than it should be.")
            step(len(raw))
    return unpack(bytes(raw))


def unpack(raw):
    files = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:         # reading a file also checks that it is not damaged
            for i in z.infolist():
                path = PurePosixPath(i.filename)
                if i.is_dir():
                    continue
                inside = PurePosixPath(*path.parts[1:])     # all of it is in one folder
                if path.is_absolute() or len(path.parts) < 2 or ".." in path.parts or re.search(r'[\\:]', i.filename):
                    raise ValueError("The download has a file in a wrong place.")
                if inside.parts[0].lower() not in YOURS:
                    files[str(inside)] = z.read(i)
    except zipfile.BadZipFile:
        raise ValueError("The download was damaged.") from None
    if not NEEDED <= files.keys():
        raise ValueError("The download is not complete.")
    return files


def install(files, root=ROOT):
    """Puts the files in place. When one cannot be written, all of them go back to how they were."""
    before = {}
    try:
        for name, data in files.items():
            f = root / name
            old = f.read_bytes() if f.exists() else None
            if old != data:
                before[f] = old
                write(f, data)
    except OSError:
        for f, old in before.items():
            try:
                f.unlink(missing_ok=True) if old is None else f.read_bytes() == old or write(f, old)
            except OSError:
                pass
        raise


def write(f, data):
    f.parent.mkdir(parents=True, exist_ok=True)
    new = f.with_name(f.name + ".new")
    try:
        new.write_bytes(data)
        new.replace(f)
    finally:
        new.unlink(missing_ok=True)
