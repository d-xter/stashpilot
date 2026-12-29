"""What a screenshot from a raid tells: where you stand and which extracts you have.

The game writes your position in the file name of its own screenshots (Print Screen key). The extracts are
read from the list that the game shows after pressing O twice.
"""
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
from rapidfuzz import fuzz

NUMBER = r"(-?\d+(?:[.,]\d+)?(?:E-?\d+)?)"
NAME = re.compile(rf"\d{{4}}-\d\d-\d\d\[\d\d-\d\d\]_?\s*{NUMBER},\s+{NUMBER},\s+{NUMBER}_", re.I)
TIME = re.compile(r"\s*(?:[\d?]{1,2}\s*[:.]\s*[\d?]{1,2}|\?).*$")       # behind the name: time left, or ??:??:??
LABEL = re.compile(r"^\W*(?:[E3]X\w{2,4}|TRANS\w{2})\s*[\dO]{1,2}(?!\d)\W*", re.I)      # EXFIL01, TRANSIT01
RECENT, MARGIN = 5 * 60, 2 * 60      # seconds: how old a screenshot may be | how long before you pressed Enter raid
_engine, _lock = None, threading.Lock()


@dataclass
class Shot:
    spot: tuple | None = None                       # (x, y, z)
    exits: dict = field(default_factory=dict)       # name -> False when the game shows ??? behind it
    borrowed: bool = False                          # the spot comes from another picture of that moment
    other: str = ""                                 # the list belongs to this map instead


def spot_from_name(name):
    """Position in the name of a screenshot made by the game itself, or None"""
    m = NAME.search(name)
    spot = tuple(float(v.replace(",", ".")) for v in m.groups()) if m else None
    return spot if spot and any(spot) else None


def nearby(folders, when, most=180):
    """Position from the game's own screenshot that was made around this time, or None.
    For pictures made with Windows, which do not hold a position themselves."""
    found = []
    for folder in folders:
        for f in Path(folder).glob("*.png") if Path(folder).is_dir() else ():
            spot = spot_from_name(f.name)
            if spot and abs(f.stat().st_mtime - when) <= most:
                found.append((abs(f.stat().st_mtime - when), spot))
    return min(found)[1] if found else None


def taken(f):
    """When the game made this screenshot. Its name holds the local time in minutes, the file the exact time;
    a file that was copied or synced later no longer knows, then the name counts."""
    changed = f.stat().st_mtime
    try:
        named = time.mktime(time.strptime(f.name[:17], "%Y-%m-%d[%H-%M]"))
    except (ValueError, OverflowError):
        return changed
    return changed if -5 <= changed - named <= 90 else named


def newest(folder, since, now=None, recent=RECENT):
    """The last screenshot of the game that belongs to the raid you are in: made in the last minutes, and not before
    you entered (since) but for a small margin, as you may press Enter raid a bit late. -> (path, seconds old) or None"""
    now, found = now or time.time(), []
    for f in Path(folder).glob("*.png") if Path(folder).is_dir() else ():
        try:
            if NAME.search(f.name) and max(now - recent, since - MARGIN) <= (when := taken(f)) <= now + 60:
                found.append((when, str(f)))
        except OSError:             # gone meanwhile
            pass
    return (max(found)[1], max(0, now - max(found)[0])) if found else None


def _plain(text):
    """Letters that the text recognition mixes up are made the same."""
    return re.sub(r"[^a-z0-9]", "", text.lower()).translate(str.maketrans("oil", "011"))


def rows(img):
    """Text in the picture, one string per row, parts from left to right"""
    global _engine
    with _lock:
        if _engine is None:
            from rapidocr_onnxruntime import RapidOCR
            _engine = RapidOCR()
        found = _engine(img)[0] or []
    parts = sorted((min(p[1] for p in box), max(p[1] for p in box), min(p[0] for p in box), max(p[0] for p in box), text)
                   for box, text, _ in found)
    out = []
    for top, bottom, left, right, text in parts:
        middle = (top + bottom) / 2
        row = next((r for r in out if r[0] < middle < r[1]), None)
        if row:
            row[2].append((left, right, text))
        else:
            out.append((top, bottom, [(left, right, text)]))
    lines = []
    for top, bottom, row in out:
        line = " ".join(t for *_, t in sorted(row))
        if LABEL.match(line) and not TIME.search(line):     # look again: a faint ??? is easily overlooked
            strip = img[max(0, int(top) - 2):int(bottom) + 2, int(max(r[1] for r in row)) + 4:]
            if strip.shape[1] > 2 * strip.shape[0]:
                with _lock:
                    end = _engine(strip, use_det=False, use_cls=False)[0] or [("", 0)]
                line += " ???" * ("?" in end[0][0])
        lines.append(line)
    return lines


def match(lines, place):
    """Extracts of this map that the rows name. -> {name: sure}
    The game shows nothing behind an open one, ??? behind one that may be closed."""
    names = {}                                      # how it may be written -> exit
    for title, exit_ in [*((n, n) for n, _ in place.exits), *place.same.items()]:
        for way in (title, re.sub(r"\s*\(.*?\)", "", title)):
            names.setdefault(_plain(way), exit_)
    out = {}
    for line in lines:
        text = _plain(TIME.sub("", LABEL.sub("", line)))
        if not text:
            continue
        score, name = max(((fuzz.ratio(text, n), n) for n in names), default=(0, ""))
        if score >= (84 if len(name) > 8 else 100):     # ZB-1011 and ZB-1013 differ by one sign
            out[names[name]] = out.get(names[name], False) or "?" not in line
    return out


def read(name, img, places, place):
    """name: of the file, or "". places: {name: Place}, place: the map you are on"""
    shot = Shot(spot_from_name(name))
    if img is None:
        return shot
    h, w = img.shape[:2]
    views = [img]
    if w > 1000 and h > 700:                        # the list is at the top right of a full screen
        views.insert(0, img[:h * 6 // 10, w - min(w, h * 9 // 10):])
    for view in views:
        # one size may miss the ??? of a row, or the whole row
        reads = [rows(view if k == 1 else cv2.resize(view, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC))
                 for k in ((1, 2) if view.shape[0] < 1500 else (1, 0.6))]
        for found in (match(lines, places[place]) for lines in reads):
            for exit_, sure in found.items():
                shot.exits[exit_] = shot.exits.get(exit_, True) and sure
        lines = max(reads, key=lambda r: sum(map(len, r)))
        fits = {n: len(match(lines, p)) for n, p in places.items()}
        best = max(fits, key=fits.get)
        if fits[best] >= 2 and fits[best] > 2 * len(shot.exits):
            shot.exits, shot.other = {}, best
        if shot.exits or shot.other:
            break
    return shot
