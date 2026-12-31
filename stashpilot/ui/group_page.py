"""The Group page: up to five players, and the quests they have together."""
import html
import math
import secrets
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ..core import group
from ..core.prices import MODES, age
from .motion import Button, Switch, confirm
from .quest_panels import plain
from .theme import DIM, GOLD, GREEN, RED, SOFT, deck, font, look, picture

QUIET, SLOW, MANY = 4000, 300_000, 120      # ms to wait before sending | the same after this many messages in a day
GIVEN = 3 * 24 * 3600        # seconds that a step marked for everyone is passed on to those who were away
NEAR = 60                   # metres between players who spawned together
DEAD = 3600                 # seconds that a player stays dead at most: no raid takes longer
TOGETHER = 30 * 60          # seconds between the starts of two players who are in the same raid
AGAIN = 9 * 3600            # the relay forgets after 12 hours, so say everything again before that
ANY = "All maps"


class Group(QObject):
    """Keeps the group up to date: sends your quests when they change and takes in those of the others."""
    changed = Signal()                      # members or their quests, or in and out of a group
    problem = Signal(str)
    received = Signal(str, object)          # code, state
    connection = Signal(str, str)           # code, "on" or why there is no connection
    sent = Signal(str, object, str)         # code, what was sent, error
    news = Signal(str)                      # something to tell you
    marked = Signal(str, bool, str)         # a friend marked a step for everyone: your goal id, done, text to show

    def __init__(self, cfg, save, quests):
        super().__init__()
        self.cfg, self.save, self.quests = cfg, save, quests
        self.listener, self.online, self.last, self.busy = None, False, None, False
        self.kin = None, {}                 # the QuestBook it is of, {quest id: (quest, all versions of it)}
        self.trouble = ""                   # why there is no connection
        self.last_time, self.today = 0, (0, 0)      # when we sent | (day, messages sent on it)
        self.later = QTimer(self, singleShot=True)
        self.later.timeout.connect(self.send)
        self.clock = QTimer(self, interval=60_000)
        self.clock.timeout.connect(self.tick)
        self.received.connect(self.on_received)
        self.connection.connect(self.on_connection)
        self.sent.connect(self.on_sent)
        quests.changed.connect(self.take)       # the quests are loaded
        if self.now():
            self.connect_()

    def now(self):
        """The group you are in, or None: {code, id, joined, members: {id: state}, sent: the others heard of you,
        gave: [[goal, done, time, ids of the dead]] steps you marked for everyone,
        kicked: {member: time} who was removed, by you or a friend,
        boost: [[members], time] whose quests are the only ones that everyone sees, see boosting,
        dead: [[member, dead, time, start of your raid]] who you marked as dead or alive, taken: {member/goal: [time, your goal or ""]}}"""
        return self.cfg["group"]

    def server(self):
        return self.cfg.get("group_server") or group.SERVER

    def connect_(self):
        code = self.now()["code"]
        self.listener = group.Listener(code, lambda s: self.received.emit(code, s),
                                       lambda s: self.connection.emit(code, s), self.server())
        self.clock.start()

    def join(self, code):
        self.cfg["group"] = dict(code=code, id=secrets.token_hex(8), joined=time.time(), members={})
        self.last, self.online, self.trouble = None, False, ""
        self.save()
        self.connect_()
        self.changed.emit()

    def leave(self, note=""):
        g = self.now()
        if not g:
            return
        self.listener.stop()
        self.later.stop()
        self.clock.stop()
        if g.get("sent"):                   # the others know about you
            bye, server = dict(self.state(), active=[], steps=[], raid="", bye=True), self.server()

            def work():
                try:
                    group.send(g["code"], bye, server)
                except (OSError, ValueError):
                    pass                    # they drop you by themselves after a week
            threading.Thread(target=work).start()       # not a daemon: also finishes when the app closes
        self.cfg["group"], self.listener, self.last = None, None, None
        self.save()
        self.changed.emit()
        if note:
            self.problem.emit(note)

    # ---- you
    def state(self):
        g, mode = self.now(), MODES[self.cfg["mode"]]
        active, steps = self.cfg["quests_active"].get(mode, []), self.cfg["quests_steps"].get(mode, [])
        book = self.quests.book
        if book and book.mode == mode:      # finished steps of old quests do not matter to anyone
            mine = set(active)
            goals = {goal.id for q in book.quests if q.id in mine for goal in q.goals}
            steps = [s for s in steps if s in goals]
        raid = self.cfg["raid"] if self.cfg["raid"] and self.cfg["raid"]["mode"] == mode else None
        off = self.cfg["quests_off"].get(mode, {}).get(raid["place"], []) if raid else []
        start = raid and raid.get("start")
        return dict(id=g["id"], name=self.cfg["group_name"], mode=mode, active=list(active), steps=list(steps),
                    raid=raid["place"] if raid else "", off=[i for i in off if i in active], skip=list(raid.get("skip", [])) if raid else [],
                    start=[round(v, 1) for v in (start[0], raid.get("height") or 0, start[1])] if start else [],
                    exits=dict(raid.get("exits") or {}) if raid else {}, gave=g.get("gave", []),
                    boost=g.get("boost", [[], 0]), kicked=[[who, when] for who, when in self.kicked().items()][-20:], dead=self.marks(), since=self.raid_start(), joined=g["joined"], time=time.time())

    @staticmethod
    def same(a, b):
        return a and b and all(a[k] == b[k] for k in a if k != "time")

    def note(self):
        """Call when anything of yours may have changed."""
        if self.now() and self.online and not self.later.isActive() and not self.same(self.state(), self.last):
            self.later.start(SLOW if self.today[0] == time.time() // 86400 and self.today[1] >= MANY else QUIET)

    def send(self):
        g = self.now()
        if not g or not self.online or self.busy:
            return
        if len([m for m in self.others() if m["joined"] <= g["joined"]]) >= group.MOST:
            self.leave(f"This group is full: it already has {group.MOST} players.")
            return
        state, code, server, day = self.state(), g["code"], self.server(), time.time() // 86400
        self.busy, self.today = True, (day, (self.today[1] if self.today[0] == day else 0) + 1)

        def work():
            try:
                group.send(code, state, server)
                error = ""
            except (OSError, ValueError) as e:
                error = group.why(e)
            try:
                self.sent.emit(code, state, error)
            except RuntimeError:            # the window is closed
                pass
        threading.Thread(target=work, daemon=True).start()

    def on_sent(self, code, state, error):
        self.busy = False
        if not self.now() or self.now()["code"] != code:
            return
        if error:
            self.problem.emit("Could not send your quests to the group, trying again later: " + error)
            self.later.start(SLOW)
            return
        self.last, self.last_time = state, time.time()
        if not self.now().get("sent"):
            self.now()["sent"] = True
            self.save()
        self.note()                         # changed while it was on its way
        self.changed.emit()

    def tick(self):
        if self.online and self.last and time.time() - self.last_time > AGAIN:
            self.send()
        self.changed.emit()                 # "5 min ago"

    # ---- the others
    def others(self):
        g = self.now()
        blank = dict(off=[], skip=[], start=[], exits={})       # what an older version does not tell
        return [blank | m for m in g["members"].values() if time.time() - m["time"] < group.GONE] if g else []

    def members(self):
        """Everyone who is in, you first."""
        if not self.now():
            return []
        me = self.state()
        return [me] + [m for m in group.first([me, *self.others()]) if m["id"] != me["id"]]

    def with_quest(self, quest):
        """Names of the others in your game mode who have this quest too."""
        if not self.now():
            return []
        me = self.state()
        ids = {q.id for q in self.quests.book.quests if plain(q.name) == plain(quest.name)} if self.quests.book else {quest.id}
        return [m["name"] for m in self.members()[1:] 
                if m["mode"] == me["mode"] and ids & set(m["active"]) and not self.is_dead(m)]

    # ---- the same raid for everyone
    def mates(self):
        """Those who are in this raid with you: they pressed “Enter raid” for the same map at about the same time."""
        raid = self.cfg["raid"]
        if not self.now() or not raid:
            return []
        start = self.raid_start()
        return [m for m in self.members()[1:] if m["mode"] == raid["mode"] and m["raid"] == raid["place"]
                and abs(m["since"] - start) < TOGETHER and not self.is_dead(m)]

    # ---- boosting: only the quests of some of you
    def boosting(self):
        """Who is boosted now, those in your game mode who did not die in this raid. -> [their states], you are in it as well"""
        g = self.now()
        ids = set(g.get("boost", [[]])[0]) if g else ()
        start = self.raid_start()
        return [m for m in self.members() if m["id"] in ids and m["mode"] == MODES[self.cfg["mode"]]
                and not (start and self.is_dead(m, start))] if ids else []

    def boosted(self):
        """-> [(id, name)] of those who are boosted now"""
        return [(m["id"], "you" if m["id"] == self.now()["id"] else m["name"]) for m in self.boosting()]

    def boost(self, who, on=True):
        """Boosts a player too, or stops that. who: "" stops all of it. It goes for everyone in the group."""
        g = self.now()
        if g:
            ids, when = g.get("boost", [[], 0])
            here = {m["id"] for m in self.members()}
            ids = [i for i in ids if i != who and i in here] + [who] * on if who else []
            g["boost"] = [ids, max(time.time(), when + 0.001)]     # also when the clock of a friend is ahead
            self.save()
            self.note()
            self.news.emit(self.boost_text())
            self.changed.emit()

    def boost_text(self):
        names = [name for _, name in self.boosted()]
        return f"Boosting {' and '.join(names)}: the maps only show {'your' if names == ['you'] else 'their'} quests, for everyone in the group." \
            if names else "Nobody is boosted now: the maps show your own quests again."

    def shared(self, place=None):
        """What the others have to do in this raid, or on another map when you boost somebody. For the USEC and BEAR version of
        a quest it is one of the two, yours if you have it. place: "" for all maps
        -> {goal id: names} of what is still to do, {goal ids} of what they finished"""
        boosting, out, did = self.boosting(), {}, set()
        book, mates = self.quests.book, [m for m in boosting if m["id"] != self.now()["id"]] if boosting else self.mates()
        if not book or not mates:
            return out, did
        if self.kin[0] is not book:
            by_name = {}
            for q in book.quests:
                by_name.setdefault((plain(q.name), len(q.goals)), []).append(q)
            self.kin = book, {q.id: (q, some) for some in by_name.values() for q in some}
        mine, place = self.quests.active(), self.cfg["raid"]["place"] if place is None else place
        had = {i for m in mates for i in m["active"]}
        for m in mates:
            there = m["raid"] == place          # what they switched off is for the map of their raid
            off, over, skip = set(m["off"]) if there else (), set(m["steps"]), set(m["skip"]) if there else ()
            for i in m["active"]:
                q, some = self.kin[1].get(i, (None, []))
                if not q or i in off or place and q.maps and place not in q.maps:
                    continue
                one = min((t for t in some if t.id in mine), key=lambda t: t.id, default=None) \
                    or min((t for t in some if t.id in had), key=lambda t: t.id)
                for g, same in zip(q.goals, one.goals):
                    if g.id in over:
                        did.add(same.id)
                    elif g.id not in skip and m["name"] not in out.setdefault(same.id, []):
                        out[same.id].append(m["name"])
        return out, did - out.keys()

    def meeting(self, start):
        """One start for all who spawned together, so that everyone gets the same route.
        start: yours (x, y, z) or None. -> (start, exits, name of the one it is from, "" for yourself)"""
        me = self.state() if self.now() else None
        for m in sorted([*self.mates(), *([dict(me, start=start or [])] if me else [])], key=lambda m: (m["joined"], m["id"])):
            if m["start"] and (not start or math.dist(m["start"], start) < NEAR):
                return tuple(m["start"]), m["exits"], "" if m["id"] == me["id"] else m["name"]
        return start, {}, ""

    # ---- removing somebody
    def kicked(self):
        """Who was removed. -> {member: time}. Forgotten when they would have been dropped anyway"""
        return {who: when for who, when in self.now().get("kicked", {}).items() if time.time() - when < group.GONE}

    def kick(self, who):
        """Removes a player for everyone. The app of that player leaves the group when it hears of it."""
        g = self.now()
        if g and who != g["id"]:
            g["kicked"] = self.kicked() | {who: time.time()}
            g["members"].pop(who, None)
            self.save()
            self.note()
            self.changed.emit()

    # ---- who is dead
    def raid_start(self):
        """When your raid began, also after a transit. 0 if you are not in one."""
        raid = self.cfg["raid"]
        return (raid["been"][0] if raid.get("been") else raid)["since"] if raid else 0

    def marks(self):
        """Who you marked as dead or alive, until you begin another raid."""
        start = self.raid_start()
        return [[who, dead, when] for who, dead, when, raid in self.now().get("dead", [])
                if time.time() - when < DEAD and (not start or start == raid)]

    def is_dead(self, member, after=0):
        """The last one to say something about it is right, until this player begins another raid. after: only what was said since"""
        said = [mark for m in self.others() for mark in m.get("dead", [])] + self.marks()
        said = [(when, dead) for who, dead, when in said
                if who == member["id"] and time.time() - when < DEAD and when > max(member.get("since", 0), after)]
        return bool(said) and max(said)[1]

    def set_dead(self, who, dead):
        if self.now():
            self.now()["dead"] = [m for m in self.now().get("dead", []) if m[0] != who and time.time() - m[2] < DEAD] \
                + [[who, dead, time.time(), self.raid_start()]]
            self.save()
            self.note()
            self.changed.emit()

    def players(self):
        """-> [(id, name, dead)], you first"""
        return [(m["id"], "You" if n == 0 else m["name"], self.is_dead(m)) for n, m in enumerate(self.members())]

    # ---- steps for everyone
    def twins(self, goal):
        """This step in the USEC and BEAR version of its quest. -> [(quest, goal)]"""
        book = self.quests.book
        quest = book and next((q for q in book.quests if any(g.id == goal for g in q.goals)), None)
        if not quest:
            return []
        n = [g.id for g in quest.goals].index(goal)
        return [(quest, quest.goals[n])] + [
            (q, q.goals[n]) for q in book.quests
            if q is not quest and plain(q.name) == plain(quest.name) and len(q.goals) == len(quest.goals)]

    def waiting(self, goal):
        """Names of the others who still have to do this step: not the dead, and nobody once you are."""
        if not self.now() or not self.quests.book or self.is_dead(self.state()):
            return []
        same = self.twins(goal)
        return [m["name"] for m in self.members()[1:] if m["mode"] == self.quests.mode and not self.is_dead(m) and any(
            q.id in m["active"] and g.id not in m["steps"] for q, g in same)]

    def given(self, goal):
        """Whether you marked this step for everyone."""
        return bool(self.now()) and any(i == goal and on for i, on, *_ in self.now().get("gave", []))

    def give(self, goal, on=True):
        """Marks a step for everyone who has the quest, or takes that back."""
        if self.now() and self.given(goal) != on:
            old = [g for g in self.now().get("gave", []) if g[0] != goal and time.time() - g[2] < GIVEN]
            self.now()["gave"] = old[-19:] + [
                [goal, on, time.time(), [m["id"] for m in self.others() if self.is_dead(m)]]]
            self.save()
            self.note()

    def take(self):
        """Steps that the others marked for everyone. Each one counts once, so you can undo it for yourself."""
        g, book = self.now(), self.quests.book
        todo = [(m, *gave) for m in self.others() for gave in m.get("gave", [])
                if gave[2] > g["joined"] and gave[2] > g.get("taken", {}).get(f"{m['id']}/{gave[0]}", [0])[0]] if g else []
        if not todo:
            return
        if not book:
            self.quests.load(MODES[self.cfg["mode"]])       # calls this again
            return
        for m, goal, on, when, dead in todo:
            if m["mode"] != book.mode:
                continue                    # when you play that mode again
            taken = g.setdefault("taken", {})
            key, steps, mine = f"{m['id']}/{goal}", self.quests.saved("quests_steps"), ""
            before = taken.get(key, [0, ""])[1]
            if on and self.cfg["group_accept"] and g["id"] not in dead:
                active = self.quests.active()
                mine = next((t.id for q, t in self.twins(goal) if q.id in active and t.id not in steps), "")
            taken[key] = [when, mine]
            change = mine if on else before if before in steps else ""
            if change:
                text = next(f"{q.name}, {t.text}" for q, t in self.twins(change) if t.id == change)
                self.marked.emit(change, on, f"{m['name']} marked this as done for everyone: {text}" if on else
                                 f"{m['name']} took this back, it is not done after all: {text}")
        self.save()

    def on_received(self, code, state):
        g = self.now()
        if not g or g["code"] != code or state["id"] == g["id"] or state["id"] in self.kicked():
            return
        out = {who: when for who, when in state["kicked"] if time.time() - when < group.GONE}
        if g["id"] in out:
            self.leave("You were removed from the group. To come back, enter the group code again.")
            return
        if out.keys() - self.kicked().keys():       # passed on too, for friends who are away now
            g["kicked"] = self.kicked() | out
            for who in out:
                gone = g["members"].pop(who, None)
                if gone:
                    self.news.emit(f"{gone['name']} was removed from the group by {state['name']}")
        boost = state["boost"][1] > g.get("boost", [[], 0])[1] and state["boost"]
        was = self.boosted()
        old, before = g["members"].get(state["id"]), {who: dead for who, _, dead in self.players()}
        if old and old["time"] >= state["time"]:
            return
        if state["bye"]:
            if not old:
                return
            del g["members"][state["id"]]
        else:
            g["members"][state["id"]] = state
        if boost:                           # the last one to choose is right, and it is passed on
            g["boost"] = boost
            if self.boosted() != was:
                self.news.emit(self.boost_text())
        self.save()
        self.take()
        for who, name, dead in self.players():
            if dead != before.get(who, False):
                self.news.emit(("You are" if name == "You" else f"{name} is") + (
                    f" dead, says {state['name']}: left out of the quest progress of this raid" if dead else " back in"))
        self.changed.emit()

    def on_connection(self, code, status):
        if self.now() and self.now()["code"] == code:
            self.online = status == "on"
            self.trouble = "" if self.online else status
            if self.online and not self.last:
                self.later.start(QUIET)     # first hear who is there already
            self.note()
            self.changed.emit()


class GroupPage(QWidget):
    wanted = Signal(str, object)            # plan this map in Maps: place, quest ids

    def __init__(self, status, cfg, save, the_group, quests):
        super().__init__()
        self.status, self.cfg, self.save, self.group, self.quests = status, cfg, save, the_group, quests
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start_page())
        self.stack.addWidget(self.group_view())
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.stack)
        self.later = QTimer(self, singleShot=True, interval=60)     # many messages at once, one new list
        self.later.timeout.connect(self.fill)
        the_group.changed.connect(self.later.start)
        the_group.problem.connect(self.on_problem)
        quests.changed.connect(self.later.start)

    # ---- not in a group
    def start_page(self):
        card = look(QFrame(), "card")
        card.setFixedWidth(560)
        title = QLabel("PLAY TOGETHER")
        title.setFont(font(28, spacing=2))
        about = QLabel(f"See which quests you and your friends have together, for up to {group.MOST} players. One of you "
                       "makes a group and sends the code to the others.", wordWrap=True)
        self.name = QLineEdit(self.cfg["group_name"], maxLength=20, placeholderText="How your friends know you")
        self.code = QLineEdit(placeholderText="Code from a friend: ABCD-EFGH-IJKL-MNOP")
        self.make = deck(Button("Make a group"), "add")
        self.enter = look(Button("Join"), "main")
        self.note = look(QLabel(wordWrap=True), "warn")
        safe = QLabel("Free and without an account. Your name, quests, game mode and the map you are in a raid on go to the "
                      "group through the public relay ntfy.sh. They are encrypted: only people with the code can read them.",
                      wordWrap=True)
        look(safe, "soft")
        box = QVBoxLayout(card)
        box.setContentsMargins(28, 24, 28, 24)
        box.setSpacing(10)
        box.addWidget(title)
        box.addWidget(about)
        box.addSpacing(8)
        box.addWidget(QLabel("Your name"))
        box.addWidget(self.name)
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        row.addWidget(self.enter)
        box.addSpacing(8)
        box.addLayout(row)
        line = QHBoxLayout()
        line.addWidget(QLabel("No group yet?"))
        line.addWidget(self.make)
        line.addStretch()
        box.addLayout(line)
        box.addWidget(self.note)
        box.addWidget(safe)
        for w in (about, safe):             # else the card is made too low for them
            w.setMinimumHeight(w.heightForWidth(504))
        for w in (self.name, self.code):
            w.setMinimumHeight(32)
            w.textChanged.connect(self.typed)
        self.make.clicked.connect(lambda: self.join(group.new_code()))
        self.enter.clicked.connect(lambda: self.join(group.tidy(self.code.text())))
        self.code.returnPressed.connect(self.enter.click)
        self.typed()
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.addStretch(2)
        outer.addWidget(card, 0, Qt.AlignHCenter)
        outer.addStretch(3)
        return page

    def typed(self):
        named = bool(self.name.text().strip())
        self.make.setEnabled(named)
        self.enter.setEnabled(named and bool(group.tidy(self.code.text())))

    def join(self, code):
        try:
            group.seal(code, {})
        except ImportError:
            self.note.setText("A part of the app is missing. Close it and start it with “Start StashPilot.bat”, or run: "
                              "pip install -r requirements.txt")
            return
        self.cfg["group_name"] = self.name.text().strip()
        self.note.clear()
        self.code.clear()
        self.group.join(code)

    def on_problem(self, text):
        self.status(text)
        self.note.setText("" if self.group.now() else text)

    # ---- in a group
    def group_view(self):
        self.shown_code = QLabel(textInteractionFlags=Qt.TextSelectableByMouse)
        self.shown_code.setFont(font(20, spacing=1.5))
        copy = self.copier = deck(Button("Copy code"), "copy")
        copy.clicked.connect(self.copy)
        leave = Button("Leave group")
        leave.clicked.connect(self.leave)
        self.state = QLabel()
        top = QHBoxLayout()
        top.addWidget(QLabel("Group code"))
        for w in (self.shown_code, copy, self.state):
            top.addWidget(w)
        top.addStretch()
        top.addWidget(leave)
        self.trouble = look(QLabel(wordWrap=True), "warn")
        self.trouble.setFont(font(14))
        self.trouble.hide()
        self.players = QHBoxLayout()
        self.players.setSpacing(8)
        self.boosts = look(QFrame(), "chosen")
        self.boost_note = QLabel(wordWrap=True, textFormat=Qt.RichText)
        stop = Button("Stop boosting")
        stop.setToolTip("For everyone in the group")
        stop.clicked.connect(lambda: self.group.boost(""))
        line = QHBoxLayout(self.boosts)
        line.setContentsMargins(12, 6, 8, 6)
        line.addWidget(self.boost_note, 1)
        line.addWidget(stop)
        self.boosts.hide()
        self.best = QLabel(wordWrap=True, textFormat=Qt.RichText)
        self.best.linkActivated.connect(self.place_clicked)
        self.places = QComboBox()
        self.places.addItem(ANY)
        self.places.currentTextChanged.connect(lambda: self.fill_quests())
        self.shared = Switch("Only quests that two or more of us have", checked=self.cfg["group_shared"])
        self.shared.toggled.connect(self.shared_toggled)
        self.search = QLineEdit(placeholderText="Search quest or trader", clearButtonEnabled=True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(lambda: self.fill_quests())
        self.accept = Switch("Friends can mark steps as done for me", checked=self.cfg["group_accept"])
        self.accept.setToolTip("When a friend presses “Done for everyone” on a step that you have too.\n"
                               "You can always undo it above the map.")
        self.accept.toggled.connect(self.accept_toggled)
        self.listed = []                    # those of your own quests that are in the list
        self.plan = look(deck(Button(), "maps", dark=True), "main")
        self.plan.setToolTip("Opens this map with only the quests of this list that you have, to plan a raid together")
        self.plan.clicked.connect(lambda: self.wanted.emit(self.places.currentText(), set(self.listed)))
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Map"))
        for w in (self.places, self.plan, self.shared, self.accept):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 2, 0, 0)
        box.setSpacing(9)
        box.addLayout(top)
        box.addWidget(self.trouble)
        box.addLayout(self.players)
        box.addWidget(self.boosts)
        box.addWidget(self.best)
        box.addLayout(bar)
        box.addWidget(self.tree, 1)
        return page

    def copy(self):
        QApplication.clipboard().setText(self.group.now()["code"])
        confirm(self.copier)
        self.status("Copied the group code. Send it only to people you play with.")

    def leave(self):
        if QMessageBox.question(self, "Leave group", "Leave this group? The others will no longer see your quests. "
                                "You can come back with the same code.") == QMessageBox.Yes:
            self.group.leave()

    def kick(self, who, name):
        if QMessageBox.question(self, "Remove from group", f"Remove {name} from the group, for everyone?\n\nAnyone who still "
                                "has the group code can join again. To keep somebody out for good, leave and make a new group.") \
                == QMessageBox.Yes:
            self.group.kick(who)
            self.status(f"Removed {name} from the group.")

    def shared_toggled(self, on):
        self.cfg["group_shared"] = on
        self.save()
        self.fill_quests()

    def accept_toggled(self, on):
        self.cfg["group_accept"] = on
        self.save()

    def place_clicked(self, place):
        self.places.setCurrentText(place)

    def load(self, mode):
        """Call whenever the page is shown."""
        self.quests.load(mode)
        self.fill()

    def fill(self):
        g = self.group.now()
        self.stack.setCurrentIndex(int(bool(g)))
        if not g or not self.isVisible():
            return
        self.shown_code.setText(g["code"])
        on = self.group.online
        trouble = self.group.trouble
        self.state.setText("●  Connected" if on else "●  Not connected, trying again" if trouble else "●  Connecting…")
        self.trouble.setText(f"Not connected: {trouble}.")
        self.trouble.setVisible(bool(trouble))
        self.state.setStyleSheet(f"color: {'#70d67a' if on else '#f5c542'}; padding-left: 10px")
        while self.players.count():
            old = self.players.takeAt(0).widget()
            if old:
                old.deleteLater()
        people = self.group.members()
        boosted, chosen = {i for i, _ in self.group.boosted()}, g.get("boost", [[]])[0]
        self.boosts.setVisible(bool(boosted))
        self.boost_note.setText(f"<b>{html.escape(self.group.boost_text().split(':')[0])}</b>: the list below and the maps only show "
                                f"{'your' if boosted == {g['id']} else 'their'} quests. This goes for everyone in the group.")
        modes = {v: k for k, v in MODES.items()}
        for n, m in enumerate(people):
            dead = self.group.is_dead(m)
            raid = "" if dead else m["raid"]
            card = look(QFrame(), "alert" if raid else "me" if n == 0 else "card")
            seen = "you" if n == 0 else "updated " + (
                "just now" if time.time() - m["time"] < 90 else age(time.time() - m["time"]) + " ago")
            other = "" if m["mode"] == people[0]["mode"] else " &nbsp;<span style='color:#f5c542'>other game mode</span>"
            text = QLabel(f"<b style='font-size:16px'>{html.escape(m['name'])}</b> &nbsp;<span style='color:#a8b2bb'>{seen}</span>"
                          f"<br>{len(m['active'])} quests, {html.escape(modes.get(m['mode'], '?'))}{other}"
                          + (f"<br><span style='color:#e45c5c'><b>In raid: {html.escape(raid)}</b></span>" if raid else "")
                          + ("<br><b style='color:#e45c5c'>Dead</b>, left out of this raid" if dead else ""))
            inside = QHBoxLayout(card)
            inside.setContentsMargins(12, 7, 12, 8)
            inside.setSpacing(10)
            inside.addWidget(picture("player", 30, color=DIM if dead else RED if raid else GOLD if n == 0 else SOFT), 0, Qt.AlignTop)
            inside.addWidget(text, 1)
            text.setEnabled(not dead)
            mark = Button("Alive" if dead else "I died" if n == 0 else "Died")
            mark.setToolTip("Back in: counts for the quests again" if dead else
                            "Leaves this player out of the quest progress until their next raid")
            look(mark, "part")
            mark.clicked.connect(lambda _=False, who=m["id"], dead=dead: self.group.set_dead(who, not dead))
            side = QVBoxLayout()
            side.setSpacing(4)
            if len(people) > 1:
                lift = Button("Boosted" if m["id"] in chosen else "Boost", checkable=True, checked=m["id"] in chosen)
                lift.setToolTip("Stop boosting this player" if m["id"] in chosen else
                                "Everyone in the group sees only the quests of the players that you boost.\nYou can boost more than one.")
                lift.setEnabled(m["id"] in chosen or m["mode"] == people[0]["mode"])
                look(deck(lift, "up", 14, dark=m["id"] in chosen), "part")
                lift.clicked.connect(lambda on, who=m["id"]: self.group.boost(who, on))
                side.addWidget(lift)
            side.addWidget(mark)
            if n:
                kick = Button("Kick")
                kick.setToolTip("Remove this player from the group, for everyone")
                look(kick, "part")
                kick.clicked.connect(lambda _=False, who=m["id"], name=m["name"]: self.kick(who, name))
                side.addWidget(kick)
            side.addStretch()
            inside.addLayout(side)
            self.players.addWidget(card, 1)
        for _ in range(group.MOST - len(people)):
            free = look(QLabel("Free place", alignment=Qt.AlignCenter, enabled=False), "empty")
            self.players.addWidget(free, 1)
        self.fill_quests()

    def rows(self):
        """-> [(quest, [None or (steps done, steps) for each player])] for the players in your game mode"""
        people = [m for m in self.group.members() if m["mode"] == self.quests.mode]
        boosted = {i for i, _ in self.group.boosted()}
        people = [m for n, m in enumerate(people) if n == 0 or m["id"] in boosted or not self.group.is_dead(m)]
        same = {}               # USEC and BEAR have their own version of some quests
        for q in self.quests.book.quests:
            same.setdefault(plain(q.name), []).append(q)
        active, steps = [set(m["active"]) for m in people], [set(m["steps"]) for m in people]
        out = []
        for versions in same.values():
            has = [next((q for q in versions if q.id in a), None) for a in active]
            if any(has):
                out.append((next(q for q in has if q), [q and (sum(goal.id in s for goal in q.goals), len(q.goals))
                                                        for q, s in zip(has, steps)]))
        return people, out

    def fill_quests(self):
        if not self.group.now():
            return
        if not self.quests.book:
            self.best.setText("Loading quests…")
            return
        people, rows = self.rows()
        boosted = {i for i, _ in self.group.boosted()}
        if boosted:                         # only what they have
            rows = [(q, has) for q, has in rows if any(h and m["id"] in boosted for h, m in zip(has, people))]
        together = {}
        for q, has in rows:
            if boosted or sum(map(bool, has)) > 1:
                for place in q.maps:
                    together.setdefault(place, []).append(sum(map(bool, has)))
        top = sorted(together.items(), key=lambda t: (-sum(t[1]), t[0]))
        shared = sum(sum(map(bool, has)) > 1 for _, has in rows)
        self.best.setText(
            f"<span style='font-size:17px'><b>{f'{len(rows)} quest' + 's' * (len(rows) != 1) + ' to boost' if boosted else f'{shared} quest' + 's' * (shared != 1) + ' together'}</b></span>" + (
                f" &nbsp; Best maps for {'this' if boosted else 'the group'}: " + ", ".join(
                    f"<a style='color:#5eb3ff' href='{html.escape(p)}'>{html.escape(p)}</a> ({len(n)})" for p, n in top[:4])
                if top else "") if len(people) > 1 else
            "<span style='font-size:17px'><b>Nobody else here yet</b></span> &nbsp; Send the group code to your friends."
            if len(self.group.members()) < 2 else
            "<span style='font-size:17px'><b>Nobody to compare with now</b></span> &nbsp; The others are dead or play in "
            "another game mode.")
        chosen = self.places.currentText()
        self.places.blockSignals(True)
        self.places.clear()
        self.places.addItems([ANY, *self.quests.book.places])
        self.places.setCurrentText(chosen)
        self.places.blockSignals(False)
        words = self.search.text().lower().split()
        t, at = self.tree, self.tree.verticalScrollBar().value()
        t.clear()
        t.setColumnCount(4 + len(people))
        t.setHeaderLabels(["Quest", "Together", "Trader", "Map", *("You" if n == 0 else m["name"] for n, m in enumerate(people))])
        head = t.header()
        head.setStretchLastSection(False)
        for col in range(t.columnCount()):
            t.headerItem().setTextAlignment(col, Qt.AlignCenter if col == 1 or col > 3 else Qt.AlignLeft | Qt.AlignVCenter)
            head.setSectionResizeMode(col, QHeaderView.Stretch if col in (0, 3) else QHeaderView.Interactive)
        for col, width in ((1, 80), (2, 110), *((n, 120) for n in range(4, t.columnCount()))):
            t.setColumnWidth(col, width)
        self.shared.setVisible(not boosted)
        only = self.shared.isChecked() and len(people) > 1 and not boosted
        items, self.listed = [], []
        for q, has in sorted(rows, key=lambda r: (-sum(map(bool, r[1])), r[0].name)):
            n = sum(map(bool, has))
            if only and n < 2 or chosen != ANY and q.maps and chosen not in q.maps \
                    or not all(w in f"{q.name} {q.trader}".lower() for w in words):
                continue
            item = QTreeWidgetItem([q.name, f"{n} of {len(people)}", q.trader, ", ".join(q.maps) or "any",
                                    *("" if not h else f"✓  {h[0]}/{h[1]}" if h[0] else "✓" for h in has)])
            item.setToolTip(0, "\n".join("• " + goal.text for goal in q.goals))
            item.setToolTip(3, item.text(3))
            item.setForeground(0, GOLD if n == len(people) > 1 else self.palette().text())
            item.setForeground(2, DIM)
            for col in (1, *range(4, t.columnCount())):
                item.setTextAlignment(col, Qt.AlignCenter)
            for col, h in enumerate(has, 4):
                item.setForeground(col, GREEN)
                if h:
                    item.setToolTip(col, f"{h[0]} of {h[1]} steps finished")
            items.append(item)
            if has[0] or boosted:
                self.listed.append(q.id)
        n = len(self.listed)
        self.plan.setText("Choose a map to plan" if chosen == ANY else f"Plan {'this quest' if n == 1 else f'these {n} quests'} "
                          f"on {chosen}" if n else "No quests to plan" if boosted else "No quests of yours to plan")
        self.plan.setEnabled(chosen != ANY and n > 0)
        t.addTopLevelItems(items)
        t.verticalScrollBar().setValue(at)
