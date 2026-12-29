"""Hideout: say what you have built, and see what the rest of your hideout and your quests still need."""
import html
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QScrollArea, QTableWidget, QVBoxLayout, QWidget)

from ..core import needs, scan
from ..core.guide import MONEY, ROUBLES
from .flips_page import AMBER, GRAY, GREEN, Cell
from .quest_sync import SyncButton
from .theme import icon

HEADERS = ["Item", "Needed", "In last scan", "Found in raid", "Flea price each", "Needed for"]
WIDTHS = (290, 70, 95, 100, 115)
SHOW = {"Hideout and quests": (needs.HIDEOUT, needs.QUEST), "Only hideout": (needs.HIDEOUT,), "Only quests": (needs.QUEST,)}
SEASONAL = {"christmas-tree"}       # only stands there in winter: not counted until you want it
LEVEL = ("QPushButton {background: #232421; color: #92907f; border: 1px solid #45463f; padding: 4px 0; min-width: 27px}"
         " QPushButton:hover {border-color: #f2b91e; color: #f0ede0}"
         " QPushButton:checked {background: #f2b91e; color: black; font-weight: bold; border-color: #f2b91e}")


class StationRow(QFrame):
    """One station: a button for each level, and whether you want to build the rest."""
    picked = Signal(str, int)           # station, level
    wanted = Signal(str, bool)

    def __init__(self, station):
        super().__init__(objectName="station")
        self.station = station
        self.name = QLabel()
        self.want = QCheckBox()
        self.want.setToolTip("Off: do not count what this station still needs")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 8, 3)
        row.setSpacing(3)
        row.addWidget(self.want)
        row.addWidget(self.name, 1)
        self.group = QButtonGroup(self)
        for n in range(station.top + 1):
            b = QPushButton(str(n), checkable=True)
            b.setStyleSheet(LEVEL)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b, n)
            row.addWidget(b)
        self.group.idClicked.connect(lambda n: self.picked.emit(station.id, n))
        self.want.clicked.connect(lambda on: self.wanted.emit(station.id, on))

    def show_level(self, level, want, tips, given=0):
        """tips: what each level takes, as text. given: the level that came with your edition"""
        level = min(level, self.station.top)
        self.group.button(level).setChecked(True)
        full = level == self.station.top
        self.want.setChecked(want and not full)
        self.want.setEnabled(not full)
        color = "#6ed278" if full else "#e4e1d4" if want else "#777"
        self.name.setText(f"<span style='color:{color}'>{html.escape(self.station.name)}{'  ✓' if full else ''}</span>")
        for n, tip in enumerate(tips, 1):
            self.group.button(n).setToolTip(tip if n > given else "Comes with your edition of the game")
        for n in range(self.station.top + 1):
            self.group.button(n).setVisible(n >= given)


