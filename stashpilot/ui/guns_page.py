"""Gun builder: the best build of a gun with the parts you can buy, and the guns that quests ask for."""
import html
import re
import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QSpinBox, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import guns
from ..core.scan import trader_color
from .motion import Button, Parts, Switch, confirm, popover
from .sight_dialog import SightDialog
from .theme import DIM, GOLD, GREEN, RED, TEXT, deck, icon, look, paint_cell

COLUMNS = ["Part", "Slot", "Ergonomics", "Recoil", "Price", "Where"]
WIDTHS = (330, 110, 85, 65, 90)
BEST, QUESTS = "best", "quests"
STATES = {"mine": "you have it", "new": "later", "done": "done"}
KINDS = {"L M G": "Machine gun", "S A W": "Machine gun", "Revolver Pistol": "Revolver", "Revolver Shotgun": "Revolver",
         "Revolver Launcher": "Grenade launcher"}


def slot_name(text):
    """mod_mount_001 -> Mount"""
    words = re.sub(r"_?\d+$", "", text.removeprefix("mod_")).replace("_", " ")
    return {"reciever": "Receiver", "charge": "Charging handle", "pistolgrip": "Pistol grip", "nvg": "Shroud",
            "camora": "Chamber", "launcher": "Launcher"}.get(words, words.capitalize())


