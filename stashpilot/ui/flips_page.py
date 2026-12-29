"""Flea deals: items that cost less on the flea than a trader pays for them.

Compares saved tarkov.dev prices only; nothing here looks at the game or buys anything.
"""
import time
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..core.prices import age
from ..core.scan import text_on, trader_color
from .theme import icon

HOURS = {"3 hours": 3, "6 hours": 6, "24 hours": 24, "any time": 0}
HEADERS = ["Item", "Seen", "Cheapest", "Sell to", "Trader pays", "Profit each", "Average 24 h", "Offers", "Checked", "Note"]
WIDTHS = (330, 125, 90, 90, 95, 95, 100, 60, 125)
GREEN, AMBER, GRAY = QColor(110, 210, 120), QColor(224, 138, 0), QColor(150, 150, 150)


@dataclass
class Deal:
    item: object
    price: int          # cheapest offer, now or earlier today
    profit: int
    now: bool           # False: it was this cheap in the last 24 hours, but not at the last check
    many: bool          # even the average price is below what the trader pays
    note: str


def deals(market, least, hours, level, worn=False, earlier=True):
    """-> [Deal], those that were there at the last check first, then by profit.

    worn: include items whose trader price drops with wear or uses. hours: 0 for any age."""
    out = []
    for i in market.items:
        if not (i.trader_price and i.low and i.scanned) or i.worn and not worn:
            continue
        if hours and time.time() - i.scanned > hours * 3600:
            continue
        now = i.trader_price - i.low >= least
        price = i.low if now else min(i.low, i.low_day or i.low)
        if i.trader_price - price < least or not now and not earlier:
            continue
        notes = []
        if level < market.unlock_level(i):
            notes.append(f"flea from level {market.unlock_level(i)}")
        if i.worn:
            notes.append("may be worn or partly used: the trader then pays less")
        out.append(Deal(i, price, i.trader_price - price, now, bool(i.average and i.average < i.trader_price),
                        "; ".join(notes)))
    return sorted(out, key=lambda d: (not d.now, -d.profit))


class Cell(QTableWidgetItem):
    """Sorts by its value instead of its text."""

    def __init__(self, text, value):
        super().__init__(text)
        self.value = value

    def __lt__(self, other):
        return self.value < other.value


class FlipsPage(QWidget):
    changed = Signal()                  # a setting

    def __init__(self, status, cfg, level):
        super().__init__()
        self.status, self.cfg, self.level, self.market = status, cfg, level, None
        self.least = QSpinBox(minimum=1, maximum=10_000_000, singleStep=500, groupSeparatorShown=True, suffix=" ₽",
                              value=cfg["flip_least"])
        self.hours = QComboBox()
        self.hours.addItems(HOURS)
        self.hours.setCurrentText(cfg["flip_hours"])
        self.earlier = QCheckBox("Also cheap earlier today", checked=cfg["flip_earlier"])
        self.earlier.setToolTip("Items that were below the trader price in the last 24 hours, but not at the last check.\n"
                                "Cheap offers often come back, so they are worth a look.")
        self.worn = QCheckBox("Keys, armor, guns, meds…", checked=cfg["flip_worn"])
        self.worn.setToolTip("Items that wear out or get used up. A cheap one is often damaged or nearly empty,\n"
                             "and the trader then pays less than shown here.")
        self.search = QLineEdit(placeholderText="Search…", clearButtonEnabled=True)
        self.search.setMaximumWidth(220)
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        bar = QHBoxLayout()
        for text, w in (("Profit at least:", self.least), ("  Price checked within:", self.hours), ("  ", self.earlier),
                        ("", self.worn)):
            if text:
                bar.addWidget(QLabel(text))
            bar.addWidget(w)
        bar.addStretch()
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
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(bar)
        box.addWidget(self.info)
        box.addWidget(self.table, 1)
        self.least.valueChanged.connect(self.setting)
        self.hours.currentTextChanged.connect(self.setting)
        self.earlier.toggled.connect(self.setting)
        self.worn.toggled.connect(self.setting)
        self.search.textChanged.connect(self.filter)
        self.table.cellDoubleClicked.connect(self.copy)

    def setting(self):
        self.cfg.update(flip_least=self.least.value(), flip_hours=self.hours.currentText(),
                        flip_earlier=self.earlier.isChecked(), flip_worn=self.worn.isChecked())
        self.changed.emit()
        self.fill()

    def message(self, text):
        self.market = None
        self.table.setRowCount(0)
        self.info.setText(text)

    def show_market(self, market):
        self.market = market
        self.fill()

    def fill(self):
        if not self.market:
            return
        found = deals(self.market, self.least.value(), HOURS[self.hours.currentText()], self.level(),
                      self.worn.isChecked(), self.earlier.isChecked())
        now = sum(d.now for d in found)
        self.info.setText(
            f"<span style='font-size: 17px'><b>{now} item{'s' * (now != 1)} cheaper on the flea than at a trader</b></span>"
            + (f", and {len(found) - now} that {'was' if len(found) - now == 1 else 'were'} earlier today"
               if len(found) > now else "")
            + "<br>These are prices from the last check, not live ones: look at the flea offer before you buy. "
            "Double-click an item to copy its name for the flea search."
            + ("" if found else "<br>Nothing found. Try a lower profit or a longer time under “Price checked within”."))
        t = self.table
        t.setSortingEnabled(False)
        t.setRowCount(len(found))
        for n, d in enumerate(found):
            i = d.item
            old = time.time() - i.scanned
            when = "Last check, many" if d.now and d.many else "Last check" if d.now else "Earlier today"
            cells = [(i.name, i.name.lower()), (when, (not d.now, not d.many)), (f"{d.price:,}", d.price),
                     (i.trader, i.trader), (f"{i.trader_price:,}", i.trader_price), (f"+{d.profit:,}", d.profit),
                     (f"{i.average:,}" if i.average else "", i.average or 0),
                     (str(i.offers) if i.offers is not None else "", i.offers or 0), (age(old) + " ago", old),
                     (d.note, d.note)]
            for col, (text, value) in enumerate(cells):
                c = Cell(text, value)
                if col in (2, 4, 5, 6, 7):
                    c.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 1:
                    c.setForeground(GREEN if d.now else GRAY)
                    c.setToolTip("Even the average offer is below the trader price: there should be several" if d.many and d.now
                                 else "The cheapest offer is below the trader price. There may be only one" if d.now
                                 else f"The cheapest at the last check was {i.low:,} ₽")
                elif col == 3:
                    color = trader_color(i.trader)
                    c.setBackground(QColor(*color))
                    c.setForeground(QColor(*text_on(color)))
                elif col == 5:
                    c.setForeground(GREEN if d.now else GRAY)
                elif col == 9:
                    c.setForeground(AMBER)
                    c.setToolTip(d.note)
                t.setItem(n, col, c)
        t.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)    # as sorted above until a heading is clicked
        t.setSortingEnabled(True)
        self.filter()

    def filter(self):
        words = self.search.text().lower().split()
        for n in range(self.table.rowCount()):
            name = self.table.item(n, 0).text().lower()
            self.table.setRowHidden(n, not all(w in name for w in words))

    def copy(self, row, _=0):
        name = self.table.item(row, 0).text()
        QApplication.clipboard().setText(name)
        self.status(f"Copied “{name}”. Paste it in the flea search.")