class HideoutPage(QWidget):
    changed = Signal()                  # what you need is different now
    got = Signal(str, object, str)      # mode, Hideout, error

    def __init__(self, status, cfg, save, quests, scanned):
        """quests: the QuestPanel that knows your progress. scanned: gives {item id: how many} of the last screenshot"""
        super().__init__()
        self.status, self.cfg, self.save, self.quests, self.scanned = status, cfg, save, quests, scanned
        self.mode, self.hideout, self.market, self.rows = None, None, None, {}
        self.title = QLabel(wordWrap=True)
        self.none = QPushButton("I have not built anything yet")
        self.none.clicked.connect(lambda: self.set_levels({}))
        self.list = QVBoxLayout()
        self.list.setSpacing(3)
        self.list.setContentsMargins(0, 0, 6, 0)
        inner = QWidget()
        inner.setLayout(self.list)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(inner)
        left = QWidget()
        left.setFixedWidth(430)
        side = QVBoxLayout(left)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.title)
        side.addWidget(self.none)
        side.addWidget(scroll, 1)

        self.kind = QComboBox()
        self.kind.addItems(SHOW)
        self.soon = QCheckBox("Only for the next level and the quests I have now")
        self.search = QLineEdit(placeholderText="Search an item, station or quest…", clearButtonEnabled=True)
        self.search.setMaximumWidth(280)
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        bar = QHBoxLayout()
        bar.addWidget(self.kind)
        bar.addWidget(self.soon)
        bar.addStretch()
        bar.addWidget(SyncButton(quests))
        bar.addWidget(self.search)
        self.info = QLabel(wordWrap=True)
        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        for n, width in enumerate(WIDTHS):
            self.table.setColumnWidth(n, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setToolTip("Double-click an item to copy its name. Click a heading to sort.")
        right = QVBoxLayout()
        right.addLayout(bar)
        right.addWidget(self.info)
        right.addWidget(self.table, 1)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        box.addWidget(left)
        box.addLayout(right, 1)
        self.kind.currentIndexChanged.connect(self.fill)
        self.soon.toggled.connect(self.fill)
        self.search.textChanged.connect(self.filter)
        self.table.cellDoubleClicked.connect(self.copy)
        self.got.connect(self.on_got)

    # ---- data
    def load(self, mode):
        """Also used by the stash views, which only want to know what is needed."""
        if self.mode == mode:
            return
        self.mode, self.hideout = mode, None
        self.title.setText("<b>Loading hideout…</b>")
        self.none.hide()

        def work():
            try:
                self.got.emit(mode, needs.Hideout(mode), "")
            except Exception as e:
                self.got.emit(mode, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_got(self, mode, hideout, error):
        if mode != self.mode:           # switched meanwhile
            return
        if hideout is None:
            self.mode = None            # try again next time
            self.title.setText("<b>Could not load the hideout</b><br>" + html.escape(error))
            return
        self.hideout = hideout
        for row in self.rows.values():
            self.list.removeWidget(row)
            row.deleteLater()
        self.rows = {}
        while self.list.count():
            self.list.takeAt(0)
        for s in sorted(hideout.stations.values(), key=lambda s: s.name):
            row = self.rows[s.id] = StationRow(s)
            row.picked.connect(self.pick)
            row.wanted.connect(self.want)
            self.list.addWidget(row)
        self.list.addStretch()
        self.show_levels()
        self.changed.emit()

    def given(self):
        """What came with your edition of the game. -> {station id: level}"""
        return self.hideout.given(self.cfg["edition"]) if self.hideout else {}

    def levels(self):
        """{station id: level}, or None as long as you did not say anything"""
        mine = self.cfg["hideout"].get(self.mode)
        return None if mine is None else mine | {i: max(n, mine.get(i, 0)) for i, n in self.given().items()}

    def edition_changed(self):
        self.show_levels()
        self.changed.emit()

    def skipped(self):
        saved = self.cfg["hideout_skip"].get(self.mode)
        return saved if saved is not None else [
            s.id for s in self.hideout.stations.values() if s.slug in SEASONAL] if self.hideout else []

    def set_levels(self, levels):
        # without what your edition gives, so that you can still change the edition
        old, given = self.cfg["hideout"].get(self.mode) or {}, self.given()
        self.cfg["hideout"][self.mode] = {i: n for i, n in levels.items() if n > given.get(i, 0) or old.get(i) == n}
        self.save()
        self.show_levels()
        self.changed.emit()

    def pick(self, station, level):
        old = self.levels() or self.given()
        new = self.hideout.raised(old, station, level, self.given())
        also = [f"{self.hideout.stations[i].name} {n}" for i, n in new.items() if i != station and n != old.get(i, 0)]
        self.set_levels(new)
        self.status(f"{self.hideout.stations[station].name}: level {level}." + (
            f" It cannot be built without {', '.join(also)}, so that is set too." if also else ""))

    def want(self, station, on):
        skip = [i for i in self.skipped() if i != station] + ([] if on else [station])
        self.cfg["hideout_skip"][self.mode] = skip
        self.set_levels(self.levels() or {})

    def uses(self):
        """-> [Use] of everything that is known to be needed"""
        out, q = [], self.quests
        if self.hideout and self.levels() is not None:
            out += self.hideout.uses(self.levels(), self.skipped())
        if q.book and q.mode == self.mode and (q.saved("quests_active") or q.saved("quests_done")):
            out += needs.quest_uses(q.book, q.active(), set(q.saved("quests_done")), set(q.saved("quests_steps")))
        return out

    def needed(self, mode):
        """What the scanner marks. -> {item id: [Use]}"""
        if mode != self.mode:
            return {}
        kinds = [k for k in (needs.HIDEOUT, needs.QUEST) if self.cfg["mark_" + k]]
        return needs.by_item([u for u in self.uses() if u.kind in kinds])

    # ---- what you see
    def show_levels(self):
        if not self.hideout:
            return
        levels, skip, given = self.levels(), self.skipped(), self.given()
        self.none.setVisible(levels is None)
        built = sum(min((levels or given).get(s.id, 0), s.top) for s in self.hideout.stations.values())
        self.title.setText(
            "<span style='font-size: 17px'><b>Your hideout</b></span><br>" + (
                "Click the level that each station has now. Until then nothing is marked as needed for it."
                if levels is None else f"{built} of {sum(s.top for s in self.hideout.stations.values())} levels built. "
                "Click the level that each station has now.")
            + ("<br>Could not update, using saved data" if self.hideout.failed else ""))
        for s in self.hideout.stations.values():
            tips = []
            for n in range(s.top):
                lines = [f"{count:,}× {self.name([i])}{' (found in raid)' if fir else ''}" for i, count, fir in s.levels[n]]
                lines += [f"{self.hideout.stations[i].name} level {k}" for i, k in s.before[n] if i in self.hideout.stations]
                tips.append(f"{s.name} level {n + 1}\n" + "\n".join(lines + s.others[n]))
            self.rows[s.id].show_level((levels or given).get(s.id, 0), s.id not in skip, tips, given.get(s.id, 0))
        self.fill()

    def name(self, ids):
        book = self.quests.book
        if book:
            return book.any_of(ids)
        items = {i.id: i.name for i in self.market.items} if self.market else {}
        return " or ".join(items.get(i, "…") for i in ids[:3])

    def show_market(self, market):
        self.market = market
        self.show_levels()

    def fill(self):
        if not self.hideout:
            return
        kinds, soon = SHOW[self.kind.currentText()], self.soon.isChecked()
        uses = [u for u in self.uses() if u.kind in kinds and (u.soon or not soon)]
        money = sum(u.count for u in uses if u.ids == [ROUBLES])
        rows = {}
        for u in uses:
            if not set(u.ids) & MONEY:
                rows.setdefault(frozenset(u.ids), []).append(u)
        prices = {i.id: i.flea for i in self.market.items if i.flea} if self.market else {}
        have, cost = self.scanned(), 0
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(rows))
        for n, (ids, group) in enumerate(sorted(rows.items(), key=lambda r: (not any(u.soon for u in r[1]), -len(r[1])))):
            count, fir = sum(u.count for u in group), sum(u.count for u in group if u.fir)
            seen = sum(have.get(i, 0) for i in ids)
            price = min((prices[i] for i in ids if i in prices), default=None)
            cost += (price or 0) * (count - fir)
            name = self.name(group[0].ids)
            used = needs.summary(sorted(group, key=lambda u: not u.soon))
            cells = [(name, name.lower()), (f"{count:,}", count), (f"{seen:,}" if seen else "", seen),
                     ("all" if fir == count else f"{fir:,}" if fir else "", fir / count),
                     (f"{price:,}" if price else "", price or 0), (used, used.lower())]
            for col, (text, value) in enumerate(cells):
                c = Cell(text, value)
                c.setToolTip("<qt>" + "<br>".join(html.escape(needs.summary([u])) + (" <b>now</b>" if u.soon else "")
                                                  for u in group[:30]) + "</qt>" if col else name)
                if 0 < col < 5:
                    c.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 2:
                    c.setForeground(GREEN if seen >= count else AMBER)
                elif col == 5:
                    kinds_here = {u.kind for u in group}
                    c.setForeground(QColor(*scan.NEEDED[kinds_here.pop()]) if len(kinds_here) == 1 else GRAY.lighter(150))
                t.setItem(n, col, c)
        t.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)    # as sorted above until a heading is clicked
        t.setSortingEnabled(True)
        q = self.quests
        hints = []
        if self.levels() is None and needs.HIDEOUT in kinds:
            hints.append("Set your hideout levels on the left to see what it needs.")
        if needs.QUEST in kinds and not (q.mode == self.mode and q.book):
            hints.append("Quests are still loading.")
        elif needs.QUEST in kinds and not (q.saved("quests_active") or q.saved("quests_done")):
            hints.append("Press “Sync quests” to add what your quests need.")
        self.info.setText(
            f"<span style='font-size: 17px'><b>{len(rows)} different item{'s' * (len(rows) != 1)} still needed</b></span>"
            + (f", and {money:,} ₽ for building" if money else "")
            + (f"<br>Buying what does not have to be found in raid costs about {cost:,} ₽ on the flea." if cost else "")
            + "".join(f"<br><span style='color:#e8b846'>{h}</span>" for h in hints))
        self.filter()

    def filter(self):
        words = self.search.text().lower().split()
        for n in range(self.table.rowCount()):
            line = (self.table.item(n, 0).text() + " " + self.table.item(n, 5).text()).lower()
            self.table.setRowHidden(n, not all(w in line for w in words))

    def copy(self, row, _=0):
        name = self.table.item(row, 0).text().split(" or ")[0]
        QApplication.clipboard().setText(name)
        self.status(f"Copied “{name}”. Paste it in the flea search.")
