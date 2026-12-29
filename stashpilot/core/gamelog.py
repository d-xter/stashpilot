"""Quest progress from the text files that Escape from Tarkov itself writes in its Logs folder.

Only finished text is read, and only when you ask for it: no game memory, no network, nothing in the background.
The files tell when a quest was started, failed or completed. Single steps and kills are not in them.
"""
import ctypes
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

STARTED, FAILED, COMPLETED = 10, 11, 12
MODES = {"pve": "pve", "regular": "regular", "pvpseason": "pvp-season"}     # name in the logs -> name in the app
STEAM_APP = "3932890"
UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
KEYS = "EscapeFromTarkov", f"Steam App {STEAM_APP}"      # from the launcher of the game | from Steam
INSIDE = ".", "Logs", "build", "build/Logs"             # where the logs may be in a chosen or installed folder
PART = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\||"type"\s*:\s*(\d+)|"templateId"\s*:\s*"([0-9a-f]{24}) ', re.M)
SESSION = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)\|.*?(?:Session mode: (\w+)|SelectedProfile ProfileId:(\w+))", re.M)


@dataclass
class Event:
    when: str               # local time as in the log: sorts correctly as text
    kind: int
    quest: str


@dataclass
class Progress:
    """Where your quests stand according to the logs, for the character you have now."""
    active: set = field(default_factory=set)
    done: set = field(default_factory=set)
    failed: set = field(default_factory=set)
    before: set = field(default_factory=set)        # quests that only an earlier character had
    reset: str = ""         # when the character you have now began, if the logs show it
    first: str = ""         # oldest and newest event that was used
    last: str = ""


def logs_folder(saved=""):
    """The Logs folder of the game, or None. Of several installs, the one you played last."""
    if saved and is_logs(Path(saved)):
        return Path(saved)
    for look in (registered, steam, on_drives):         # the quick ones first
        found = {logs for place in look() if (logs := logs_in(place))}
        if found:
            return max(found, key=played)
    return None


def logs_in(folder):
    """The Logs folder in the folder of the game, or this folder itself, or None"""
    return next((p for way in INSIDE if is_logs(p := Path(folder) / way)), None)


def played(logs):
    """When the game last began a log here"""
    try:
        return max(p.stat().st_mtime for p in logs.glob("log_*"))
    except (OSError, ValueError):
        return 0


def _registry(path, *names):
    """-> the values with these names, for this PC and this user, from both the 32 and the 64 bit part"""
    try:
        import winreg
    except ImportError:
        return []
    out = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            for name in names:
                try:
                    with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                        out.append(str(winreg.QueryValueEx(key, name)[0]).strip('" '))
                except OSError:
                    continue
    return [v for v in dict.fromkeys(out) if v]


def registered():
    """Where Windows was told that the game is"""
    return [Path(place) for key in KEYS for place in _registry(rf"{UNINSTALL}\{key}", "InstallLocation")]


