"""A group of up to five players who see each other's quests, without a server of our own.

Everyone sends their own state to a topic on ntfy.sh, a free public relay that keeps messages for 12 hours.
The topic name and the key both come from the group code. Messages are encrypted, so the relay cannot read
them, and only somebody with the code can take part.
"""
import base64
import hashlib
import json
import secrets
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import zlib

from .prices import trust

SERVER = "https://ntfy.sh"
MOST = 5                    # players in a group
GONE = 7 * 24 * 3600        # not heard of for this long: no longer in the group
LIMIT = 4000                # bytes in one message, the relay takes 4096
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def new_code():
    return tidy("".join(secrets.choice(LETTERS) for _ in range(16)))


def tidy(text):
    """The code as it is shown, ABCD-EFGH-IJKL-MNOP, or None if this is not one."""
    code = "".join(c for c in text.upper().translate(str.maketrans("018", "OIB")) if c in LETTERS)
    return "-".join(code[n:n + 4] for n in range(0, 16, 4)) if len(code) == 16 else None


def _secret(what, code):
    return hashlib.sha256(f"stashpilot {what} {code}".encode()).digest()


def topic(code):
    return "stashpilot-" + _secret("topic", code).hex()[:40]


def _lock(code):
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(_secret("key", code)))


def seal(code, state):
    return _lock(code).encrypt(zlib.compress(json.dumps(state, separators=(",", ":")).encode(), 9)).decode()


def unseal(code, text):
    """-> a checked state, or None if it is not from this group"""
    from cryptography.fernet import InvalidToken
    try:
        raw = zlib.decompressobj().decompress(_lock(code).decrypt(text.encode()), 200_000)
        return check(json.loads(raw))
    except (InvalidToken, zlib.error, ValueError, TypeError, AttributeError):
        return None


def check(s):
    """Only what we expect, in sensible sizes: it comes from somebody else's computer."""
    if not isinstance(s, dict):
        return None
    word = lambda v, most: "".join(c for c in v if c.isprintable())[:most] if isinstance(v, str) else ""
    words = lambda v: [word(i, 80) for i in v[:700] if isinstance(i, str)] if isinstance(v, list) else []
    when = lambda v: float(v) if isinstance(v, (int, float)) and 0 < v < time.time() + 86400 else 0.0
    marks = lambda v, size: [g for g in v[:40] if isinstance(g, list) and len(g) == size and isinstance(g[0], str)] \
        if isinstance(v, list) else []
    gave = [[word(g[0], 80), g[1] is True, when(g[2]), words(g[3])] for g in marks(s.get("gave"), 4)]
    dead = [[word(g[0], 40), g[1] is True, when(g[2])] for g in marks(s.get("dead"), 3)]
    spot = s.get("start")
    spot = [float(v) for v in spot] if isinstance(spot, list) and len(spot) == 3 and all(
        isinstance(v, (int, float)) and abs(v) < 1e5 for v in spot) else []
    exits = s.get("exits") if isinstance(s.get("exits"), dict) else {}
    kicked = [[word(g[0], 40), when(g[1])] for g in marks(s.get("kicked"), 2)]
    boost = s.get("boost") if isinstance(s.get("boost"), list) and len(s["boost"]) == 2 else [[], 0]
    boost = [words(boost[0])[:MOST], when(boost[1])]
    out = dict(kicked=kicked, boost=boost, id=word(s.get("id"), 40), name=word(s.get("name"), 20).strip() or "?", mode=word(s.get("mode"), 20),
               active=words(s.get("active")), steps=words(s.get("steps")), raid=word(s.get("raid"), 40),
               off=words(s.get("off")), skip=words(s.get("skip")), start=spot,
               exits={word(name, 60): sure is True for name, sure in list(exits.items())[:20]},
               gave=gave, dead=dead, since=when(s.get("since")), joined=when(s.get("joined")), time=when(s.get("time")), bye=s.get("bye") is True)
    return out if out["id"] and out["time"] else None


def fit(code, state):
    """The sealed message; leaves out finished steps, then quests, if it would be too long."""
    state = dict(state)
    while len(text := seal(code, state)) > LIMIT:
        if state["steps"]:
            state["steps"] = []
        elif state["active"]:
            state["active"] = state["active"][:len(state["active"]) * 9 // 10]
        else:
            raise ValueError("The message is too long")
    return text


def first(members):
    """The players that are in: when too many join at once, those who came first."""
    return sorted(members, key=lambda m: (m["joined"], m["id"]))[:MOST]


def why(error):
    """What to tell somebody who cannot connect"""
    cause = getattr(error, "reason", error)
    if isinstance(error, urllib.error.HTTPError):
        return "the relay ntfy.sh is busy" if error.code == 429 else f"the relay ntfy.sh answers with error {error.code}"
    if isinstance(cause, ssl.SSLCertVerificationError):
        return "this PC does not trust the certificate of ntfy.sh. Check the date and time, or your antivirus"
    if isinstance(cause, (socket.gaierror, TimeoutError, ConnectionError)):
        return "ntfy.sh cannot be reached. Check your internet, or whether a firewall, antivirus or ad blocker stops it"
    return f"no connection to ntfy.sh ({cause})"


def send(code, state, server=SERVER):
    request = urllib.request.Request(f"{server}/{topic(code)}", data=fit(code, state).encode(), method="POST",
                                     headers={"User-Agent": "StashPilot", "X-Firebase": "no"})
    with urllib.request.urlopen(request, timeout=20, context=trust()):
        pass


class Listener:
    """Follows a group in the background until stop()."""

    def __init__(self, code, got, status, server=SERVER):
        """got(state) for every message, status("on", or why not) when the connection changes. Both from a thread."""
        self.code, self.got, self.status, self.server, self.running = code, got, status, server, True
        threading.Thread(target=self.work, daemon=True).start()

    def stop(self):
        self.running = False

    def work(self):
        since, wait = "all", 3
        while self.running:
            trouble = "the connection was closed"
            try:
                request = urllib.request.Request(f"{self.server}/{topic(self.code)}/json?since={since}",
                                                 headers={"User-Agent": "StashPilot"})
                with urllib.request.urlopen(request, timeout=100, context=trust()) as stream:    # it shows a sign of life every 45 s
                    for line in stream:
                        if not self.running:
                            return
                        event = json.loads(line)
                        if event.get("event") == "open":
                            wait = 3
                            self.status("on")
                        elif event.get("event") == "message":
                            since = event["id"]
                            state = unseal(self.code, event.get("message", ""))
                            if state:
                                self.got(state)
            except (OSError, ValueError, KeyError) as e:
                trouble = why(e)
            except RuntimeError:        # the window is closed
                return
            if self.running:
                try:
                    self.status(trouble)
                except RuntimeError:
                    return
                time.sleep(wait)
                wait = min(wait * 2, 300)
