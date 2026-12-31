"""The panels beside the maps: which quests you have, and the plan for the opened map."""
import html
import re
import threading
from urllib.parse import quote

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QDesktopServices
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QTextBrowser,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.planner import Plan, QuestBook
from ..core.wikiquests import norm
from .quest_sync import QuestSync
from .raid_panels import way_text
from .theme import DIM, GOLD, SOFT, icon

MINE, NEW, DONE = "mine", "new", "done"     # where a quest stands
SHOW = {"open": ("Show uncompleted", {MINE, NEW}, "Your quests and the ones you have not started"),
        "mine": ("Show only mine", {MINE}, "The quests you ticked"),
        "new": ("Show not started", {NEW}, "Quests that are neither ticked nor completed"),
        "done": ("Show completed", {DONE}, "Quests you finished"),
        "all": ("Show all", {MINE, NEW, DONE}, "Every quest, completed ones are crossed out")}


def plain(name):
    """The same for the USEC and BEAR version of a quest, to compare names."""
    return norm(re.sub(r" \((?:USEC|BEAR|story|hand in the key)\)", "", name))


class QuestPanel(QWidget):
    """Tick the quests you have; tick a step inside one when it is finished."""
    got = Signal(str, object, str)      # mode, QuestBook, error
    changed = Signal()                  # other quests or steps ticked, or loaded

    def __init__(self, cfg, save):
        super().__init__()
        self.cfg, self.save = cfg, save
        self.mode, self.book, self.place = None, None, None
        self.opened, self.words = set(), {}     # quests folded open | quest id -> text to search in
        self.title = QLabel(wordWrap=True)
        self.search = QLineEdit(placeholderText="Search quest, trader or objective",
                                clearButtonEnabled=True)
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        if cfg.pop("quests_only_mine", False):      # the checkbox that this menu replaced
            cfg["quests_show"] = "mine"
        self.show_only = QComboBox()
        for key, (text, _, tip) in SHOW.items():
            self.show_only.addItem(text, key)
            self.show_only.setItemData(self.show_only.count() - 1, tip, Qt.ToolTipRole)
        self.show_only.setCurrentIndex(max(0, self.show_only.findData(cfg["quests_show"])))
        self.show_only.setToolTip("Which quests are in the list")
        self.syncer = QuestSync(self)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Quest", "Trader", "Level"])
        self.tree.setWordWrap(True)
        self.tree.setIndentation(16)
        head = self.tree.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setColumnWidth(1, 95)
        self.tree.setColumnWidth(2, 48)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.title)
        row = QHBoxLayout()
        row.addWidget(self.search, 1)
        row.addWidget(self.show_only)
        box.addLayout(row)
        box.addWidget(self.tree, 1)
        box.addWidget(QLabel("Tick the quests you have. Open one with the arrow to tick\n"
                             "off steps you already finished."))
        self.later = QTimer(self, singleShot=True, interval=120)    # not for every letter
        self.later.timeout.connect(self.fill)
        self.search.textChanged.connect(lambda: self.later.start())
        self.tree.itemExpanded.connect(self.expanded)
        self.tree.itemCollapsed.connect(lambda item: self.opened.discard(item.data(0, Qt.UserRole)[1]))
        self.show_only.currentIndexChanged.connect(self.show_changed)
        self.tree.itemChanged.connect(self.ticked)
        self.got.connect(self.on_got)

    # ---- data
    def load(self, mode):
        if self.mode == mode:
            return
        self.mode, self.book = mode, None
        self.fill()
        self.title.setText("<b>Loading quests…</b>")

        def work():
            try:
                self.got.emit(mode, QuestBook(mode), "")
            except Exception as e:
                self.got.emit(mode, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_got(self, mode, book, error):
        if mode != self.mode:           # switched meanwhile
            return
        if book is None:
            self.mode = None            # try again next time
            self.title.setText("<b>Could not load quests</b><br>" + html.escape(error))
            return
        self.book = book
        self.words = {q.id: " ".join([q.name, q.trader, *q.maps, *(g.text for g in q.goals)]).lower()
                      for q in book.quests}
        self.adopt()
        self.fill()
        self.changed.emit()
        threading.Thread(target=book.prepare, daemon=True).start()

    def adopt(self):
        """Quests ticked while only the wiki had them stay ticked once tarkov.dev has them too."""
        ids = {q.id for q in self.book.quests}
        for mine in (self.saved("quests_active"), self.saved("quests_done")):
            for old in [i for i in mine if i.startswith("wiki:") and i not in ids]:
                new = [q.id for q in self.book.quests if norm(q.name) == norm(old[5:])]
                if new:
                    mine.remove(old)
                    mine += [i for i in new if i not in mine]

    def saved(self, what):
        """PvP, PvE and Seasonal each have their own progress."""
        return self.cfg[what].setdefault(self.mode, []) if self.mode else []

    def active(self):
        return set(self.saved("quests_active"))

    def standing_of(self, name):
        """How far you are with the quest of this name: done, mine or new. None if that is not known.
        USEC and BEAR have their own version of some quests: the furthest one counts."""
        if not self.book or not (self.saved("quests_active") or self.saved("quests_done")):
            return None
        mine, done = self.active(), set(self.saved("quests_done"))
        found = {self.standing(q.id, mine, done) for q in self.book.quests if plain(q.name) == plain(name)}
        return next((s for s in (MINE, DONE, NEW) if s in found), None)

    def forget(self, quests):
        """As if you never had these: for quests of an earlier character."""
        gone = set(quests)
        goals = {g.id for q in self.book.quests if q.id in gone for g in q.goals}
        for what, ids in (("quests_active", gone), ("quests_done", gone), ("quests_steps", goals)):
            self.saved(what)[:] = [i for i in self.saved(what) if i not in ids]
        self.drop_notes(gone, goals)

    def drop_notes(self, quests, goals):
        """What the Quest Guide remembers about quests that are over."""
        for what, ids in (("guide_pins", quests), ("guide_counts", goals)):
            for i in ids & set(self.cfg[what].get(self.mode, {})):
                del self.cfg[what][self.mode][i]

    def store(self, completed, added, failed, steps=None):
        """Quests that are over leave your list, new ones join it. steps: {goal id: finished}"""
        steps = steps or {}
        active, done, saved = (self.saved(k) for k in ("quests_active", "quests_done", "quests_steps"))
        gone = {*completed, *failed}
        over = {g.id for q in self.book.quests if q.id in gone for g in q.goals}
        self.drop_notes(gone, over)
        saved[:] = [i for i in saved if i not in over and steps.get(i, True)] \
            + [i for i, on in steps.items() if on and i not in saved and i not in over]
        active[:] = [i for i in active if i not in gone] + [i for i in added if i not in active]
        done += [i for i in completed if i not in done]
        for off in self.cfg["quests_off"].get(self.mode, {}).values():
            off[:] = [i for i in off if i not in gone]

    # ---- list
    def show_place(self, place):
        self.place = place
        self.fill()

    def here(self):
        """Quests of the opened map. The ones for any map are there once you have them."""
        if not self.book:
            return []
        mine = self.active()
        return [q for q in self.book.quests if self.place is None or self.place in q.maps
                or not q.maps and q.id in mine]

    def standing(self, quest, mine, done):
        """A quest on your list counts as yours, also when you finished it before."""
        return MINE if quest in mine else DONE if quest in done else NEW

    def fill(self):
        words = self.search.text().lower().split()
        mine = self.active()
        self.tree.setUpdatesEnabled(False)
        self.tree.blockSignals(True)
        self.tree.clear()
        items = []
        for q in self.here():
            if not all(w in self.words[q.id] for w in words):
                continue
            item = QTreeWidgetItem([q.name, q.trader, str(q.level or "")])
            item.setData(0, Qt.UserRole, ("quests_active", q.id))
            item.setCheckState(0, Qt.Checked if q.id in mine else Qt.Unchecked)
            item.setToolTip(0, "Map: " + (", ".join(q.maps) or "any")
                            + ("\nFrom the wiki: exact places are mostly unknown" if q.wiki else ""))
            item.setData(0, Qt.UserRole + 1, q)
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            items.append(item)
        self.tree.addTopLevelItems(items)
        for item in items:
            self.style(item)
            if item.data(0, Qt.UserRole)[1] in self.opened:
                self.expanded(item)
                item.setExpanded(True)
        self.tree.blockSignals(False)
        self.tree.setUpdatesEnabled(True)
        self.count()

    def expanded(self, item):
        """The steps of a quest are only made when it is folded open: making all is slow."""
        q = item.data(0, Qt.UserRole + 1)
        self.opened.add(q.id)
        if item.childCount():
            return
        finished = set(self.saved("quests_steps"))
        blocked = self.tree.blockSignals(True)
        for g in q.goals:
            line = QTreeWidgetItem(item, [g.text])
            line.setData(0, Qt.UserRole, ("quests_steps", g.id))
            line.setCheckState(0, Qt.Checked if g.id in finished else Qt.Unchecked)
            line.setToolTip(0, g.text)
            line.setFirstColumnSpanned(True)
            self.style(line)
        self.tree.blockSignals(blocked)

    def style(self, item):
        on = item.checkState(0) == Qt.Checked
        font = item.font(0)
        if item.parent():               # a step
            font.setStrikeOut(on)
            item.setForeground(0, DIM if on else SOFT)
        else:
            font.setBold(on)
            key = item.data(0, Qt.UserRole)[1]
            stands = self.standing(key, {key} if on else (), self.saved("quests_done"))
            past = stands == DONE
            font.setStrikeOut(past)
            item.setForeground(0, GOLD if on else DIM if past else QBrush())
            item.setHidden(stands not in SHOW[self.show_only.currentData()][1])
        item.setFont(0, font)

    def count(self):
        if self.book:
            here, mine, done = self.here(), self.active(), set(self.saved("quests_done"))
            stands = [self.standing(q.id, mine, done) for q in here]
            self.title.setText(
                f"<span style='font-size: 17px'><b>{'Quests on ' + self.place if self.place else 'All quests'}"
                f"</b></span><br>You have {stands.count(MINE)} of {len(here)}, "
                f"{stands.count(DONE)} completed, {stands.count(NEW)} not started"
                + ("<br>Could not update, using saved quests" if self.book.failed else "")
                + ("<br>Could not add the quests that only the wiki has" if self.book.wiki_failed else ""))

    def ticked(self, item, col):
        what, key = item.data(0, Qt.UserRole) or (None, None)
        if col or not key:
            return
        saved = self.saved(what)
        if item.checkState(0) == Qt.Checked:
            if key not in saved:
                saved.append(key)
            if key in self.saved("quests_done"):
                self.saved("quests_done").remove(key)
        elif key in saved:
            saved.remove(key)
        self.tree.blockSignals(True)
        self.style(item)
        self.tree.blockSignals(False)
        self.count()
        self.save()
        self.changed.emit()
        if self.search.text():          # ready to type the next quest over the old search
            QTimer.singleShot(0, self.back_to_search)

    def back_to_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def show_changed(self):
        self.cfg["quests_show"] = self.show_only.currentData()
        self.fill()
        self.save()


def packing(plan):
    """What to bring, with what the exit takes. -> [(text, ids of which one is enough, for what)]"""
    known = {i for _, ids, _ in plan.bring for i in ids}
    return plan.bring + [(text, ids, [f"getting out at {plan.end[0]}"]) for text, ids in (plan.asks.bring if plan.asks and plan.end else ())
                         if not known & set(ids)]


class PlanPanel(QTextBrowser):
    """What to bring and where to go, as text."""
    stop_clicked = Signal(int)
    trip_clicked = Signal(str, str)         # "trip": plan going on to this map, "leg": look at it
    skip_clicked = Signal(str, bool)        # goal id, skip it in this raid or bring it back
    above = "route"                         # the part that the text above the plan belongs to
    brief = False                           # one text for the whole raid: what to bring stands above the route

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.part, self.shown = "", None        # "bring", "route" or "why": only that part. shown: the last plan
        self.unfolded = set()                   # "bring" and "hand_in": the lists that you opened
        self.anchorClicked.connect(self.clicked)

    def show_part(self, part):
        self.part = part
        if self.shown:
            self.show_plan(*self.shown[0], **self.shown[1])
        self.verticalScrollBar().setValue(0)

    def say(self, text):
        """Something else than a plan"""
        self.shown = None
        self.setHtml(text)

    def clicked(self, url):
        if url.scheme() == "https":
            QDesktopServices.openUrl(url)       # the quest's wiki page
        elif url.scheme() in ("trip", "leg"):
            self.trip_clicked.emit(url.scheme(), url.path())
        elif url.scheme() in ("skip", "back"):
            self.skip_clicked.emit(url.path(QUrl.FullyDecoded), url.scheme() == "skip")
        elif url.scheme() == "fold":
            self.unfolded ^= {url.path()}
            self.show_plan(*self.shown[0], **self.shown[1])
        else:
            self.stop_clicked.emit(int(url.fragment()))

    def show_plan(self, plan, owned, started, failed="", above="", below="", note=" in your last screenshot",
                  theirs={}, skip=False):
        """owned: ids of items in the last screenshot. above, below: more text around the plan
        theirs: {goal: names} of steps that only others in the raid need. skip: whether steps can be skipped"""
        self.shown = (plan, owned, started, failed, above, below, note), dict(theirs=theirs, skip=skip)
        part = self.part
        if failed:
            self.setHtml("<b>Could not make a plan</b><br>" + html.escape(failed))
            return
        e = html.escape
        if not above and not (plan.stops or plan.bring or plan.anywhere or plan.hand_in or plan.end):
            self.setHtml("<h3>No quests on this map yet</h3>Press <b>Sync quests</b> at the top, or tick the ones you have under "
                         "<b>Quests</b>. Then your route and what to bring appear here.")
            return
        small = "<span style='color:#a8b2bb'>{}</span>".format

        def quest(name):
            if name == "Loot":                  # what lies there says enough
                return ""
            link = plan.links.get(name, "")
            return f"<a style='color:#5eb3ff;text-decoration:none' href='{e(link)}'>{e(name)}</a>" \
                if link.startswith("https://") else small(e(name))
        who = lambda goal: f" <span style='color:#5eb3ff'>for {e(', '.join(theirs[goal]))}</span>" if goal in theirs else ""
        out = []
        if part == "why":
            plan = Plan()
        fold = lambda key, more="Show": f"&nbsp; <a style='color:#5eb3ff' href='fold:{key}'>{'Hide' if key in self.unfolded else more}</a>"
        bring, ask = packing(plan), plan.asks
        no = f", <span style='color:#f5c542'>no {e(ask.leave)}</span> {small('to get out')}" if ask and ask.leave else ""
        if self.brief and bring:
            if "bring" in self.unfolded:
                out.append("<h3>Bring</h3>")
            elif skip:                          # in a raid it is too late for that
                out.append(f"<p style='margin:6px 0'>{small(f'Things to bring: {len(bring)}')} {fold('bring')}</p>")
            else:
                out.append("<h3>Bring</h3><p style='margin:3px 0'>" + ", ".join(
                    f"<span style='color:#70d67a'>✓ {e(text)}</span>" if owned & set(ids) else e(text) for text, ids, _ in bring)
                    + no
                    + f" {fold('bring', 'Details')}</p>")
        if part == "bring" and not bring:
            out.append("<p style='margin:3px 0'>Nothing special. Your normal gear is enough.</p>" if not no else f"<p style='margin:3px 0'>{no[2:]}</p>")
        if bring and (part in ("", "bring") or self.brief and "bring" in self.unfolded):
            out += [] if part else ["<h3>Bring</h3>"]
            for text, ids, quests in bring:
                have = bool(owned & set(ids))
                out.append(f"<p style='margin:3px 0'>{'<b style=color:#70d67a>✓</b>' if have else '•'} "
                           f"<b>{e(text)}</b>{small(note) if have else ''}"
                           f"<br>{small('for ')}{', '.join(map(quest, quests))}</p>")
            out += [f"<p style='margin:3px 0'>• {no[2:]}</p>"] * bool(no)
            out += [f"<p style='margin:3px 0'>{fold('bring')}</p>"] if self.brief else []
        if part == "bring":                     # the rest is about the way
            plan = Plan()
        if plan.stops:
            out += ["<h3>Route</h3>"] if self.brief or not part else []
            for n, s in enumerate(plan.stops, 1):
                lines = "<br>".join(f"{e(text)}{f' <b>[{e(floor)}]</b>' if floor else ''} {quest(q)}{who(goal)}"
                                    for q, text, floor, goal in s.tasks)
                if n in plan.legs:
                    out.append(f"<p style='margin:3px 0'>{way_text(plan.legs[n])}</p>")
                out.append(f"<table cellspacing=0 cellpadding=3><tr><td valign=top><a href='#{n}' style='"
                           f"color:#f5c542;text-decoration:none;font-weight:bold;font-size:15px'>{n}</a></td>"
                           f"<td>{lines}</td></tr></table>")
        if plan.end and len(plan.stops) + 1 in plan.legs:
            out.append(f"<p style='margin:3px 0'>{way_text(plan.legs[len(plan.stops) + 1])}</p>")
        if plan.end:
            out.append(f"<p style='margin:6px 0'>Exit: <b style='color:#70d67a'>{e(plan.end[0])}</b>" + (
                f"<br><span style='color:#f5c542'>{e(ask.text())}</span>" if ask and ask.text() else "") + "</p>")
        if plan.stops:
            out.append("<p style='margin:3px 0'>" + small(f"About {round(plan.length, -1):,.0f} m on foot. " + (
                "Check in the raid that this exit is open for you." if started or not self.brief else
                "Click your spawn on the map to start there, or an exit to end there.")) + "</p>")
        for title, rows in (("Anywhere on the map", plan.anywhere), ("Items to hand in", plan.hand_in)):
            if rows and rows is plan.hand_in and "hand_in" not in self.unfolded:       # often a long list, and not for in the raid
                out.append(f"<p style='margin:12px 0 3px 0'>{small(f'{title}: {len(rows)}')} {fold('hand_in')}</p>")
            elif rows:
                out.append(f"<h3>{title}</h3>" + (f"<p style='margin:3px 0'>{fold('hand_in')}</p>" if rows is plan.hand_in else "") + "".join(
                    f"<p style='margin:3px 0'>• {e(text)} {quest(q)}" + "".join(
                        who(goal) + (f" &nbsp;<a style='color:#5eb3ff' href='skip:{quote(goal, safe='')}'>Skip</a>" if skip else "")
                        for goal in goal) + "</p>" for q, text, *goal in rows))
        at = self.verticalScrollBar().value()
        if part:
            above, below = above if part == self.above else "", "" if part == "bring" else below
        self.setHtml(above + "".join(out) + below)
        self.verticalScrollBar().setValue(at)
