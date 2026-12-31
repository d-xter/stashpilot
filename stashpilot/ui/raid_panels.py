"""Playing a raid: which quests to do this time, the step card on the map, and what was done after it.

Nothing here looks at the game: the clock starts when you press the button.
"""
import html

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QMenu,
                               QScrollArea, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.debrief import IDLE, OPEN, READY, REST
from .motion import Button, Check, Parts, enliven, slide_in, tool
from .theme import BLUE, DIM, GOLD, GREEN, SOFT, look


GEAR = "Needs its own weapon or armor: pick one"
ANY = "On any map"


def tree(*headers):
    t = QTreeWidget()
    t.setHeaderLabels(headers)
    t.setIndentation(16)
    t.header().setStretchLastSection(False)
    t.header().setSectionResizeMode(0, QHeaderView.Stretch)
    return t


class RaidList(QWidget):
    """Your quests for the opened map; untick the ones you are not doing this raid."""
    changed = Signal(list)              # ids that are switched off
    wanted = Signal(str)                # quest to show on the map
    died = Signal(str, bool)            # id of a player in your group, dead or alive again
    boost = Signal(str, bool)           # id of a player in your group, to boost or not any more

    def __init__(self):
        super().__init__()
        self.title = QLabel(wordWrap=True)
        self.tree = tree("Quest")
        self.tree.header().hide()
        self.tree.setToolTip("Double-click a quest to see it on the map")
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.group = Button()
        look(self.group, "menu")
        self.group.setToolTip("Boost players: only their quests are shown, for everyone in the group.\n"
                              "Mark who died: they are left out of the quest progress until their next raid")
        self.group.setMenu(QMenu(self.group))
        self.group.hide()
        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.group, 0, Qt.AlignTop)
        box.addLayout(top)
        box.addWidget(self.tree, 1)
        self.place, self.folded, self.theirs = None, {}, {}
        self.gear, self.boosted, self.note = {}, (), ""        # quests that need their own weapon or clothes | what just changed
        self.tree.itemChanged.connect(self.ticked)
        self.tree.itemDoubleClicked.connect(lambda i, _: i.data(0, Qt.UserRole) and self.wanted.emit(i.data(0, Qt.UserRole)))
        self.tree.itemCollapsed.connect(lambda i: self.folded.__setitem__(i.data(0, Qt.UserRole + 1), True))
        self.tree.itemExpanded.connect(lambda i: self.folded.__setitem__(i.data(0, Qt.UserRole + 1), False))
        self.tree.setProperty("doubles", True)

    def fill(self, place, quests, off, to="", friends=lambda quest: [], theirs={}, gear={}, boosted=()):
        """to: map you go on to by transit. friends: gives the names of those in your group who have a quest too.
        theirs: {quest id: names} of the quests that only the others in this raid have
        gear: {quest id: what it makes you take along}, for the quests of which you can do one at a time
        boosted: names of the players whose quests are the only ones here"""
        self.theirs, self.gear, self.boosted = theirs, gear, boosted
        if place != self.place:
            self.note = ""
        quests = sorted(quests, key=lambda q: (not any(g.raw.get("zones") or g.raw.get("possibleLocations") for g in q.goals), q.name.lower()))
        special, quests = [q for q in quests if q.id in gear], [q for q in quests if q.id not in gear]
        self.place = place
        at = self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.clear()
        for name, part in ((GEAR, special), (f"On {place}", [q for q in quests if place in q.maps]),
                           (f"Then on {to}", [q for q in quests if place not in q.maps and to in q.maps]),
                           (ANY, [q for q in quests if place not in q.maps and to not in q.maps])):
            if not part:
                continue
            group = QTreeWidgetItem(self.tree, [name])
            group.setData(0, Qt.UserRole + 1, name[:6])
            group.setData(0, Qt.UserRole + 2, name)
            if name != GEAR:
                group.setFlags(group.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
            else:
                group.setFirstColumnSpanned(True)
                group.setToolTip(0, "You can only take the weapon or armor of one of these. Ticking one switches the others off.")
            font = group.font(0)
            font.setBold(True)
            group.setFont(0, font)
            for q in part:
                also = friends(q)
                item = QTreeWidgetItem(group, [q.name + (f"  · for {', '.join(theirs[q.id])}" if q.id in theirs else
                                                         f"  · with {', '.join(also)}" if also else "")])
                if q.id in gear:
                    item.setText(0, f"{item.text(0)}  · {gear[q.id]}")
                item.setData(0, Qt.UserRole, q.id)
                item.setCheckState(0, Qt.Unchecked if q.id in off else Qt.Checked)
                item.setToolTip(0, (f"To do for {' and '.join(theirs[q.id])}.\n" if boosted and q.id in theirs else
                                    f"You do not have this quest, {' and '.join(theirs[q.id])} does. Everyone in the raid sees the same.\n"
                                    if q.id in theirs else f"Also in your group: {', '.join(also)}\n" if also else "") + "\n".join([f"From {q.trader}", *("• " + g.text for g in q.goals)]))
            group.setExpanded(not self.folded.get(name[:6], name == ANY))
        self.color()
        self.tree.blockSignals(False)
        self.tree.verticalScrollBar().setValue(at)

    def set_players(self, players, boosted=()):
        """players: [(id, name, dead)] of your group, you first. Empty without one. boosted: ids"""
        self.group.setVisible(len(players) > 1)
        dead = sum(d for _, _, d in players)
        self.group.setText(f"Group: {dead} dead" if dead else "Group")
        menu = self.group.menu()
        menu.clear()
        for who, name, _ in players:
            on = who in boosted
            menu.addAction(("Stop boosting " if on else "Boost ") + ("me" if name == "You" else name.replace("&", "&&")),
                           lambda who=who, on=on: self.boost.emit(who, not on))
        menu.addSeparator()
        for who, name, gone in players:
            text = ("I am" if name == "You" else name.replace("&", "&&") + " is") + (" alive again" if gone else " dead")
            menu.addAction(text, lambda who=who, gone=gone: self.died.emit(who, not gone))

    def items(self):
        for n in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(n)
            yield from (group.child(k) for k in range(group.childCount()))

    def color(self):
        on = total = 0
        for i in self.items():
            total += 1
            on += i.checkState(0) == Qt.Checked
            i.setForeground(0, DIM if i.checkState(0) != Qt.Checked else BLUE if i.data(0, Qt.UserRole) in self.theirs else GOLD)
        for n in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(n)
            parts = [group.child(k).checkState(0) == Qt.Checked for k in range(group.childCount())]
            group.setText(0, f"{group.data(0, Qt.UserRole + 2)}   {sum(parts)} of {len(parts)}")
        self.title.setText("" + (
            f"Boosting {html.escape(' and '.join(self.boosted))}: {on} of {total} quests are on. Untick what you do not want to see."
            if self.boosted and total else f"Boosting {html.escape(' and '.join(self.boosted))}: no quests on this map." if self.boosted else
            f"{on} of {total} quests are on. The {len(self.theirs)} in blue are from your group. Untick what you do not want to see."
            if self.theirs else f"{on} of your {total} quests are on. Untick the ones you are not doing now." if total else
            "You have no quests here yet. Press “Add quests” to tick the ones you have.")
            + (f"<br><span style='color:#f5c542'>{html.escape(self.note)}</span>" if self.note else ""))

    def ticked(self, item, col):
        if col or not item.data(0, Qt.UserRole):
            return                      # a heading: its quests report themselves
        self.tree.blockSignals(True)
        self.note = ""
        if item.checkState(0) == Qt.Checked and item.data(0, Qt.UserRole) in self.gear:
            others = [i for i in self.items() if i is not item and i.data(0, Qt.UserRole) in self.gear and i.checkState(0) == Qt.Checked]
            for i in others:
                i.setCheckState(0, Qt.Unchecked)
            if others:
                self.note = "One quest with its own weapon or armor at a time, so the other one is off now."
        self.color()
        self.tree.blockSignals(False)
        self.changed.emit([i.data(0, Qt.UserRole) for i in self.items() if i.checkState(0) != Qt.Checked])


def way_text(doors):
    """The ways in and out of a bunker before a step, "" without any"""
    return "<br>".join(f"<span style='color:#5eb3ff'><b>{'↓ Go down' if down else '↑ Go up'}:</b> {html.escape(name)}</span>"
                       for name, _, down in doors)


class StepCard(QFrame):
    """What to do at one stop, with arrows to the one before and after it."""
    moved = Signal(int)                 # -1 or 1
    done = Signal(str, bool)            # goal id, finished
    closed = Signal()
    everyone = Signal(str)              # goal id, finished by your whole group
    skipped = Signal(str)               # goal id, not in this raid

    def __init__(self, parent):
        super().__init__(parent)
        look(self, "float")
        self.setStyleSheet("QLabel, QCheckBox {font-size: 14px} #tasks {background: transparent}")
        self.back, self.next = tool("back", "Step before (left arrow key)"), tool("onward", "Next step (right arrow key)")
        self.title = QLabel(alignment=Qt.AlignCenter)
        close = tool("close", "Close")
        top = QHBoxLayout()
        for w, stretch in ((self.back, 0), (self.title, 1), (self.next, 0), (close, 0)):
            w.setFocusPolicy(Qt.NoFocus)        # the arrow keys stay with the map
            top.addWidget(w, stretch)
        self.area = QScrollArea(widgetResizable=True)
        self.area.setFocusPolicy(Qt.NoFocus)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        box = QVBoxLayout(self)
        box.addLayout(top)
        box.addWidget(self.area)
        self.back.clicked.connect(lambda: self.moved.emit(-1))
        self.next.clicked.connect(lambda: self.moved.emit(1))
        close.clicked.connect(self.closed)
        self.hide()

    def show_stop(self, n, count, tasks, finished, links, waiting=lambda goal: [], given=lambda goal: False,
                  doors=(), theirs={}, skip=False):
        """waiting: names of friends who still have to do a step. given: whether you marked it for everyone
        doors: ways in and out of a bunker on the way there. theirs: {goal: names} of steps that only others need.
        skip: whether steps can be skipped"""
        self.title.setText(f"<b style='font-size:16px;color:#f5c542'>Step {n}</b> of {count}")
        self.back.setEnabled(n > 1)
        self.next.setEnabled(n < count)
        inside = QWidget(objectName="tasks")
        rows = QVBoxLayout(inside)
        rows.setContentsMargins(4, 0, 4, 0)
        if doors:
            rows.addWidget(QLabel(way_text(doors), wordWrap=True))
        for quest, text, floor, goal in tasks:
            e, link = html.escape, links.get(quest, "")
            name = f"<a href='{e(link)}' style='color:#5eb3ff;text-decoration:none'>{e(quest)}</a>" if link else e(quest)
            who = f" <span style='color:#5eb3ff'>· for {e(', '.join(theirs[goal]))}</span>" if goal in theirs else ""
            label = QLabel(f"<b>{name}</b>{who}{f' &nbsp;[{e(floor)}]' if floor else ''}<br>{e(text)}",
                           wordWrap=True, openExternalLinks=True)
            tick = Check("Done", checked=goal in finished)
            tick.setFocusPolicy(Qt.NoFocus)
            tick.toggled.connect(lambda on, goal=goal: self.done.emit(goal, on))
            row = QHBoxLayout()
            row.addWidget(label, 1)
            side = QVBoxLayout()
            side.addWidget(tick, 0, Qt.AlignRight)
            if skip and goal not in finished:
                no = Button("Skip")
                no.setFocusPolicy(Qt.NoFocus)
                no.setToolTip("Leaves this step out of this raid only. It is not marked as done, and you can bring it back "
                              "at the end of the plan.")
                no.clicked.connect(lambda _=False, goal=goal: self.skipped.emit(goal))
                side.addWidget(no)
            names = waiting(goal)
            if names or given(goal):
                both = Button("Marked for everyone" if given(goal) else "Done for everyone", enabled=not given(goal))
                both.setFocusPolicy(Qt.NoFocus)
                both.setToolTip("Marked for your group. Untick “Done” to take it back for everyone." if given(goal) else
                                f"Also marks this step as done for {', '.join(names)}")
                both.clicked.connect(lambda _=False, goal=goal: self.everyone.emit(goal))
                side.addWidget(both)
            side.addStretch()
            row.addLayout(side)
            rows.addLayout(row)
        rows.addStretch()
        self.area.setWidget(inside)
        self.inside, new = inside, self.isHidden()
        self.show()
        self.place()
        if new:
            slide_in(self, QPoint(0, self.height() + 14))

    def place(self):
        """Bottom middle of the map, as high as its text needs."""
        if self.isHidden():
            return
        room = self.parentWidget().size()
        self.setFixedWidth(min(560, room.width() - 30))
        need = self.inside.heightForWidth(self.width() - 40) if self.inside.hasHeightForWidth() \
            else self.inside.sizeHint().height()
        self.area.setFixedHeight(max(40, min(need + 6, room.height() // 3)))
        self.adjustSize()
        self.move((room.width() - self.width()) // 2, room.height() - self.height() - 14)
        self.raise_()


class LeaveDialog(QDialog):
    """After a raid: the quests you can hand in are ticked already, you only add what the app could not know."""
    GROUPS = ((READY, "Ready to hand in", "All steps are done. Untick the ones you do not hand in yet."),
              (OPEN, "Not finished yet: tick what you did", "What you marked in the raid is ticked already."),
              (IDLE, "Nothing marked in this raid", "Open this if you did a step without marking it."),
              (REST, "My other quests", "Quests that can be done anywhere, are on other maps, or were switched off."))

    def __init__(self, parent, place, clock, debrief, unlocks):
        """debrief: core.debrief.Debrief. unlocks: completed ids -> ([(quest, sure, note)], [failed quests])"""
        super().__init__(parent)
        self.setWindowTitle("Leave raid")
        self.resize(680, 780)
        self.debrief, self.unlocks, self.choice = debrief, unlocks, {}      # choice: what you ticked yourself in the lower list
        box = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel(f"<span style='font-size:18px'><b>{html.escape(place)}</b></span> &nbsp;{clock}"), 1)
        self.fate = Parts({"out": "I got out", "died": "I died"})
        self.fate.choose("died" if debrief.died else "out")
        self.fate.setToolTip("Dead: quest items that you found in this raid are lost, and “survive and extract” does not count")
        self.fate.picked.connect(self.set_fate)
        top.addWidget(self.fate)
        box.addLayout(top)
        self.hint = look(QLabel(wordWrap=True), "soft")
        box.addWidget(self.hint)
        self.list = tree("Quest", "Trader")
        self.list.setColumnWidth(1, 100)
        self.list.setWordWrap(True)
        box.addWidget(self.list, 3)
        self.info = QLabel(wordWrap=True)
        box.addWidget(self.info)
        self.new = tree("New quests to add to your list", "Trader", "Note")
        self.new.header().setSectionResizeMode(0, QHeaderView.Interactive)
        self.new.header().setStretchLastSection(True)
        self.new.setColumnWidth(0, 290)
        self.new.setColumnWidth(1, 90)
        self.new.setRootIsDecorated(False)
        box.addWidget(self.new)
        row = QHBoxLayout()
        cancel, ok = Button("Back to raid"), Button("Save and leave raid")
        look(ok, "main")
        ok.setDefault(True)
        sync = Button("Leave raid and sync quests")
        sync.setToolTip("Keeps the steps you ticked, and takes the completed and new quests from the game's log files.\n"
                        "First hand your quests in at the traders: the game only writes them down then.")
        self.to_sync = False
        sync.clicked.connect(self.leave_and_sync)
        row.addWidget(cancel)
        row.addStretch()
        row.addWidget(sync)
        row.addWidget(ok)
        box.addLayout(row)
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        self.list.itemChanged.connect(self.ticked)
        self.new.itemChanged.connect(lambda i: self.choice.__setitem__(
            i.data(0, Qt.UserRole).id, i.checkState(0) == Qt.Checked))
        self.fill()
        enliven(self)

    def leave_and_sync(self):
        self.to_sync = True
        self.accept()

    def set_fate(self, fate):
        self.debrief.set_died(fate == "died")
        self.fill()

    def fill(self):
        d = self.debrief
        parts = {key: [] for key, *_ in self.GROUPS}
        for q in d.quests:
            parts[d.group(q)].append(q)
        parts[READY].sort(key=lambda q: q.trader)       # you hand them in trader by trader
        parts[OPEN].sort(key=lambda q: not d.marked & {g.id for g in q.goals})
        self.list.blockSignals(True)
        self.list.clear()
        for key, title, tip in self.GROUPS:
            if not parts[key]:
                continue
            group = QTreeWidgetItem(self.list, [f"{title} ({len(parts[key])})"])
            group.setFirstColumnSpanned(True)
            group.setToolTip(0, tip)
            font = group.font(0)
            font.setBold(True)
            group.setFont(0, font)
            for q in parts[key]:
                self.add_quest(group, q, key)
            group.setExpanded(key in (READY, OPEN))
        self.show_ticks()
        self.list.blockSignals(False)
        self.update_new()

    def add_quest(self, group, q, key):
        d = self.debrief
        item = QTreeWidgetItem(group, [q.name, q.trader])
        item.setData(0, Qt.UserRole, q)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        steps, more = d.steps(q, everywhere=key == REST)
        for g in steps:
            line = QTreeWidgetItem(item, [g.text + (", and hand it over" if d.hand_overs(q, g) else "")])
            line.setData(0, Qt.UserRole + 1, g)
            line.setFlags(line.flags() | Qt.ItemIsUserCheckable)
            line.setToolTip(0, g.text)
            line.setFirstColumnSpanned(True)
        if more and key != READY:
            line = QTreeWidgetItem(item, [f"{more} more step{'s' * (more != 1)} on other maps"])
            line.setForeground(0, DIM)
            line.setFirstColumnSpanned(True)
        item.setExpanded(key in (OPEN, IDLE))           # in the closed group too: then one click shows everything

    def show_ticks(self):
        d = self.debrief
        for item in self.quest_items():
            q = item.data(0, Qt.UserRole)
            over = q.id in d.handed
            item.setCheckState(0, Qt.Checked if over else Qt.Unchecked)
            item.setForeground(0, GREEN if over else GOLD)
            item.setToolTip(0, "\n".join(("✓ " if g.id in d.done else "• ") + g.text for g in q.goals))
            for n in range(item.childCount()):
                line = item.child(n)
                if g := line.data(0, Qt.UserRole + 1):
                    line.setCheckState(0, Qt.Checked if g.id in d.done else Qt.Unchecked)
                    line.setForeground(0, DIM if g.id in d.done else SOFT)
        lost = len(d.lost)
        self.hint.setText(
            (f"You lost {'a quest item' if lost == 1 else f'{lost} quest items'} from this raid, so finding "
             f"{'it' if lost == 1 else 'them'} is open again. " if lost else "")
            + ("Handing over what you found is ticked for you." if d.died else
               "Handing over what you found, and getting out alive, are ticked for you.")
            + " Tick a quest to finish all of it at once.")

    def quest_items(self):
        for n in range(self.list.topLevelItemCount()):
            group = self.list.topLevelItem(n)
            yield from (group.child(k) for k in range(group.childCount()))

    def ticked(self, item, col):
        on = item.checkState(0) == Qt.Checked
        if col:
            return
        if goal := item.data(0, Qt.UserRole + 1):
            self.debrief.tick_step(item.parent().data(0, Qt.UserRole), goal, on)
        elif quest := item.data(0, Qt.UserRole):
            self.debrief.tick_quest(quest, on)
        else:
            return
        self.list.blockSignals(True)
        self.show_ticks()                   # a step can finish others, and the quest
        self.list.blockSignals(False)
        self.update_new()

    def update_new(self):
        found, failed = self.unlocks(self.completed())
        self.new.blockSignals(True)
        self.new.clear()
        for q, sure, note in found:
            item = QTreeWidgetItem(self.new, [q.name, q.trader, note])
            item.setData(0, Qt.UserRole, q)
            item.setCheckState(0, Qt.Checked if self.choice.get(q.id, sure) else Qt.Unchecked)
            item.setToolTip(0, ", ".join(q.maps) or "Any map")
            item.setToolTip(2, note)
        self.new.blockSignals(False)
        self.new.setVisible(bool(found))
        self.new.setFixedHeight(40 + 25 * min(6, len(found)))      # the room is for the list above
        n = len(self.completed())
        self.failed = [q.id for q in failed]
        self.info.setText((f"<b>{n} quest{'s' * (n != 1)} to hand in.</b> " if n else "<b>No quest to hand in.</b> Your steps are saved.") + (
            "These open up then. Untick any you do not have in the game." if found else
            "No new quests that the app knows of." if n else "") + (
            "<br>Failed by this, taken off your list: " + html.escape(", ".join(q.name for q in failed)) if failed else ""))

    def completed(self):
        return [q.id for q in self.debrief.quests if q.id in self.debrief.handed]

    def step_states(self):
        """-> {goal id: finished}"""
        return self.debrief.states()

    def added(self):
        return [self.new.topLevelItem(n).data(0, Qt.UserRole).id for n in range(self.new.topLevelItemCount())
                if self.new.topLevelItem(n).checkState(0) == Qt.Checked]
