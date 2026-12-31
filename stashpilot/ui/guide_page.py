"""The Quest Guide page: the coming raids, which quests matter most, and what to get for them."""
import html
import math
import threading

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QCompleter, QFormLayout, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QMenu, QMessageBox, QScrollArea, QSpinBox, QSplitter,
                               QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.guide import FOCUS, PACES, Guide, Options, count_of, hours_of
from .map_view import MapView
from ..core.planner import Plan
from .motion import Button, Check, Hover, Parts, Slide, mix, popover
from .quest_panels import PlanPanel, packing
from .theme import BLUE, DIM, EDGE2, GOLD, GREEN, PANEL, RAISED, SOFT, SURFACE, TINT, deck, icon, look

BEST = "Best map"
GROUPS = {"done": ("Finish without a raid", "Everything left can be bought or handed in right away"),
          "key": ("Keys", "Tick the ones you own"),
          "buy": ("Buy and hand in", "These may be bought, on the flea for example"),
          "find": ("Find in raid", "Only items you found in a raid yourself count"),
          "later": ("Do not sell: needed soon", "Found in raid items for quests that come right after yours")}
e = html.escape
small = "<span style='color:#a8b2bb'>{}</span>".format


def clock(hours):
    """{21, 22, 23, 0, 1} -> 21:00–2:00"""
    first = next((h for h in sorted(hours) if (h - 1) % 24 not in hours), 0)
    last = first
    while (last + 1) % 24 in hours and (last + 1) % 24 != first:
        last = (last + 1) % 24
    return f"{first}:00–{(last + 1) % 24}:00"


def names(quests, most=99):
    quests = list(quests)
    more = f" and {len(quests) - most} more" if len(quests) > most else ""
    return ", ".join(e(q.name) for q in quests[:most]) + more


class Spin(QSpinBox):
    """Scrolling the list must not change the number under the mouse."""

    def wheelEvent(self, event):
        event.ignore()


class RaidCard(Hover, QFrame):
    clicked = Signal(int)

    def __init__(self, n, raid):
        super().__init__()
        self.n, self.raid = n, raid
        self.setCursor(Qt.PointingHandCursor)
        self.text = QLabel(wordWrap=True, textFormat=Qt.RichText)
        self.text.setAttribute(Qt.WA_TransparentForMouseEvents)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 8, 12, 9)
        box.addWidget(self.text)
        self.show_time(raid.minutes)
        self.select(False)

    def show_time(self, minutes):
        r = self.raid                   # only how much: the names stand under "Why this raid"
        lines = [f"<span style='color:{color}'><b>{word} {len(what)}</b></span>" for word, color, what in (
            ("Finishes", "#70d67a", r.finishes + r.hand_in), ("Progress on", "#f5c542", r.moves), ("Opens", "#5eb3ff", r.opens)) if what]
        night = f" &nbsp;{clock(r.hours)}" if r.hours else ""
        self.text.setText(f"<span style='font-size:16px'><b>{self.n + 1}. &nbsp;{e(r.place)}</b></span>"
                          f"{small(f' &nbsp;about {minutes:.0f} min{night}')}<br>" + " &nbsp;·&nbsp; ".join(lines))

    def select(self, on):
        self.glide("on", on, 180)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on, hover = self.at("on"), self.at("hover")
        p.setPen(QPen(mix(mix(RAISED, EDGE2, hover), BLUE, on), 1))
        p.setBrush(mix(mix(PANEL, SURFACE, hover), TINT, on))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.n)


def table(*headers, widths=()):
    t = QTreeWidget()
    t.setHeaderLabels(headers)
    t.setIndentation(18)
    t.setWordWrap(True)
    t.header().setSectionResizeMode(QHeaderView.Interactive)
    t.header().setStretchLastSection(True)
    for n, w in enumerate(widths):
        t.setColumnWidth(n, w)
    return t


