"""What to loot: the choices beside the map when you plan around loot, and the loot stops that a quest route takes along."""
from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QCompleter, QHBoxLayout, QLabel, QLineEdit, QSpinBox, QVBoxLayout,
                               QWidget)

from ..core import loot
from .motion import Check, Switch
from .theme import icon, picture

WHAT = {"The most valuable loot": loot.MONEY, "What my hideout and quests need": loot.NEEDED,
        "One kind of container": loot.BOX, "One item": loot.ITEM}
ON_THE_WAY = {"No loot": "", "Valuable loot": loot.MONEY, "What I need": loot.NEEDED, "Battlepass documents": loot.DOCS}
DETOURS = {"Small detour": 3, "Some detour": 7, "Big detour": 15}      # minutes it may cost
QUESTS, LOOT, DOCS = "quests", "loot", "docs"           # what the map page is for: chosen above the maps


class LootPanel(QWidget):
    changed = Signal()

    def __init__(self, cfg, save):
        super().__init__()
        self.cfg, self.save, self.book, self.place, self.aim, self.ids = cfg, save, None, None, LOOT, {}
        self.filling = False
        self.title = QLabel(wordWrap=True)
        self.what = QComboBox()
        self.what.addItems(WHAT)
        self.what.setCurrentText(next((k for k, v in WHAT.items() if v == cfg["loot_what"]), ""))
        self.box = QComboBox()
        self.item = QLineEdit(placeholderText="Type the name of an item…", clearButtonEnabled=True)
        self.item.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.names = QStringListModel(self)
        found = QCompleter(self.names, self)
        found.setCaseSensitivity(Qt.CaseInsensitive)
        found.setFilterMode(Qt.MatchContains)
        found.setMaxVisibleItems(12)
        self.item.setCompleter(found)
        self.papers, self.ticks = QWidget(), {}
        self.rows = QVBoxLayout(self.papers)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(4)
        self.minutes = QSpinBox(minimum=3, maximum=60, singleStep=5, suffix=" minutes", value=cfg["loot_minutes"])
        self.minutes.setToolTip("How long the route may take, with the walking pace that you set in the Quest Guide.\n"
                                "Fights and locked doors are not in it.")
        self.also = Switch("Do my quests of this map too", checked=cfg["loot_quests"])
        self.also.setToolTip("Your quests come first, loot fills the time that is left")
        self.note = QLabel(wordWrap=True)
        time = QHBoxLayout()
        time.addWidget(QLabel("Time for the route:"))
        time.addWidget(self.minutes)
        time.addStretch()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        for w in (self.title, self.what, self.box, self.item, self.papers):
            box.addWidget(w)
        box.addLayout(time)
        box.addWidget(self.also)
        box.addWidget(self.note)
        box.addStretch()
        self.what.currentIndexChanged.connect(self.setting)
        self.box.activated.connect(self.setting)
        self.item.editingFinished.connect(self.setting)
        found.activated.connect(lambda _: self.setting())
        self.minutes.valueChanged.connect(self.setting)
        self.also.toggled.connect(self.setting)
        self.arrange()

    def setting(self, *_):
        if self.filling:
            return
        before = self.item.property("asked")
        self.cfg.update(loot_what=WHAT[self.what.currentText()], loot_minutes=self.minutes.value(),
                        loot_quests=self.also.isChecked(), loot_docs_off=[k for k, t in self.ticks.items() if not t.isChecked()])
        if self.box.currentData():
            self.cfg["loot_box"] = self.box.currentData()
        self.cfg["loot_item"] = self.item.text()
        self.save()
        self.arrange()
        if self.sender() is not self.item or before != self.item.text():     # leaving the field is no change
            self.item.setProperty("asked", self.item.text())
            self.changed.emit()

    def show_book(self, book, place, aim):
        """book: LootBook or None while it is loading"""
        new = book is not self.book
        self.book, self.place, self.aim = book, place, aim
        self.filling = True
        if book and new:
            here = {i for spots in book.spots.values() for s in spots for i in s.items}
            self.ids = {}
            for i in here:
                self.ids.setdefault(book.name(i), []).append(i)
            self.names.setStringList(sorted(self.ids))
            self.item.setText(self.cfg["loot_item"])
            self.item.setProperty("asked", self.item.text())
            for t in self.ticks.values():
                self.rows.removeWidget(t)
                t.deleteLater()
            self.ticks = {}
            for kind in sorted(book.kinds):
                t = self.ticks[kind] = Check(checked=kind not in self.cfg["loot_docs_off"])
                t.toggled.connect(self.setting)
                self.rows.addWidget(t)
        if book:
            some = {}
            for name in [place] if place else book.spots:
                for box, n in book.boxes(name):
                    some[box] = some.get(box, 0) + n
            self.box.clear()
            for box, n in sorted(some.items(), key=lambda b: -b[1]):
                self.box.addItem(f"{box}  ({n})", box)
            self.box.setCurrentIndex(max(0, self.box.findData(self.cfg["loot_box"])))
            for kind, t in self.ticks.items():
                on = book.papers_on(place).get(kind, 0) if place else 0
                where = [name for name in book.spots if kind in book.papers_on(name)]
                t.setText(f"{kind}: {on} places here" if on else kind if not place else f"{kind}: not on this map")
                t.setToolTip("Lies on " + ", ".join(where))
                t.setStyleSheet("" if on or not place else "color: #6e7c86")
        self.filling = False
        self.arrange()

    def arrange(self):
        docs, what = self.aim == DOCS, self.cfg["loot_what"]
        self.title.setText("<span style='font-size: 17px'><b>{}</b></span><br>{}".format(*(
            ("Battlepass documents", "Untick the ones you do not need any more." + ("" if self.place else " The yellow label is the quickest map for the rest.")) if docs else
            ("What are you looking for?", "The yellow label is the map that gives the most for your time." if not self.place else
             "The route takes in as much of it as fits in your time."))))
        self.what.setVisible(not docs)
        self.box.setVisible(not docs and what == loot.BOX)
        self.item.setVisible(not docs and what == loot.ITEM)
        self.papers.setVisible(docs)
        text = ""
        if docs and self.book:
            text = f"Season {self.book.season}. Each place can hold a document, but not in every raid."
            if self.book.old:
                text += (" The exact places of this season are not published yet. The wiki names the same maps for it as "
                         "for the season before, so these are the places of that season.")
        elif what == loot.ITEM and self.book:
            ids = self.ids.get(self.item.text(), [])
            count = {}
            for i in ids:
                for name, n in self.book.where(i):
                    count[name] = count.get(name, 0) + n
            text = "Places: " + ", ".join(f"{name} {n}" for name, n in sorted(count.items(), key=lambda c: -c[1])) if count else \
                "Pick an item from the list that appears while you type. Items that only lie in containers are not in it."
        elif what == loot.NEEDED:
            text = "Only things that lie loose. Set your levels in Stash, Hideout and sync your quests to fill this list."
        elif what == loot.MONEY:
            text = "What a place is worth is an estimate, to compare places. Some may be behind a locked door."
        self.note.setText(f"<span style='color:#a8b2bb'>{text}</span>")

    def goal(self, needed):
        """What to search for. needed: {item id: [Use]}. -> Aim"""
        if self.aim == DOCS:
            return self.documents()
        what = self.cfg["loot_what"]
        if what == loot.NEEDED:
            return wanted(needed)
        if what == loot.ITEM:
            return loot.Aim(what, dict.fromkeys(self.ids.get(self.cfg["loot_item"], []), 1))
        return loot.Aim(what, box=self.cfg["loot_box"])

    def documents(self):
        return loot.Aim(loot.DOCS, {k: 1 for k in self.book.kinds if k not in self.cfg["loot_docs_off"]})


