"""What to show and collect: one switch for each kind of loot, the same on every map. The route can go past it too."""
from PySide6.QtCore import QRectF, QSize, QStringListModel, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (QCompleter, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from ..core import loot
from .motion import WHITE, Button, Check, Hover, Switch, mix
from .theme import BLUE, DIM, EDGE, PANEL, RAISED, SOFT, TEXT, deck, icon, look

ABOUT = {loot.MONEY: "Loose spots where the most expensive things can lie, like a graphics card or a LEDX",
         loot.NEEDED: "The best places for things that your hideout and quests still take. Set your levels in Build, Hideout and sync your quests.",
         loot.DOCS: "Where the documents for the Battlepass can lie. Below you can untick the ones you have enough of.",
         loot.KEYS: "Loose spots where mostly keys lie",
         "bosses": "Where they can appear, with the chance", "mines": "The middle of each minefield. The route goes around them.",
         "snipers": "The middle of each area where a sniper shoots at you", "locks": "Point at one on the map to see its key",
         "cabinet": "Called Drawer on some sites", "cache": "In the ground, and barrels that are buried"}


class Pick(Hover, QPushButton):
    """One kind of loot: its icon, its name, and how many there are."""

    def __init__(self, kind):
        super().__init__(loot.KINDS[kind], checkable=True)
        self.sign, self.count = f"loot_{kind}", 0
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(ABOUT.get(kind, ""))
        self.toggled.connect(lambda on: self.glide("on", on, 160))

    def sizeHint(self):
        return QSize(190, 32)

    minimumSizeHint = sizeHint

    def paintEvent(self, _):
        p, hover, on = QPainter(self), self.at("hover"), self.at("on")
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(mix(mix(EDGE, SOFT, 0.5 * hover), BLUE, max(on, float(self.hasFocus()))), 1))
        p.setBrush(mix(mix(PANEL, RAISED, hover), mix(PANEL, BLUE, 0.25), on))
        p.drawRoundedRect(box, 6, 6)
        icon(self.sign, mix(SOFT, BLUE, on).name()).paint(p, 8, 7, 18, 18)
        p.setFont(self.font())
        p.setPen(mix(TEXT, WHITE, max(hover, on)))
        p.drawText(box.adjusted(33, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.setPen(mix(DIM, TEXT, on))
        p.drawText(box.adjusted(33, 0, -9, 0), Qt.AlignVCenter | Qt.AlignRight, str(self.count))


class LootPanel(QWidget):
    changed = Signal()

    def __init__(self, cfg, save):
        super().__init__()
        self.cfg, self.save, self.book, self.place, self.ids, self.counted = cfg, save, None, None, {}, None
        self.needed = lambda: {}            # what your hideout and quests need: {item id: [Use]}
        self.filling = False
        self.title = QLabel(wordWrap=True)
        self.best, self.none = deck(Button("Best loot"), "loot"), deck(Button("Clear"), "close")
        self.best.setToolTip("Switches on what is worth the most: " + ", ".join(loot.KINDS[k].lower() for k in loot.BEST))
        self.best.clicked.connect(lambda: self.choose(loot.BEST))
        self.none.clicked.connect(lambda: self.choose([]))
        self.item = QLineEdit(placeholderText="Search one item…", clearButtonEnabled=True, text=cfg["loot_item"])
        self.item.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.names = QStringListModel(self)
        found = QCompleter(self.names, self)
        found.setCaseSensitivity(Qt.CaseInsensitive)
        found.setFilterMode(Qt.MatchContains)
        found.setMaxVisibleItems(12)
        self.item.setCompleter(found)
        self.where = QLabel(wordWrap=True)
        self.papers, self.ticks = QWidget(), {}
        self.rows = QVBoxLayout(self.papers)
        self.rows.setContentsMargins(10, 2, 0, 2)
        self.rows.setSpacing(4)

        inside, self.picks, self.groups = QWidget(), {}, []
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 4, 0)
        column.setSpacing(6)
        for name, kinds in (("Containers", loot.BOXES), ("Lying around", loot.LYING), ("Also on the map", loot.PLACES)):
            head, grid = QLabel(f"<b>{name}</b>"), QGridLayout()
            grid.setSpacing(6)
            head.setContentsMargins(0, 8 * bool(self.groups), 0, 0)
            column.addWidget(head)
            column.addLayout(grid)
            self.groups.append((head, grid, list(kinds)))
            for kind in kinds:
                self.picks[kind] = Pick(kind)
                self.picks[kind].toggled.connect(self.setting)
            if kinds is loot.LYING:
                for w in (self.papers, self.item, self.where):
                    column.addWidget(w)
        column.addStretch()
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame, horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
        scroll.setWidget(inside)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background: transparent}")

        self.route = Switch("Route past this loot", checked=cfg["loot_route"])
        self.minutes = QSpinBox(minimum=3, maximum=60, singleStep=5, prefix="up to ", suffix=" min", value=cfg["loot_extra"])
        self.minutes.setToolTip("How much time the loot may take, on top of your quests.\n"
                                "It counts with the walking pace that you set in the Quest Guide, without fights.")
        self.only = Switch("Leave out my quests", checked=cfg["loot_only"])
        self.only.setToolTip("For a raid that is only about loot")
        foot = look(QFrame(), "card")
        lines = QGridLayout(foot)
        lines.setContentsMargins(12, 9, 12, 9)
        lines.addWidget(self.route, 0, 0)
        lines.addWidget(self.minutes, 0, 1, Qt.AlignRight)
        lines.addWidget(self.only, 1, 0, 1, 2)

        top = QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.best)
        top.addWidget(self.none)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(top)
        box.addWidget(scroll, 1)
        box.addWidget(foot)
        self.item.editingFinished.connect(self.searched)
        self.item.textChanged.connect(lambda text: text or self.searched())
        found.activated.connect(lambda _: self.searched())
        self.minutes.valueChanged.connect(self.setting)
        self.route.toggled.connect(self.setting)
        self.only.toggled.connect(self.setting)
        self.arrange()

    def choose(self, kinds):
        self.cfg["loot_show"] = list(kinds)
        self.filling = True
        if not kinds:
            self.cfg["loot_item"] = ""
            self.item.clear()
        self.filling = False
        self.tell()

    def searched(self):
        if not self.filling and self.item.text() != self.cfg["loot_item"]:      # leaving the field is no change
            self.cfg["loot_item"] = self.item.text()
            self.tell()

    def setting(self, *_):
        if self.filling:
            return
        self.cfg.update(loot_show=[k for k, b in self.picks.items() if b.isChecked()], loot_extra=self.minutes.value(),
                        loot_route=self.route.isChecked(), loot_only=self.only.isChecked(),
                        loot_docs_off=[k for k, t in self.ticks.items() if not t.isChecked()] if self.ticks else self.cfg["loot_docs_off"])
        self.tell()

    def tell(self):
        self.save()
        self.arrange()
        self.changed.emit()

    def show_book(self, book, place):
        """book: LootBook or None while it is loading. place: the opened map or None"""
        new = book is not self.book
        self.book, self.place = book, place
        if book and new:
            self.ids = {}
            for i in {i for spots in book.spots.values() for s in spots for i in s.items}:
                self.ids.setdefault(book.name(i), []).append(i)
            self.names.setStringList(sorted(self.ids))
            for t in self.ticks.values():
                self.rows.removeWidget(t)
                t.deleteLater()
            self.ticks = {}
            for kind in sorted(book.kinds):
                t = self.ticks[kind] = Check(kind, checked=kind not in self.cfg["loot_docs_off"])
                t.setToolTip("Lies on " + ", ".join(name for name in book.spots if kind in book.papers_on(name)))
                t.toggled.connect(self.setting)
                self.rows.addWidget(t)
        self.arrange()

    def arrange(self):
        """Shows the kinds that are on this map, with how many there are."""
        self.title.setText("<span style='font-size: 15px'><b>{}</b></span>".format("Show on the map" if self.place else "Loot on all maps"))
        self.title.setToolTip("" if self.place else "Your choice is the same on every map")
        aim = self.goal(every=True)
        now = id(self.book), self.place, repr(aim)
        if self.book and now != self.counted:
            self.counted, count = now, self.book.counts(self.place, aim)
            for head, grid, kinds in self.groups:
                here = [k for k in kinds if count[k] or k == loot.NEEDED]
                for k in kinds:
                    grid.removeWidget(self.picks[k])
                    self.picks[k].count = count[k]
                    self.picks[k].setVisible(k in here)
                for n, k in enumerate(here):
                    grid.addWidget(self.picks[k], n // 2, n % 2)
                head.setVisible(bool(here))
        self.filling = True
        for k, b in self.picks.items():
            b.setChecked(k in self.cfg["loot_show"])
            b.update()
        self.filling = False
        self.none.setEnabled(self.any(True))
        self.papers.setVisible(loot.DOCS in self.cfg["loot_show"] and bool(self.ticks))
        here = self.book.papers_on(self.place) if self.book and self.place else self.ticks
        for kind, t in self.ticks.items():
            t.setVisible(kind in here)
        self.minutes.setEnabled(self.route.isChecked())
        self.only.setEnabled(self.route.isChecked())
        text = ""
        if self.cfg["loot_item"] and self.book:
            count = {}
            for i in self.ids.get(self.cfg["loot_item"], []):
                for name, n in self.book.where(i):
                    count[name] = count.get(name, 0) + n
            text = "Places: " + ", ".join(f"{name} {n}" for name, n in sorted(count.items(), key=lambda c: -c[1])) if count else \
                "Pick an item from the list that appears while you type. Items that only lie in containers are not in it."
        self.where.setText(f"<span style='color:#a8b2bb'>{text}</span>")
        self.where.setVisible(bool(text))

    def any(self, places=False):
        """Whether some loot is on. places: doors, bosses and so on count too"""
        return bool(self.cfg["loot_item"]) or any(places or k not in loot.PLACES for k in self.cfg["loot_show"])

    def goal(self, every=False):
        """What you are after. every: as if everything is on. -> Aim"""
        items = tuple(sorted(self.ids.get(self.cfg["loot_item"], ())))
        on = [k for k in loot.KINDS if every or k in self.cfg["loot_show"] or k == loot.ITEM and items]
        # the things you can use now count more
        needs = {i: 1 if any(u.soon for u in uses) else 0.3 for i, uses in sorted(self.needed().items())} if loot.NEEDED in on else {}
        papers = tuple(k for k in sorted(self.book.kinds) if k not in self.cfg["loot_docs_off"]) if self.book else ()
        return loot.Aim(tuple(on), needs, papers, items)
