"""Quest progress from the text files that Escape from Tarkov itself writes in its Logs folder.

Only finished text is read, and only when you ask for it: no game memory, no network, nothing in the background.
The files tell when a quest was started, failed or completed. Single steps and kills are not in them.
"""
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

STARTED, FAILED, COMPLETED = 10, 11, 12
MODES = {"pve": "pve", "regular": "regular", "pvpseason": "pvp-season"}     # name in the logs -> name in the app
UNINSTALL = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\EscapeFromTarkov"
USUAL = Path(r"C:\Battlestate Games\Escape from Tarkov\Logs")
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
    """The Logs folder of the game, or None"""
    places = [Path(saved)] if saved else []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL) as key:
            places.append(Path(winreg.QueryValueEx(key, "InstallLocation")[0]) / "Logs")
    except (ImportError, OSError):
        pass
    return next((p for p in [*places, USUAL] if is_logs(p)), None)


def is_logs(folder):
    return folder.is_dir() and any(folder.glob("log_*"))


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