class GunsPage(QWidget):
    got = Signal(str, object, str)          # mode, Arsenal, error
    built = Signal(int, object, object, str)    # job, Build, standard Build, error

    def __init__(self, status, cfg, save, quests, level):
        """quests: the QuestPanel that knows your progress, level: gives your level"""
        super().__init__()
        self.status, self.cfg, self.save, self.quests, self.level = status, cfg, save, quests, level
        self.mode, self.arsenal, self.job, self.build, self.goal = None, None, 0, None, None
        self.filling = False
        # ---- on the left: what you can buy, and which gun
        self.traders = QGridLayout()
        self.traders.setSpacing(3)
        self.groups = {}
        self.flea = Switch("Buy on the flea too", checked=cfg["guns_flea"])
        self.barters = Switch("Trader barters too", checked=cfg["guns_barters"])
        self.barters.setToolTip("The price of a barter is what its items cost on the flea or at a trader")
        self.tabs = Parts({BEST: "Best builds", QUESTS: "Quest guns"})
        self.tabs.choose(QUESTS if cfg["guns_tab"] == QUESTS else BEST)
        self.search = QLineEdit(placeholderText="Search a gun, calibre or quest…", clearButtonEnabled=True)
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.done = Switch("Show completed quests")
        self.list = QTreeWidget(headerHidden=True, columnCount=2)
        self.list.header().setStretchLastSection(False)
        self.list.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.list.setColumnWidth(1, 90)
        self.list.setIndentation(14)
        self.note = QLabel(wordWrap=True)
        left = QWidget()
        left.setFixedWidth(400)
        side = QVBoxLayout(left)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self.tabs)
        side.addWidget(self.search)
        side.addWidget(self.done)
        side.addWidget(self.list, 1)
        shops = QWidget()                       # set once, so not in the way
        inside = QVBoxLayout(shops)
        inside.setContentsMargins(14, 12, 14, 12)
        inside.setSpacing(9)
        inside.addWidget(QLabel("<span style='font-size: 17px'><b>Your traders</b></span><br>Click the loyalty level you have."))
        inside.addLayout(self.traders)
        inside.addWidget(self.flea)
        inside.addWidget(self.barters)
        self.selling = deck(Button("Your traders"), "trader")
        self.selling.setToolTip("Where you can buy: your loyalty levels, the flea and barters")
        popover(self.selling, shops)
        # ---- on the right: the build
        self.aim = QComboBox()
        self.aim.addItems(guns.GOALS)
        self.aim.setCurrentText(cfg["guns_aim"])
        for n, goal in enumerate(guns.GOALS.values()):
            self.aim.setItemData(n, goal.about, Qt.ToolTipRole)
        self.aim.setToolTip("\n\n".join(f"{name}: {goal.about}" for name, goal in guns.GOALS.items()))
        self.sight = Button()
        self.sight.setMaximumWidth(190)
        self.sight.clicked.connect(self.pick_sight)
        self.sighted = Switch("Sight", checked=cfg["guns_sighted"])
        self.sighted.setToolTip("Off: the gun comes without a sight, so you can add the one you like.\n"
                                "On: look through the ones that fit, with the pictures of eftcompare.com, and pick one.")
        self.silenced = Switch("Suppressor", checked=cfg["guns_silenced"])
        self.rounds = QSpinBox(maximum=100, singleStep=10, value=cfg["guns_rounds"], specialValueText="normal")
        self.budget = QSpinBox(maximum=10_000_000, singleStep=25_000, groupSeparatorShown=True, suffix=" ₽",
                               value=cfg["guns_budget"], specialValueText="no limit")
        self.options = QFrame()
        self.budget.setFixedWidth(118)
        bar = QHBoxLayout(self.options)
        bar.setSpacing(4)
        bar.setContentsMargins(0, 0, 0, 0)
        for text, w in (("", self.aim), ("", self.silenced), ("", self.sighted), ("", self.sight), ("  Magazine at least", self.rounds),
                        ("  Spend at most", self.budget)):
            if text:
                bar.addWidget(QLabel(text))
            bar.addWidget(w)
        bar.addStretch()
        self.blank = look(QLabel(alignment=Qt.AlignCenter, wordWrap=True), "soft")     # as long as there is no build
        self.info = QLabel(wordWrap=True, textInteractionFlags=Qt.TextSelectableByMouse)
        self.copy = deck(Button("Copy parts list"), "copy")
        self.copy.clicked.connect(self.copy_list)
        self.table = QTreeWidget(columnCount=len(COLUMNS))
        self.table.setProperty("selects", True)
        self.table.setHeaderLabels(COLUMNS)
        for n, width in enumerate(WIDTHS):
            self.table.setColumnWidth(n, width)
        self.table.header().setStretchLastSection(True)
        self.table.header().setSectionsMovable(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setToolTip("Double-click a part to copy its name for the search of a trader or the flea")
        right = QVBoxLayout()
        line = QHBoxLayout()
        line.addWidget(self.options, 1)
        line.addStretch()
        line.addWidget(self.selling)
        right.addLayout(line)
        right.addWidget(self.note)
        head = QHBoxLayout()
        head.addWidget(self.info, 1)
        head.addWidget(self.copy, 0, Qt.AlignTop)
        right.addLayout(head)
        right.addWidget(self.table, 1)
        right.addWidget(self.blank, 1)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(12)
        box.addWidget(left)
        box.addLayout(right, 1)

        self.later = QTimer(self, singleShot=True, interval=200)
        self.later.timeout.connect(self.make)
        for signal in (self.flea.toggled, self.barters.toggled, self.aim.currentIndexChanged,
                       self.silenced.toggled, self.rounds.valueChanged, self.budget.valueChanged):
            signal.connect(self.setting)
        self.sighted.clicked.connect(self.sight_ticked)
        self.tabs.picked.connect(self.tab_changed)
        self.search.textChanged.connect(self.filter)
        self.done.toggled.connect(self.fill)
        self.list.currentItemChanged.connect(self.pick)
        self.table.itemDoubleClicked.connect(self.copy_name)
        self.got.connect(self.on_got)
        self.built.connect(self.on_built)
        self.show_sight()
        self.clear("Loading guns and parts…")

    # ---- data
    def load(self, mode):
        if self.mode == mode:
            self.show_traders()         # your level or quests may have changed
            self.fill()
            return
        self.mode, self.arsenal, self.goal = mode, None, None
        self.job += 1
        self.list.clear()
        self.clear("Loading guns and parts…")

        def work():
            try:
                self.got.emit(mode, guns.Arsenal(mode), "")
            except Exception as e:
                self.got.emit(mode, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_got(self, mode, arsenal, error):
        if mode != self.mode:           # switched meanwhile
            return
        if arsenal is None:
            self.mode = None            # try again next time
            self.clear("Could not load the guns: " + error)
            return
        self.arsenal = arsenal
        if self.cfg["guns_sight"] not in arsenal.parts:
            self.cfg["guns_sight"] = ""
            self.sighted.setChecked(False)
        self.show_traders()
        self.show_sight()
        self.clear("Pick a gun on the left.")
        self.fill()

    def levels(self):
        """Your loyalty levels: what you clicked, and else the highest that your own level allows"""
        return self.arsenal.allowed(self.level()) | self.cfg["trader_levels"].get(self.mode, {})

    def past(self):
        q = self.quests
        return q.book.finished_before(q.active(), set(q.saved("quests_done"))) if q.book and q.mode == self.mode else set()

    def shop(self):
        return guns.Shop(self.levels(), self.past(), self.level(), self.flea.isChecked(), self.barters.isChecked())

    def show_traders(self):
        if not self.arsenal:
            return
        if set(self.groups) != set(self.arsenal.sellers):
            for w in [self.traders.itemAt(n).widget() for n in range(self.traders.count())]:
                self.traders.removeWidget(w)
                w.deleteLater()
            self.groups = {}
            for n, name in enumerate(self.arsenal.sellers):
                row, col = n // 2, n % 2 * 6
                self.traders.addWidget(QLabel(name), row, col)
                group = self.groups[name] = QButtonGroup(self)
                for k in sorted(self.arsenal.tops[name]):
                    b = Button(str(k), checkable=True)
                    look(b, "level")
                    b.setCursor(Qt.PointingHandCursor)
                    b.setToolTip(f"{name} loyalty {k}: from level {self.arsenal.tops[name][k]}")
                    group.addButton(b, k)
                    self.traders.addWidget(b, row, col + k)
                group.idClicked.connect(lambda k, name=name: self.set_level(name, k))
            self.traders.setColumnMinimumWidth(5, 10)
        for name, k in self.levels().items():
            if name in self.groups and self.groups[name].button(k):
                self.groups[name].button(k).setChecked(True)
        mine = self.cfg["trader_levels"].get(self.mode)
        q = self.quests
        self.note.setText("<br>".join(f"<span style='color:#f5c542'>{t}</span>" for t in (
            "" if mine else "These are the highest that your own level allows. Press “Your traders” and click the right ones once.",
            "" if self.past() else "Sync your quests to count parts that quests unlock."
            if q.book and q.mode == self.mode else "") if t))
        self.note.setVisible(bool(self.note.text()))

    def set_level(self, name, k):
        self.cfg["trader_levels"].setdefault(self.mode, self.levels())[name] = k
        self.save()
        self.show_traders()
        self.later.start()

    def setting(self):
        self.cfg.update(guns_flea=self.flea.isChecked(), guns_barters=self.barters.isChecked(),
                        guns_aim=self.aim.currentText(), 
                        guns_silenced=self.silenced.isChecked(), guns_sighted=self.sighted.isChecked(), guns_rounds=self.rounds.value(),
                        guns_budget=self.budget.value())
        self.save()
        self.later.start()

    def sight_ticked(self, on):
        if on and not self.cfg["guns_sight"]:
            self.pick_sight()
        else:
            self.setting()
            self.show_sight()

    def pick_sight(self):
        """Shows the sights that fit on this gun, and the view through them"""
        gun = self.arsenal and self.goal and self.goal[0] == "gun" and self.arsenal.guns[self.goal[1]]
        if gun:
            dialog = SightDialog(self, self.arsenal, gun, self.shop(), self.cfg["guns_sight"])
            if dialog.exec() == SightDialog.Accepted:
                self.cfg["guns_sight"] = dialog.picked()
                self.sighted.setChecked(True)
            dialog.deleteLater()
        else:
            self.status("Pick a gun on the left first. Then you see the sights that fit on it.")
        if not self.cfg["guns_sight"]:
            self.sighted.setChecked(False)
        self.setting()
        self.show_sight()

    def show_sight(self):
        i = self.cfg["guns_sight"]
        known = bool(self.arsenal and i in self.arsenal.parts)
        self.sight.setText(self.arsenal.short(i) if known else "Pick one…")
        self.sight.setToolTip((self.arsenal.name(i) + "\n" if known else "") + "Click to look through the sights that fit on this gun")
        self.sight.setVisible(self.sighted.isChecked())

    # ---- the list
    def tab_changed(self, tab):
        self.cfg["guns_tab"] = tab
        self.save()
        self.goal = None
        self.job += 1
        self.clear("Pick a quest on the left." if tab == QUESTS else "Pick a gun on the left.")
        self.fill()

    def on_quests(self):
        return self.cfg["guns_tab"] == QUESTS

    def fill(self):
        """Lists the guns, or the quests that want one. What you picked stays picked."""
        self.options.setVisible(not self.on_quests() and bool(self.goal))
        self.done.setVisible(self.on_quests())
        if not self.arsenal:
            return
        self.filling = True
        self.list.clear()
        picked = None
        if self.on_quests():
            q = self.quests
            if q.book and q.mode == self.mode:
                mine, past = q.active(), self.past()
                rows = [(["mine", "new", "done"].index(q.standing(x.id, mine, past)), x, g) for x in q.book.quests for g in x.goals
                        if g.raw.get("type") == "buildWeapon" and g.raw.get("item") in self.arsenal.guns]
                for state, x, g in sorted(rows, key=lambda r: (r[0], [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", r[1].name)])):
                    state = ("mine", "new", "done")[state]
                    if state == "done" and not self.done.isChecked():
                        continue
                    item = QTreeWidgetItem(self.list, [f"{x.name}: {self.arsenal.short(g.raw['item'])}", STATES[state]])
                    item.setToolTip(0, self.arsenal.guns[g.raw["item"]].name)
                    item.setForeground(1, GREEN if state == "mine" else DIM)
                    item.setData(0, Qt.UserRole, ("quest", g.id))
                    item.setData(0, Qt.UserRole + 1, (g.raw, x.name))
                    picked = item if self.goal == ("quest", g.id) else picked
            else:
                QTreeWidgetItem(self.list, ["Quests are still loading…"])
        else:
            shop, kinds = self.shop(), {}
            for g in self.arsenal.guns.values():
                kinds.setdefault(KINDS.get(g.kind, g.kind), []).append(g)
            for kind, some in sorted(kinds.items(), key=lambda k: -len(k[1])):
                top = QTreeWidgetItem(self.list, [kind + "s", ""])
                top.setFlags(Qt.ItemIsEnabled)
                font = top.font(0)
                font.setBold(True)
                top.setFont(0, font)
                for g in sorted(some, key=lambda g: g.name):
                    sold = any(self.arsenal.cheapest(i, shop) for i in (g.id, *g.presets))
                    item = QTreeWidgetItem(top, [g.name, g.caliber])
                    item.setToolTip(0, g.name + ("" if sold else "\nNobody sells you this gun yet"))
                    item.setForeground(0, TEXT if sold else DIM)
                    item.setForeground(1, DIM)
                    item.setData(0, Qt.UserRole, ("gun", g.id))
                    picked = item if self.goal == ("gun", g.id) else picked
        if picked:
            self.list.setCurrentItem(picked)
        self.filling = False
        self.filter()

    def filter(self):
        words = self.search.text().lower().split()
        fits = lambda i: all(w in f"{i.text(0)} {i.text(1)} {i.toolTip(0)}".lower() for w in words)
        for n in range(self.list.topLevelItemCount()):
            top = self.list.topLevelItem(n)
            if top.childCount():
                shown = 0
                for k in range(top.childCount()):
                    top.child(k).setHidden(not fits(top.child(k)))
                    shown += fits(top.child(k))
                top.setHidden(not shown)
                top.setExpanded(bool(words) or any(self.goal == top.child(k).data(0, Qt.UserRole) for k in range(top.childCount())))
            else:
                top.setHidden(not fits(top))

    def pick(self, item, _=None):
        if self.filling or item is None or not item.data(0, Qt.UserRole):
            return
        self.goal = item.data(0, Qt.UserRole)
        self.make()

    # ---- the build
    def make(self):
        self.show_traders()
        if not self.arsenal or not self.goal:
            return
        self.job += 1
        kind, key = self.goal
        a, shop, job, c = self.arsenal, self.shop(), self.job, self.cfg
        raw = next((g.raw for q in self.quests.book.quests for g in q.goals if g.id == key), None) if kind == "quest" else None
        gun = a.guns[raw["item"] if raw else key]
        best = dict(goal=self.aim.currentText(), budget=self.budget.value(), sight=self.cfg["guns_sight"] if self.sighted.isChecked() else "",
                    silenced=self.silenced.isChecked(), rounds=self.rounds.value())
        self.clear(f"Building the {html.escape(gun.name)}…")

        def work():
            try:
                own = a.contents(gun.preset, gun)
                plain = a.finish(gun, None, own, [(i, "", "", 0) for i, n in own.items() for _ in range(n)], shop)
                self.built.emit(job, a.ordered(raw, shop) if raw else a.best(gun, shop, **best), plain, "")
            except Exception as e:
                self.built.emit(job, None, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def clear(self, text):
        self.build = None
        self.copy.hide()
        self.table.clear()
        self.options.setVisible(not self.on_quests() and bool(self.goal))
        self.table.hide()
        self.info.hide()
        self.blank.setText(f"<span style='font-size: 17px'>{text}</span>")
        self.blank.show()
        self.info.setText(f"<span style='font-size: 17px'>{text}</span>")

    def on_built(self, job, b, plain, error):
        if job != self.job:             # you picked something else meanwhile
            return
        if b is None:
            self.clear("Could not make this build: " + html.escape(error) if error else
                       "Not possible with what you can buy now. Take away a wish above, raise the amount, or allow the flea or barters.")
            return
        self.build = b
        a, shop = self.arsenal, self.shop()
        self.copy.show()
        self.blank.hide()
        self.info.show()
        self.table.show()
        self.table.clear()
        first = QTreeWidgetItem(self.table)
        bold = first.font(0)
        bold.setWeight(QFont.Bold)
        first.setFont(0, bold)
        if b.base:
            item, offer = b.base
            first.setText(0, a.name(item))
            first.setText(1, "Buy this first")
            first.setText(4, f"{offer.price:,}")
            self.where(first, offer, item)
        else:
            first.setText(0, b.gun.name)
            first.setText(1, "The gun itself")
            offers = [(o, i) for i in (b.gun.id, *b.gun.presets) for o in a.offers.get(i, [])]
            offer = min(offers, key=lambda o: o[0].price, default=(None, ""))
            self.where(first, offer[0], offer[1], locked=True)
        first.setText(2, f"{b.gun.ergo:g}")
        rows = {-1: self.table.invisibleRootItem()}
        for p in b.pieces:
            part = a.parts[p.part]
            row = rows[p.depth] = QTreeWidgetItem(rows[p.depth - 1], [
                a.name(p.part), slot_name(p.slot), f"{part.ergo:+g}" if part.ergo else "",
                f"{part.recoil * 100:+.3g}%" if part.recoil else ""])
            row.setToolTip(0, a.name(p.part))
            row.setForeground(1, DIM)
            row.setForeground(2, GREEN if part.ergo > 0 else GOLD)
            row.setForeground(3, GREEN if part.recoil < 0 else GOLD)
            if p.own:
                row.setText(5, "Comes with the gun")
                row.setForeground(5, DIM)
            else:
                row.setText(4, f"{p.offer.price:,}" if p.offer else "")
                self.where(row, p.offer, p.part, p.locked)
        for n in range(2, 5):
            self.table.headerItem().setTextAlignment(n, Qt.AlignRight)
        self.right_align(self.table.invisibleRootItem())
        self.table.expandAll()
        self.show_info(b, plain, shop)

    def right_align(self, item):
        for n in range(item.childCount()):
            for col in (2, 3, 4):
                item.child(n).setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
            self.right_align(item.child(n))

    def where(self, row, offer, item, locked=False):
        """Who sells it, and what is still in the way"""
        tip = [f"{o.text()}: {o.cash or f'{o.price:,} ₽'}" + (f", after the quest {self.quest_name(o.quest)}" if o.quest else "")
               for o in sorted(self.arsenal.offers.get(item, []), key=lambda o: o.price)]
        if offer and offer.barter:
            tip.insert(0, "Trade in: " + ", ".join(f"{n}× {self.arsenal.name(i)}" for i, n in offer.barter))
        row.setToolTip(5, "\n".join(tip) or "Nobody sells this")
        if not offer:
            row.setText(5, "Nobody sells it: find it in raid")
        elif not locked:
            row.setText(5, offer.text() + (f"   {offer.cash}" if offer.cash else ""))
        else:
            some = sorted(self.arsenal.offers[item], key=lambda o: (o.seller == "Flea", bool(o.barter), o.level, o.price))
            offer, why = some[0], []        # a trader, if any sells it
            if self.levels().get(offer.seller, 1) < offer.level:
                why.append(f"you have {self.levels().get(offer.seller, 1)}")
            if offer.quest and offer.quest not in self.past():
                why.append(f"after the quest {self.quest_name(offer.quest)}")
            text = "" if offer.seller == "Flea" else f"{offer.text()}: " + (", ".join(why) or "barters are switched off")
            if some[-1].seller == "Flea":
                text = (text + ", or on the flea" if text else "Only on the flea") + f" ({some[-1].price:,} ₽)"
            row.setText(5, text)
        if locked:
            row.setForeground(5, RED)
        elif offer and offer.seller != "Flea":
            paint_cell(row, trader_color(offer.seller), 5)

    def quest_name(self, i):
        book = self.quests.book
        return next((q.name for q in book.quests if q.id == i), "?") if book else "?"

    def show_info(self, b, plain, shop):
        good = lambda text: f"<b style='color:#70d67a'>{text}</b>"
        lines = [f"<span style='font-size: 17px'><b>{html.escape(b.gun.name)}</b></span>"]
        stat = lambda name, now, was, unit="": f"{name} <b>{now:g}{unit}</b> <span style='color:#a8b2bb'>(standard {was:g})</span>"
        lines.append(" &nbsp;·&nbsp; ".join((
            stat("Ergonomics", b.ergo, plain.ergo), stat("Vertical recoil", b.vertical, plain.vertical),
            stat("Horizontal recoil", b.horizontal, plain.horizontal), stat("Weight", round(b.weight, 2), round(plain.weight, 2), " kg"),
            f"Magazine <b>{b.capacity}</b>" if b.capacity else "", f"Size <b>{b.size[0]}×{b.size[1]}</b>")).replace(
                " &nbsp;·&nbsp;  &nbsp;·&nbsp; ", " &nbsp;·&nbsp; "))
        sums = {}
        for o in [b.base[1] if b.base else None, *(p.offer for p in b.pieces if not p.own and not p.locked)]:
            if o:
                sums[o.seller] = sums.get(o.seller, 0) + o.price
        lines.append(f"Costs <b>{sum(sums.values()):,} ₽</b>" + (": " + ", ".join(
            f"{n} {v:,}" for n, v in sorted(sums.items(), key=lambda s: -s[1])) if len(sums) > 1 else "")
            + (", without the gun itself" if not b.base else ""))
        lines += [f"<span style='color:#f5c542'>{t}</span>" for t in b.notes]
        if self.goal[0] == "gun" and not self.sighted.isChecked():
            lines.append("<span style='color:#a8b2bb'>Without a sight. Tick “Sight” to look through the ones that fit and pick one. It usually costs a few points of ergonomics.</span>")
        if self.goal[0] == "quest":
            raw = self.list.currentItem().data(0, Qt.UserRole + 1)[0] if self.list.currentItem() else {}
            asks = []
            for what, v in (raw.get("buildAttributes") or {}).items():
                if v.get("value") and what in guns.LIMITS:
                    sign = {">=": "at least", "<=": "at most"}.get(v["compareMethod"], v["compareMethod"])
                    text = f"{guns.LIMITS[what]} {sign} {v['value']:g}"
                    ok = what == "durability" or self.arsenal.gap(b, what, (v["compareMethod"], v["value"])) <= 0
                    now = "a new gun has 100" if what == "durability" else f"has {self.arsenal.measured(b, what):g}"
                    asks.append((good("✓") if ok else "<b style='color:#e45c5c'>✗</b>") + f" {text} <span style='color:#a8b2bb'>({now})</span>")
            lines.append("The quest asks: " + " &nbsp; ".join(asks))
            if raw.get("containsAll"):
                lines.append("With these parts: " + ", ".join(html.escape(self.arsenal.name(i)) for i in raw["containsAll"]))
            if b.unmet:
                lines.append("<span style='color:#e45c5c'>No build found that meets everything: this is the nearest one.</span>")
        if not b.base:
            lines.append("<span style='color:#f5c542'>You cannot buy this gun yet. This build starts from its standard version.</span>")
        if b.locked:
            n = len(b.locked)
            lines.append(f"<span style='color:#e45c5c'>{n} part{'s' * (n != 1)} you cannot buy yet, marked red. The quest cannot do "
                         "without. A red price is not in the total.</span>")
        self.info.setText("<br>".join(lines))

    # ---- taking it along
    def copy_name(self, row, _=0):
        QApplication.clipboard().setText(row.text(0))
        self.status(f"Copied “{row.text(0)}”.")

    def copy_list(self):
        if not self.build:
            return
        b, lines = self.build, []

        def walk(item, depth):
            for n in range(item.childCount()):
                r = item.child(n)
                lines.append("  " * depth + f"{r.text(1)}: {r.text(0)}" + (f" ({r.text(5).strip()})" if r.text(5) else ""))
                walk(r, depth + 1)
        walk(self.table.invisibleRootItem(), 0)
        QApplication.clipboard().setText(f"{b.gun.name}: ergonomics {b.ergo:g}, recoil {b.vertical}/{b.horizontal}\n" + "\n".join(lines))
        confirm(self.copy)
        self.status("Copied the parts list.")