class GuidePage(QWidget):
    wanted = Signal(str, object)            # open this raid in Maps: place, quest ids
    quests_wanted = Signal()                # show the quest list in Maps
    computed = Signal(int, object, str)     # job, (Guide, Options, Route, needs, without raid), error
    detailed = Signal(int, int, object, str)        # job, number of the raid, Guide.detail(), error

    def __init__(self, status, cfg, save, quests, owned, level):
        """quests: the QuestPanel of the Maps page, which keeps the ticked quests.
        owned: function that gives the ids of items in the last screenshot, level: function that gives your level"""
        super().__init__()
        self.status, self.cfg, self.save, self.quests, self.owned, self.level = status, cfg, save, quests, owned, level
        self.market, self.prices, self.guide, self.made_of = None, {}, None, None
        self.job, self.route, self.options, self.chosen, self.stop = 0, None, None, 0, 0
        self.details, self.busy, self.cards, self.found, self.free = {}, set(), [], [], []
        self.all_left_out = False               # whether you opened the list of quests that are in no raid
        self.from_start = False                 # show the first raid when the next plan is ready
        self.opened, self.sent = set(), {}      # quests folded open | map -> quests this page switched off there
        self.spare = None                       # a Guide that was made for a recommendation
        self.lock = threading.Lock()            # the Guide remembers things: one thread at a time

        self.focus = QComboBox()
        self.focus.addItems(FOCUS)
        for n, tip in enumerate(FOCUS.values()):
            self.focus.setItemData(n, tip, Qt.ToolTipRole)
        self.focus.setCurrentText(cfg["guide_focus"])
        self.goal = QComboBox(editable=True, insertPolicy=QComboBox.NoInsert)
        self.goal.setMinimumWidth(250)
        self.goal.lineEdit().setPlaceholderText("Type the name of a quest")
        self.goal.completer().setCompletionMode(QCompleter.PopupCompletion)
        self.goal.completer().setFilterMode(Qt.MatchContains)
        self.raids = QSpinBox(minimum=1, maximum=12, value=cfg["guide_raids"])
        self.first = QComboBox()
        self.first.addItem(BEST)
        self.first.setToolTip("Which map to play first. The raids after it follow from that")
        self.more = deck(Button("Plan settings"), "settings")
        popover(self.more, self.settings())
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.tabs, self.tab_bar = QButtonGroup(self), QHBoxLayout()
        self.tab_bar.setSpacing(3)
        for n, (name, text) in enumerate((("raids", "Raids"), ("wishlist", "Priorities"), ("keys", "Items and keys"))):
            b = deck(Button(text, checkable=True, checked=n == 0), name)
            look(b, "tab")
            self.tabs.addButton(b, n)
            self.tab_bar.addWidget(b)
        bar.addLayout(self.tab_bar)
        bar.addStretch()
        for w in (QLabel("What matters:"), self.focus, self.goal):
            bar.addWidget(w)
        bar.addSpacing(6)
        bar.addWidget(self.more)
        self.marker = Slide(self.tabs, self)

        self.info = QLabel(wordWrap=True, textFormat=Qt.RichText)
        self.info.linkActivated.connect(self.link)
        self.stack = QStackedWidget()
        for page in (self.raids_page(), self.priority_page(), self.items_page()):
            self.stack.addWidget(page)
        self.tabs.idClicked.connect(self.stack.setCurrentIndex)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 4, 0, 0)
        box.addLayout(bar)
        box.addWidget(self.info)
        box.addWidget(self.stack, 1)

        self.later = QTimer(self, singleShot=True, interval=200)        # several changes, one calculation
        self.later.timeout.connect(self.calculate)
        self.focus.currentTextChanged.connect(self.setting)
        self.raids.valueChanged.connect(self.setting)
        self.first.currentTextChanged.connect(self.first_changed)
        self.goal.activated.connect(self.setting)
        self.goal.completer().activated.connect(lambda _: QTimer.singleShot(0, self.setting))
        quests.changed.connect(self.on_quests)
        self.computed.connect(self.on_computed)
        self.detailed.connect(self.on_detailed)
        self.goal.setVisible(cfg["guide_focus"] == "Aim for one quest")

    # ---- parts of the page
    def settings(self):
        c = self.cfg
        self.pace = QComboBox()
        self.pace.addItems(PACES)
        self.pace.setCurrentText(c["guide_pace"])
        self.most = QSpinBox(minimum=1, maximum=25, value=c["guide_most"])
        self.scavs = QSpinBox(minimum=0, maximum=60, value=c["guide_scavs"])
        self.pmcs = QSpinBox(minimum=0, maximum=30, value=c["guide_pmcs"])
        self.keys = QSpinBox(minimum=0, maximum=50_000_000, singleStep=50_000, groupSeparatorShown=True, suffix=" ₽",
                             value=c["guide_keys"])
        self.keys.setToolTip("Steps behind a dearer key are left out, until you tick the key under “Items and keys”")
        panel = QWidget()
        form = QFormLayout(panel)
        for text, w in (("Raids to plan", self.raids), ("Start on", self.first), ("How you move", self.pace), ("Quests in one raid, at most", self.most),
                        ("Scavs you usually kill in a raid", self.scavs),
                        ("PMCs you usually kill in a raid", self.pmcs), ("Buy keys up to", self.keys)):
            form.addRow(text, w)
        form.addRow(QLabel("<b>Maps you want to play</b>"))
        self.map_box, self.map_ticks = QVBoxLayout(), {}
        form.addRow(self.map_box)
        self.pace.currentTextChanged.connect(self.setting)
        for w in (self.most, self.scavs, self.pmcs, self.keys):
            w.valueChanged.connect(self.setting)
        return panel

    def raids_page(self):
        self.list = QVBoxLayout()
        self.list.setContentsMargins(0, 0, 6, 0)
        inside = QWidget()
        inside.setLayout(self.list)
        self.scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(inside)
        self.view = MapView()
        self.view.stop_picked.connect(self.show_stop)
        self.view.key_moved.connect(lambda way: self.show_stop(self.stop + way))
        self.view.key_closed.connect(lambda: self.show_stop(0))
        self.text = PlanPanel()
        self.text.above = self.text.part = "why"
        self.parts = Parts({"why": "Why this raid", "bring": "Bring", "route": "Route"})
        self.parts.picked.connect(self.text.show_part)
        self.text.stop_clicked.connect(self.show_stop)
        self.open_map = Button("Open this raid in Maps")
        self.open_map.setToolTip("Opens the map with only the quests of this raid switched on.\n"
                                 "There you can choose your spawn and exit, and enter the raid.")
        look(self.open_map, "main")
        self.open_map.clicked.connect(self.send)
        right = QWidget()
        box = QVBoxLayout(right)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.parts)
        box.addWidget(self.text, 1)
        box.addWidget(self.open_map)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        for w, wide in ((self.scroll, 340), (self.view, 700), (right, 410)):
            split.addWidget(w)
        self.scroll.setMinimumWidth(280)
        right.setMinimumWidth(320)
        split.setSizes([340, 720, 410])
        split.setStretchFactor(1, 1)
        return split

    def priority_page(self):
        self.tree = table("Quest", "Worth", "Later quests", "In raid", "Map", "Why",
                          widths=(400, 110, 95, 70, 230))
        self.tree.setProperty("selects", True)          # a click chooses it for the buttons above
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        self.tree.itemExpanded.connect(self.expanded)
        self.tree.itemCollapsed.connect(lambda i: self.opened.discard(i.data(0, Qt.UserRole)))
        self.tree.itemChanged.connect(self.step_ticked)
        self.tree.currentItemChanged.connect(lambda *_: self.tree_buttons())
        self.do_first, self.not_now = deck(Button("Do first", checkable=True), "priority"), Button("Not now", checkable=True)
        self.over, self.wiki = deck(Button("Quest completed"), "done"), deck(Button("Wiki page"), "link")
        self.do_first.setToolTip("Plan this quest as early as possible")
        self.not_now.setToolTip("Leave this quest out of all raids")
        self.over.setToolTip("Takes it off your list and adds the quests that open up")
        row = QHBoxLayout()
        for b, fn in ((self.do_first, lambda: self.pin(1)), (self.not_now, lambda: self.pin(-1)),
                      (self.over, self.complete), (self.wiki, self.open_wiki)):
            b.clicked.connect(lambda _=False, fn=fn: fn())
            row.addWidget(b)
        row.addWidget(QLabel("  Open a quest with the arrow to tick off steps and to fill in your kills so far."))
        row.addStretch()
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(row)
        box.addWidget(self.tree, 1)
        self.tree_buttons()
        return page

    def items_page(self):
        self.items = table("Item", "Amount", "Price", "For", "Known loose spots", widths=(430, 75, 120, 430))
        self.items.itemChanged.connect(self.have_ticked)
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(QLabel("Tick what you already have. Things in your last stash screenshot are marked green. "
                             "Prices are the cheapest option on the flea, for the whole amount."))
        box.addWidget(self.items, 1)
        return page

    # ---- data in
    def load(self, mode, market):
        """Call whenever the page is shown."""
        self.quests.load(mode)
        if market:
            self.set_market(market)
        elif self.market and self.market.mode != mode:
            self.market, self.prices = None, {}
        if self.quests.book:
            self.fill_choices()
            self.later.start()
        else:
            self.show_nothing("Loading quests…")

    def set_market(self, market):
        if market is not self.market:
            self.market, self.prices = market, {i.id: i.flea for i in market.items if i.flea}

    def show_market(self, market):
        self.set_market(market)
        self.later.start()

    def on_quests(self):
        """Other quests ticked, or a new list loaded."""
        if self.isVisible():
            self.fill_choices()
            self.later.start()

    def fill_choices(self):
        """Quests and maps to choose from; only made again for another game mode."""
        book = self.quests.book
        if not book or self.goal.property("mode") == book.mode and self.goal.property("size") == len(book.quests):
            return
        self.goal.setProperty("mode", book.mode)
        self.goal.setProperty("size", len(book.quests))
        for w in (self.goal, self.first):
            w.blockSignals(True)
        self.goal.clear()
        for q in sorted(book.quests, key=lambda q: q.name):
            self.goal.addItem(q.name, q.id)
        self.goal.setCurrentIndex(self.goal.findData(self.cfg["guide_goal"].get(book.mode, "")))
        old = self.first.currentText()
        self.first.clear()
        self.first.addItems([BEST, *book.places])
        self.first.setCurrentText(old)
        for w in (self.goal, self.first):
            w.blockSignals(False)
        for tick in self.map_ticks.values():
            tick.deleteLater()
        self.map_ticks = {}
        for name in book.places:
            tick = self.map_ticks[name] = Check(name, checked=name not in self.cfg["guide_avoid"])
            tick.toggled.connect(self.setting)
            self.map_box.addWidget(tick)

    def setting(self, *_):
        self.goal.setVisible(self.focus.currentText() == "Aim for one quest")
        self.cfg.update(guide_focus=self.focus.currentText(), guide_raids=self.raids.value(),
                        guide_most=self.most.value(), guide_pace=self.pace.currentText(),
                        guide_scavs=self.scavs.value(), guide_pmcs=self.pmcs.value(), guide_keys=self.keys.value())
        if self.map_ticks:
            self.cfg["guide_avoid"] = [n for n, t in self.map_ticks.items() if not t.isChecked()]
        n = self.goal.findText(self.goal.currentText(), Qt.MatchFixedString)
        if self.quests.mode and n >= 0:
            self.cfg["guide_goal"][self.quests.mode] = self.goal.itemData(n)
        self.save()
        self.later.start()

    def first_changed(self):
        self.chosen = 0                         # show the raid on the new map
        self.from_start = True
        self.later.start()

    def mine(self, what, empty=dict):
        """Pins, kill counts and things you have: each game mode has its own."""
        return self.cfg[what].setdefault(self.quests.mode, empty())

    def settings_now(self):
        c, first = self.cfg, self.first.currentText()
        return Options(c["guide_focus"], c["guide_goal"].get(self.quests.mode, ""), c["guide_raids"], c["guide_most"], c["guide_pace"],
                       c["guide_scavs"], c["guide_pmcs"], self.level(), frozenset(c["guide_avoid"]),
                       first if first != BEST else "", dict(self.mine("guide_pins")), dict(self.mine("guide_counts")),
                       frozenset(self.mine("guide_have", list)) | self.owned(), self.prices, c["guide_keys"])

    def recommend(self, place, steps, tell):
        """Which of your quests make one good raid on this map. steps: finished ones
        tell: called from another thread with (Raid or None, error)"""
        book, o = self.quests.book, self.settings_now()
        active, done = (frozenset(self.quests.saved(k)) for k in ("quests_active", "quests_done"))

        def work():
            try:
                with self.lock:
                    guide = self.guide if self.guide and self.guide.book is book else self.spare
                    if not guide or guide.book is not book:
                        guide = self.spare = Guide(book)
                    raid = guide.recommend(place, active, done, frozenset(steps), o)
                tell(raid, "")
            except Exception as error:
                tell(None, str(error) or repr(error))
        threading.Thread(target=work, daemon=True).start()

    # ---- thinking
    def calculate(self):
        book = self.quests.book
        if not book or not self.isVisible():
            return
        active, done, steps = (frozenset(self.quests.saved(k)) for k in ("quests_active", "quests_done", "quests_steps"))
        if not active:
            self.made_of = None
            self.show_nothing("Press “Sync quests” to get them from the game's logs, or tick them yourself. The guide then plans your raids. "
                              "<a style='color:#5eb3ff' href='quests'>Open the quest list</a>")
            return
        o = self.settings_now()
        made_of = book, active, done, steps, o, self.market
        if made_of == self.made_of:             # only came back to this page
            return
        self.made_of = made_of
        self.job += 1
        job, market = self.job, self.market
        if self.route is None:
            self.info.setText("<b>Working out your raids…</b>")

        def work():
            try:
                with self.lock:
                    if job != self.job:         # already out of date
                        return
                    guide = next((g for g in (self.guide, self.spare) if g and g.book is book), None) or Guide(book)
                    route = guide.route(active, done, steps, o)
                    needs = guide.needs(active, steps, o, market)
                    result = guide, o, route, needs, guide.without_raid(active, steps, o, market)
                self.computed.emit(job, result, "")
            except Exception as error:
                self.computed.emit(job, None, str(error) or repr(error))
        threading.Thread(target=work, daemon=True).start()

    def show_nothing(self, text):
        self.job += 1                           # what is still being worked out is for something else
        self.route = None
        self.info.setText(f"<span style='font-size:17px'><b>Quest Guide</b></span><br>{text}")
        self.stack.setEnabled(False)
        self.fill_cards()
        self.text.say("")
        self.tree.clear()
        self.items.clear()

    def on_computed(self, job, result, error):
        if job != self.job:
            return
        if error:
            self.made_of = None
            self.show_nothing("Could not plan your raids: " + e(error))
            return
        old = self.route.raids[self.chosen] if self.route and not self.from_start and self.chosen < len(self.route.raids) else None
        self.guide, self.options, self.route, self.found, self.free = result
        self.details, self.busy, self.from_start = {}, set(), False
        self.stack.setEnabled(True)
        same = old and next((n for n, r in enumerate(self.route.raids) if (r.place, r.quests) == (old.place, old.quests)), 0)
        self.fill_info()
        self.fill_cards()
        self.fill_tree()
        self.fill_items()
        self.select(same or 0)

    # ---- raids
    def fill_info(self):
        r, o = self.route, self.options
        won, opened = sum(len(x.finishes) for x in r.raids), sum(len(x.opens) for x in r.raids)
        text = "<span style='font-size:17px'><b>"
        if r.raids:
            hours = r.minutes / 60
            text += (f"{len(r.raids)} raid{'s' * (len(r.raids) != 1)}, about {hours:.1f} hours: {won} "
                     f"quest{'s' * (won != 1)} finished, {opened} new one{'s' * (opened != 1)} opened</b></span>"
                     + (f" &nbsp;{small(f'{r.xp:,} XP and {r.money:,} ₽ in rewards')}" if r.xp or r.money else ""))
        else:
            text += "No raid to plan</b></span><br>None of your quests has something to do on the maps you want to play."
        if r.path_note:
            text += f"<br><span style='color:#f5c542'>{e(r.path_note)}</span>"
        elif r.path:
            active = set(self.quests.saved("quests_active"))
            text += "<br>Way to your goal: " + " → ".join(
                f"<b style='color:#f5c542'>{e(q.name)}</b>" if q.id in active else e(q.name) for q in r.path[:12]) \
                + (f" → … ({len(r.path)} quests)" if len(r.path) > 12 else "")
        if not self.market:
            text += "<br>" + small("No prices yet, so expensive keys are not left out.")
        self.info.setText(text)
        self.info.setToolTip("Times and kills are estimates. You can set your own pace and kills under Plan settings.")

    def fill_cards(self):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        self.cards = []
        self.open_map.setEnabled(bool(self.route and self.route.raids))
        if not self.route:
            return
        for n, raid in enumerate(self.route.raids):
            card = RaidCard(n, raid)
            card.clicked.connect(self.select)
            self.cards.append(card)
            self.list.addWidget(card)
        extra = []
        first = self.route.raids[0].place if self.route.raids else ""
        rest = [(p, s) for p, s in self.route.others if p != first][:5]
        if rest:
            extra.append("<b>Rather start somewhere else?</b><br>" + "<br>".join(
                f"<a style='color:#5eb3ff' href='map:{e(p)}'>{e(p)}</a> {small(f'{100 * s:.0f}% as good')}" for p, s in rest))
        if self.first.currentText() != BEST:
            extra.append("<a style='color:#5eb3ff' href='map:'>Let the guide choose the first map</a>")
        if self.route.left_out:
            extra.append(
                "<b>Not in any raid</b> &nbsp;<a style='color:#5eb3ff' href='left'>Hide</a><br>" + "<br>".join(
                f"{e(q.name)}: {small(e(why))}" for q, why in self.route.left_out) if self.all_left_out else
                f"<b>Not in any raid:</b> {len(self.route.left_out)} quest{'s' * (len(self.route.left_out) != 1)} &nbsp;<a style='color:#5eb3ff' href='left'>Show</a>")
        if extra:
            label = QLabel("<br><br>".join(extra), wordWrap=True, textFormat=Qt.RichText)
            label.setContentsMargins(6, 8, 6, 8)
            label.linkActivated.connect(self.link)
            self.list.addWidget(label)
        self.list.addStretch()

    def link(self, to):
        if to == "quests":
            self.quests_wanted.emit()
        elif to == "left":
            self.all_left_out = not self.all_left_out
            self.fill_cards()
            for card in self.cards:
                card.select(card.n == self.chosen)
                if card.n in self.details:
                    card.show_time(self.details[card.n][1])
        elif to.startswith("map:"):
            self.first.setCurrentText(to[4:] or BEST)

    def select(self, n):
        self.stop = 0
        self.chosen = n
        for card in self.cards:
            card.select(card.n == n)
        if not self.cards:
            self.text.say("")
            return
        raid = self.route.raids[n]
        self.view.open(raid.place.lower().replace(" ", "-"))
        self.view.show_plan(Plan(), [], None)
        if n in self.details:
            self.show_detail()
            return
        self.text.say("<h3>Working out the route…</h3>")
        if n in self.busy:
            return
        self.busy.add(n)
        job, guide, o, have = self.job, self.guide, self.options, self.options.have
        wanted = {i: x.text for x in self.found if x.kind == "find" and len(x.ids) <= 12
                  and not set(x.goals) <= have for i in x.ids}

        def work():
            try:
                with self.lock:
                    detail = guide.detail(raid, wanted, o)
                self.detailed.emit(job, n, detail, "")
            except Exception as error:
                self.detailed.emit(job, n, None, str(error) or repr(error))
        threading.Thread(target=work, daemon=True).start()

    def on_detailed(self, job, n, detail, error):
        if job != self.job:
            return
        self.busy.discard(n)
        if error:
            if n == self.chosen:
                self.text.say("<b>Could not make a route</b><br>" + e(error))
            return
        self.details[n] = detail
        self.cards[n].show_time(detail[1])
        if n == self.chosen:
            self.show_detail()

    def show_stop(self, n):
        plan = self.details[self.chosen][0] if self.chosen in self.details else None
        if plan and 0 <= n <= len(plan.stops):
            self.stop = n
            self.draw_map(plan)
            if n:
                self.view.setFocus()
                self.view.reveal(plan.stops[n - 1].spot, 0)

    def draw_map(self, plan):
        raid = self.route.raids[self.chosen]
        self.view.show_plan(plan, self.quests.book.places[raid.place].exits, None, self.stop, raid.steps, asks=self.quests.book.places[raid.place].asks)
        for m in self.view.marks:               # exits are chosen in Maps, not here
            if getattr(m, "kind", "") == "exit":
                m.setToolTip("")

    def show_detail(self):
        plan, minutes, loot, bosses = self.details[self.chosen]
        raid, o, book = self.route.raids[self.chosen], self.options, self.quests.book
        self.draw_map(plan)
        for key, name, n in (("bring", "Bring", len(packing(plan))), ("route", "Route", len(plan.stops))):
            self.parts.buttons[key].setText(f"{name}  {n}" if n else name)
        line = "<p style='margin:3px 0'>{}</p>".format
        stops = lambda ns: f"stop{'s' * (len(ns) != 1)} " + ", ".join(
            f"<a style='color:#5eb3ff;text-decoration:none' href='#{n}'>{n}</a>" for n in ns[:6]) + "…" * (len(ns) > 6)
        out = [f"<h2 style='margin-bottom:2px'>Raid {self.chosen + 1}: {e(raid.place)}</h2>",
               line(small(f"About {minutes:.0f} of {book.places[raid.place].minutes} minutes"))]
        if self.chosen:
            out.append(line(small("This assumes that the raids before it went as planned.")))
        key = self.guide.entry.get(raid.place)
        if key:
            out.append(line(f"<b>To get in:</b> {e(book.any_of(key))}"))
        if raid.hours:
            who = [q for q in raid.quests if any(hours_of(g) for g in q.goals)]
            out.append(line(f"<b style='color:#5eb3ff'>Go in between {clock(raid.hours)}</b> in-game time, for {names(who)}"))
        for q in raid.chains:
            out.append(line(f"<b style='color:#5eb3ff'>Take the transit:</b> {e(q.name)} goes on to "
                            f"{e(', '.join(m for m in q.maps if m != raid.place))} in the same raid"))

        for title, quests in (("Finishes", raid.finishes), ("Finishes, once you hand in the items", raid.hand_in)):
            if quests:
                out.append(line(f"<b style='color:#70d67a'>{title}:</b> {names(quests)}"))
        for q, left in raid.moves:
            out.append(line(f"<b style='color:#f5c542'>Progress:</b> {e(q.name)} {small(e(left))}"))
        path = {q.id for q in self.route.path}
        key_quests = sorted((q for q in raid.quests if len(self.guide.later[q.id]) >= 5), key=lambda q: -len(self.guide.later[q.id]))
        if key_quests:
            out.append(line("<b>Important:</b> " + ", ".join(
                f"{e(q.name)} {small(f'{len(self.guide.later[q.id])} later quests')}" for q in key_quests[:3])))
        if path & {q.id for q in raid.quests}:
            out.append(line("<b>On the way to your goal:</b> " + names(q for q in raid.quests if q.id in path)))

        if raid.kills:
            out.append("<h3>Kills</h3>")
            for q, g, left, expected in raid.kills:
                chance = f"about {100 * expected:.0f}% chance" if expected < 0.95 else \
                    f"{math.ceil(left)} to go, expect about {expected:.0f}"
                out.append(line(f"• {e(g.text)}<br>{small(f'{e(q.name)}: {chance}')}"))
            if len(raid.guns) > 1:
                out.append(line(small("This quest needs two weapons. Share your kills between them.")))
        if loot or bosses:
            out.append("<h3>Look out for</h3>")
            for name, chance, near in bosses:
                out.append(line(f"<b style='color:#e45c5c'>{e(name)}</b> {small(f'{100 * chance:.0f}% to be on the map, can be near')} {stops(near)}"))
            for name, near in loot:
                out.append(line(f"<b>{e(name)}</b> {small('may lie near')} {stops(near)}"))

        below = []
        if raid.opens:
            below.append("<h3>Opens after this raid</h3>")
            for q, note in raid.opens:
                below.append(line(f"• <b>{e(q.name)}</b> {small(e(q.trader + (f', {note}' if note else '')))}"))
        self.text.show_plan(plan, set(o.have), False, "", "".join(out), "".join(below), " you have it")
        self.text.verticalScrollBar().setValue(0)

    def send(self):
        raid = self.route.raids[self.chosen]
        ids = {q.id for q in raid.quests}
        off = self.cfg["quests_off"].get(self.quests.mode, {}).get(raid.place, [])
        active = self.quests.active()
        new = {q.id for q in self.quests.book.quests if q.id in active and q.id not in ids
               and (raid.place in q.maps or not q.maps)}
        if not ids & active:
            self.status("You do not have the quests of this raid yet: they open in the raids before it.")
            return
        if off and set(off) != new and set(off) != self.sent.get(raid.place):
            answer = QMessageBox.question(
                self, "Open this raid in Maps",
                f"You switched some quests off yourself on {raid.place}. Replace that with the choice of the guide?")
            if answer != QMessageBox.Yes:
                return
        self.sent[raid.place] = new
        self.wanted.emit(raid.place, ids)

    # ---- priorities
    def fill_tree(self):
        r, t = self.route, self.tree
        at, current = t.verticalScrollBar().value(), t.currentItem()
        current = current and self.quest_of(current)
        t.blockSignals(True)
        t.clear()
        raid_of = {}
        for n, raid in enumerate(r.raids, 1):
            for q in raid.quests:
                raid_of.setdefault(q.id, []).append(n)
        pins, path = self.options.pins, {q.id for q in r.path}
        order = sorted(r.worth, key=lambda i: (-pins.get(i, 0), -r.worth[i], self.guide.by_id[i].name))
        for i in order:
            q, pin = self.guide.by_id[i], pins.get(i, 0)
            later = len(self.guide.later[i])
            item = QTreeWidgetItem(t, [
                "✕ " * (pin < 0) + q.name, "not now" if pin < 0 else f"{r.worth[i]}", str(later or ""),
                ", ".join(map(str, raid_of.get(i, []))), ", ".join(q.maps) or "any", self.guide.why(q, self.options, path)])
            if pin > 0:
                item.setIcon(0, icon("priority"))
            item.setData(0, Qt.UserRole, i)
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            item.setToolTip(0, f"{q.trader}\n" + "\n".join("• " + g.text for g in q.goals))
            for col in (4, 5):
                item.setToolTip(col, item.text(col))
            item.setForeground(0, DIM if pin < 0 else GOLD if pin > 0 or r.worth[i] >= 60 else QBrush())
            item.setForeground(3, GREEN)
            if i in self.opened:
                self.expanded(item)
                item.setExpanded(True)
            if i == current:
                t.setCurrentItem(item)
        t.blockSignals(False)
        t.verticalScrollBar().setValue(at)
        self.tree_buttons()

    def expanded(self, item):
        """The steps of a quest are only made when it is folded open."""
        i = item.data(0, Qt.UserRole)
        self.opened.add(i)
        if item.childCount() or i not in self.guide.by_id:
            return
        finished, counts = set(self.quests.saved("quests_steps")), self.mine("guide_counts")
        blocked = self.tree.blockSignals(True)
        for g in self.guide.by_id[i].goals:
            line = QTreeWidgetItem(item, [g.text])
            line.setData(0, Qt.UserRole + 1, g.id)
            line.setCheckState(0, Qt.Checked if g.id in finished else Qt.Unchecked)
            line.setForeground(0, SOFT)
            line.setToolTip(0, g.text)
            if g.raw["type"] == "shoot" and count_of(g) > 1 and g.id not in finished:
                spin = Spin(minimum=0, maximum=count_of(g), value=int(counts.get(g.id, 0)), suffix=f" / {count_of(g)}")
                spin.setFocusPolicy(Qt.StrongFocus)
                spin.setKeyboardTracking(False)
                spin.setToolTip("How many you have so far, as the game shows it")
                spin.valueChanged.connect(lambda n, goal=g.id: self.counted(goal, n))
                self.tree.setItemWidget(line, 1, spin)
        self.tree.blockSignals(blocked)

    def counted(self, goal, n):
        counts = self.mine("guide_counts")
        if n:
            counts[goal] = n
        else:
            counts.pop(goal, None)
        self.save()
        self.later.start(900)           # time to click on without the list being made again
        self.later.setInterval(200)

    def step_ticked(self, item, col):
        goal = item.data(0, Qt.UserRole + 1)
        if col or not goal:
            return
        steps = self.quests.saved("quests_steps")
        if item.checkState(0) == Qt.Checked:
            if goal not in steps:
                steps.append(goal)
        elif goal in steps:
            steps.remove(goal)
        self.changed_quests()

    def changed_quests(self):
        """The Maps page shows the same quests."""
        self.save()
        self.quests.fill()
        QTimer.singleShot(0, self.quests.changed.emit)      # after the click is over: the lists are made again

    def quest_of(self, item):
        while item and item.parent():
            item = item.parent()
        return item.data(0, Qt.UserRole) if item else None

    def current(self):
        return self.quest_of(self.tree.currentItem())

    def tree_buttons(self):
        i = self.current()
        pin = self.mine("guide_pins").get(i, 0) if i and self.quests.mode else 0
        for b in (self.do_first, self.not_now, self.over, self.wiki):
            b.setEnabled(bool(i))
        self.do_first.setChecked(pin == 1)
        self.not_now.setChecked(pin == -1)

    def tree_menu(self, at):
        item = self.tree.itemAt(at)
        if not item:
            return
        self.tree.setCurrentItem(item)
        menu = QMenu(self)
        for b in (self.do_first, self.not_now, self.over, self.wiki):
            action = menu.addAction(b.text(), b.click)
            action.setCheckable(b.isCheckable())
            action.setChecked(b.isChecked())
        menu.exec(self.tree.viewport().mapToGlobal(at))

    def pin(self, way):
        i, pins = self.current(), self.mine("guide_pins")
        if pins.get(i) == way:
            del pins[i]
        else:
            pins[i] = way
        self.tree_buttons()
        self.save()
        self.later.start()

    def open_wiki(self):
        link = self.guide.by_id[self.current()].link
        if link.startswith("https://"):
            QDesktopServices.openUrl(link)
        else:
            self.status("This quest has no wiki page.")

    def complete(self):
        i = self.current()
        q = self.guide.by_id[i]
        found, failed = self.quests.book.unlocked([i], self.quests.active(), self.quests.saved("quests_done"), self.level())
        new, unsure = [x for x, sure, _ in found if sure], [x for x, sure, _ in found if not sure]
        text = f"Did you complete “{q.name}” in the game?"
        if new:
            text += "\n\nAdded to your list: " + ", ".join(x.name for x in new)
        if failed:
            text += "\n\nFailed by this, taken off your list: " + ", ".join(x.name for x in failed)
        if unsure:
            text += "\n\nMay open too, tick them in Maps if you have them: " + ", ".join(x.name for x in unsure[:8])
        if QMessageBox.question(self, "Quest completed", text) != QMessageBox.Yes:
            return
        self.quests.store([i], [x.id for x in new], [x.id for x in failed])
        self.status(f"“{q.name}” completed, {len(new)} new quest{'s' * (len(new) != 1)} added.")
        self.changed_quests()

    # ---- items
    def fill_items(self):
        t, seen, have = self.items, self.owned(), set(self.mine("guide_have", list))
        at = t.verticalScrollBar().value()
        folded = {t.topLevelItem(n).data(0, Qt.UserRole + 2) for n in range(t.topLevelItemCount())
                  if not t.topLevelItem(n).isExpanded()}
        t.blockSignals(True)
        t.clear()
        parts = {k: [n for n in self.found if n.kind == k] for k in GROUPS if k != "done"}
        rows = {"done": [(q, left, cost) for q, left, cost in self.free if cost is not None], **parts}
        for kind, (title, tip) in GROUPS.items():
            if not rows[kind]:
                continue
            group = QTreeWidgetItem(t, [f"{title} ({len(rows[kind])})", "", "", tip])
            group.setData(0, Qt.UserRole + 2, kind)
            font = group.font(0)
            font.setBold(True)
            group.setFont(0, font)
            group.setForeground(0, GOLD)
            group.setForeground(3, DIM)
            if kind == "done":
                for q, left, cost in rows[kind]:
                    item = QTreeWidgetItem(group, [q.name, "", f"{cost:,} ₽" if cost else "free",
                                                   "; ".join(g.text for g in left) or "Hand it in"])
                    item.setToolTip(3, item.text(3))
            else:
                for n in rows[kind]:
                    owned = bool(seen & set(n.ids))
                    price = f"{n.price:,} ₽" if n.price else "" if kind in ("find", "later") or not self.market else "not on flea"
                    item = QTreeWidgetItem(group, [n.text, str(n.count) if kind != "key" else "", price, ", ".join(n.quests), n.where])
                    item.setData(0, Qt.UserRole, n.goals)
                    item.setCheckState(0, Qt.Checked if set(n.goals) <= have or kind == "key" and set(n.goals) & have else Qt.Unchecked)
                    if owned:
                        item.setForeground(0, GREEN)
                    item.setToolTip(0, n.text + ("\nIn your last screenshot" if owned else ""))
                    item.setToolTip(3, item.text(3))
            group.setExpanded(kind not in folded)
        t.blockSignals(False)
        t.verticalScrollBar().setValue(at)

    def have_ticked(self, item, col):
        goals = item.data(0, Qt.UserRole)
        if col or not goals:
            return
        have = self.mine("guide_have", list)
        on = item.checkState(0) == Qt.Checked
        have[:] = [i for i in have if i not in goals] + (list(goals) if on else [])
        self.save()
        self.later.start()