def steam(roots=None):
    """The game in every Steam library, also on other drives"""
    if roots is None:
        roots = _registry(r"SOFTWARE\Valve\Steam", "SteamPath", "InstallPath")
    libraries, out = [Path(r) for r in roots], []
    for root in list(libraries):
        try:
            text = (root / "steamapps/libraryfolders.vdf").read_text("utf8", "ignore")
        except OSError:
            continue
        libraries += [Path(p.replace(r"\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', text)]
    for library in dict.fromkeys(libraries):
        try:
            text = (library / f"steamapps/appmanifest_{STEAM_APP}.acf").read_text("utf8", "ignore")
        except OSError:
            continue
        name = re.search(r'"installdir"\s+"([^"]+)"', text)
        if name:
            out.append(library / "steamapps/common" / name[1])
    return out


def drives():
    """The disks in this PC: no network, USB stick or CD"""
    try:
        return [Path(f"{c}:/") for c in "CDEFGHIJKLMNOPQRSTUVWXYZAB" if ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") == 3]
    except AttributeError:
        return []


def on_drives(roots=None):
    """Folders named after the game, at most three levels deep: E:/Games/Battlestate Games/Escape from Tarkov"""
    out, level = [], drives() if roots is None else roots
    for _ in range(3):
        below = []
        for folder in level:
            try:
                inside = [p for p in folder.iterdir() if p.is_dir()]
            except OSError:                 # not ours to look into
                continue
            for p in inside:
                name = p.name.lower()
                if ("tarkov" in name and "arena" not in name) or name == "eft":
                    out.append(p)
                elif name not in ("windows", "users", "programdata", "$recycle.bin", "system volume information"):
                    below.append(p)
        level = below
    return out


def is_logs(folder):
    try:
        return folder.is_dir() and any(folder.glob("log_*"))
    except OSError:
        return False


def game_running():
    """Asks Windows for its list of programs, like the Task Manager. None if that did not work."""
    try:
        out = subprocess.run(["tasklist", "/fi", "imagename eq EscapeFromTarkov.exe", "/fo", "csv", "/nh"], timeout=15,
                             capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return b"escapefromtarkov.exe" in out.lower()
    except (OSError, subprocess.SubprocessError):
        return None


def read(folder, mode):
    """-> [Event] of this game mode, oldest first, for the profile that was used last"""
    events, profiles = [], []
    for day in Path(folder).glob("log_*"):
        sessions, current, profile = [], None, None
        for f in sorted(day.glob("*application_*.log")):
            for m in SESSION.finditer(f.read_text("utf8", "ignore")):
                if m[2]:
                    current, profile = MODES.get(m[2].lower()), None
                else:
                    profile = m[3]
                    if current == mode:
                        profiles.append((m[1], profile))
                sessions.append((m[1], current, profile))
        sessions.sort(key=lambda s: s[0])
        for f in day.glob("*push-notifications_*.log"):
            when = kind = None
            for m in PART.finditer(f.read_text("utf8", "ignore")):
                if m[1]:
                    when, kind = m[1], None
                elif m[2]:
                    kind = int(m[2])
                elif when and kind in (STARTED, FAILED, COMPLETED):
                    at = next((s for s in reversed(sessions) if s[0] <= when), None)
                    if at and at[1] == mode:
                        events.append((when, kind, m[3], at[2]))
    latest = max(profiles)[1] if profiles else None
    return [Event(*e[:3]) for e in sorted(events, key=lambda e: e[0]) if e[3] in (None, latest)]


def last_reset(events, again=()):
    """Number of the first event of the character you have now; 0 if there was no reset.
    A quest that starts after you completed it can only mean a new beginning. again: quests that may be repeated"""
    done, gaps = {}, []         # gaps: (completed, started again), as numbers of events
    for n, e in enumerate(events):
        if e.kind == COMPLETED:
            done[e.quest] = n
        elif e.kind == STARTED and e.quest in done and e.quest not in again:
            gaps.append((done.pop(e.quest), n))
    if not gaps:
        return 0
    low = max(a for a, _ in gaps)
    around = [g for g in gaps if g[1] > low]
    if len(around) < 2:         # one odd quest is no proof
        return 0
    high = min(b for _, b in around)

    def pause(n):
        """Days are enough to tell: you do not play during a reset."""
        return _seconds(events[n].when) - _seconds(events[n - 1].when)
    return max(range(low + 1, high + 1), key=pause)


def _seconds(when):
    from datetime import datetime
    return datetime.strptime(when[:19], "%Y-%m-%d %H:%M:%S").timestamp()


def progress(events, known, again=()):
    """known: quest ids of the app; daily quests and the like are not among them."""
    events = [e for e in events if e.quest in known]
    start = last_reset(events, again)
    last = {e.quest: e.kind for e in events[start:]}
    p = Progress(*({i for i, k in last.items() if k == kind} for kind in (STARTED, COMPLETED, FAILED)))
    p.before = {e.quest for e in events[:start]} - set(last)
    if events:
        p.first, p.last = events[start].when, events[-1].when
        p.reset = events[start].when if start else ""
    return p