def wanted(needed):
    """What your hideout and quests need, the things you can use now first. -> Aim"""
    return loot.Aim(loot.NEEDED, {i: 1.5 if any(u.soon for u in uses) else 1 for i, uses in needed.items()})


class OnTheWay(QWidget):
    """In the route options: whether the route also goes past loot."""
    changed = Signal()

    def __init__(self, cfg, save):
        super().__init__()
        self.cfg, self.save = cfg, save
        self.what, self.detour = QComboBox(), QComboBox()
        self.what.addItems(ON_THE_WAY)
        self.what.setCurrentText(next((k for k, v in ON_THE_WAY.items() if v == cfg["way_loot"]), "No loot"))
        self.detour.addItems(DETOURS)
        self.detour.setCurrentText(cfg["way_detour"])
        for name, n in DETOURS.items():
            self.detour.setItemData(self.detour.findText(name), f"At most {n} minutes longer", Qt.ToolTipRole)
        self.what.setToolTip("Adds loot stops to the route of your quests. The order of your quests stays the same.")
        self.detour.setToolTip("Small: at most 3 minutes longer. Some: 7. Big: 15.")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(picture("loot"))
        row.addWidget(QLabel("On the way:"))
        row.addWidget(self.what, 1)
        row.addWidget(self.detour, 1)
        self.detour.setEnabled(bool(cfg["way_loot"]))       # not hidden: the menu that this is in would not grow with it
        self.what.currentIndexChanged.connect(self.setting)
        self.detour.currentIndexChanged.connect(self.setting)

    def setting(self):
        self.cfg.update(way_loot=ON_THE_WAY[self.what.currentText()], way_detour=self.detour.currentText())
        self.detour.setEnabled(bool(self.cfg["way_loot"]))
        self.save()
        self.changed.emit()
