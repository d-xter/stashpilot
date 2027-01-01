"""The StashPilot window: the home screen, stash screenshots, and the pages for maps, deals and quests."""
import copy
import ctypes
import html
import json
import os
import sys
import threading
import time

import cv2
import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFileDialog, QFormLayout, QFrame, QGraphicsScene, QHeaderView,
                               QGraphicsView, QHBoxLayout,
                               QLabel, QMainWindow, QMessageBox, QProgressBar, QSlider,
                               QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..core import needs, scan, update
from ..paths import ROOT
from . import theme
from .flips_page import FlipsPage
from .group_page import Group, GroupPage
from .guide_page import GuidePage
from .help import HelpButton, HelpPanel
from .hideout_page import HideoutPage
from .guns_page import GunsPage
from .home_page import SECTIONS, VIEWS, HomePage, section_of
from ..core.keys import KeyGuide, short_maps
from ..core.loot import BEST
from .maps_page import MapsPage
from .motion import Button, Flow, Shy, Slide, Switch, confirm, enliven, popover, veil
from .notice import Notice, Profile
from .quest_sync import SyncButton
from .tour import Step, Tour
from .update import Updates
from ..core.prices import MODES, TTL, Market, age, downloaded

SETTINGS = ROOT / "settings.json"
DEFAULTS = {"mode": "PvP", "edition": "Standard", "threshold": 10000, "level": 79, "skip_wishlist": True, "dogtags": True, "view": "home", "last": {},
            "keep": [], "keys_maps": [], "ammo_damage": 0, "ammo_pen": 40, "ammo_both": True, "ammo_flesh": False,
            "quests_list": False, "quests_show": "open",
            "quests_active": {}, "quests_steps": {}, "map_ticks": {}, "quests_done": {}, "quests_off": {}, "raid": None, "shots_folder": "", "use_transits": False,
            "quests_synced": {}, "logs_folder": "",
            "flip_least": 2000, "flip_hours": "6 hours", "flip_earlier": True, "flip_worn": False,
            "guide_focus": "Balanced", "guide_goal": {}, "guide_raids": 5, "guide_most": 8, "guide_pace": "Normal",
            "guide_scavs": 6, "guide_pmcs": 3, "guide_keys": 500_000, "guide_avoid": [],
            "guide_pins": {}, "guide_counts": {}, "guide_have": {},
            "hideout": {}, "hideout_skip": {}, "mark_hideout": True, "mark_quest": True,
            "trader_levels": {}, "guns_flea": False, "guns_barters": False, "guns_tab": "best", "guns_aim": "Meta",
            "guns_sight": "", "guns_silenced": False, "guns_sighted": False, "guns_rounds": 0, "guns_budget": 0,
            "loot_show": [], "loot_docs_off": [], "loot_item": "", "loot_route": False, "loot_only": False, "loot_extra": 10,
            "group": None, "group_name": "", "group_shared": True, "group_accept": True,
            "tour_seen": False, "notice_seen": False, "profile_set": False, "update_asked": ""}
PRICED = ("trader", "flea", "ammo", "keys", "flips", "hideout", "guns")        # views where prices matter
PAGES = ("home", "maps", "flips", "hideout", "guide", "group", "guns")     # views that do not show the screenshot
LABELS = {"trader": "Sell to trader", "noprice": "No flea price", "later": "Keep for flea", "flea": "Flea", "none": "Can't sell", "keep": "Keep",
          "hideout": "Needed for hideout", "quest": "Needed for quest",
          "gun": "Check gun", "key": "Key", "unknown": "Check"}
ORDER = list(LABELS)
HEADERS = ["Item", "Do", "Trader pays", "Flea price", "Flea after fee", "Extra on flea", "Note"]
AMMO_HEADERS = ["Ammo", "Do", "Trader pays", "Stacks", "Rounds", "Damage", "Pen.", "Note"]
KEY_HEADERS = ["Key", "Map", "Use", "Your quests", "Quests", "Opens", "Behind the lock", "Flea price"]
KEY_ORDER = ["loot", "both", "quest", "access", "unknown", "poor", "done", "nolock"]
QUEST_STATES = {"mine": "You have", "new": "Not started", "done": "Completed", None: "Not known"}


class ImageView(QGraphicsView):
    """Fits the picture to the window until you zoom. Wheel zooms, dragging moves."""

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)    # drag to move instead
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setAcceptDrops(False)      # let the window handle dropped files
        self.hint = self.scene().addText(
            "Take a screenshot with Win+Shift+S, then press Ctrl+V here.\n"
            "You can also drop an image file on this window.")
        self.hint.setDefaultTextColor(theme.SOFT)
        self.item, self.fitted = None, True

        self.panel = theme.look(QFrame(self), "float")      # "please wait" / error box on top of the picture
        self.title = QLabel(alignment=Qt.AlignCenter)
        self.title.setStyleSheet("font-size: 20px; font-weight: bold")
        self.step = QLabel(alignment=Qt.AlignCenter, wordWrap=True)
        self.step.setStyleSheet("font-size: 14px")
        self.bar = QProgressBar(maximum=0, textVisible=False)       # 0 = keeps moving
        self.bar.setFixedHeight(10)
        box = QVBoxLayout(self.panel)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(12)
        for part in (self.title, self.bar, self.step):
            box.addWidget(part)
        self.panel.hide()

    def show_panel(self, title, step, busy=True):
        self.title.setText(title)
        self.step.setText(step)
        self.bar.setVisible(busy)
        self.panel.show()
        self.place_panel()

    def place_panel(self):
        w = min(400, self.width() - 20)
        self.panel.setFixedWidth(max(w, 200))
        self.panel.adjustSize()
        self.panel.move((self.width() - self.panel.width()) // 2,
                        (self.height() - self.panel.height()) // 2)

    def pixmap(self):
        return self.item.pixmap()

    def show_image(self, pixmap):
        same = self.item is not None and self.pixmap().size() == pixmap.size()
        if self.item is None:
            self.scene().clear()
            self.item = self.scene().addPixmap(pixmap)
            self.item.setTransformationMode(Qt.SmoothTransformation)
        else:
            self.item.setPixmap(pixmap)
        self.scene().setSceneRect(self.item.boundingRect())
        if not same:                    # keep the zoom when only settings changed
            self.fit()

    def fit(self):
        self.fitted = True
        if self.item:
            self.fitInView(self.item, Qt.KeepAspectRatio)

    def zoom(self, factor):
        if self.item:
            new = self.transform().m11() * factor
            if 0.1 <= new <= 8:
                self.fitted = False
                self.scale(factor, factor)

    def actual_size(self):
        if self.item:
            self.fitted = False
            self.resetTransform()

    def wheelEvent(self, e):
        self.zoom(1.2 if e.angleDelta().y() > 0 else 1 / 1.2)

    def mouseDoubleClickEvent(self, e):
        self.fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fitted:
            self.fit()
        self.place_panel()


class Window(QMainWindow):
    scanned = Signal(int, object, object, str)      # job, image, results, error
    status = Signal(str)
    refreshed = Signal(object, str)     # new prices, error
    guided = Signal(object, str)        # KeyGuide, error

    def __init__(self):
        super().__init__()
        self.setWindowTitle("StashPilot")
        self.resize(1500, 950)
        self.setAcceptDrops(True)
        try:
            self.cfg = {**copy.deepcopy(DEFAULTS), **json.loads(SETTINGS.read_text("utf8"))}
        except (OSError, ValueError):
            self.cfg = copy.deepcopy(DEFAULTS)
        old = {key: self.cfg.pop(key, None) for key in ("way_loot", "way_detour", "loot_what", "loot_box", "loot_minutes", "loot_quests")}
        if old["way_loot"]:                     # until 1.6 loot on the way was a setting of the route
            self.cfg.update(loot_show=list(BEST) if old["way_loot"] == "money" else [old["way_loot"]], loot_route=True,
                            loot_extra={"Small detour": 3, "Big detour": 15}.get(old["way_detour"], 7))
        last = {key: v for key, v in self.cfg["last"].items() if section_of(v) == key}     # section -> last view
        if self.cfg["view"] in VIEWS:           # closed there
            last[section_of(self.cfg["view"])] = self.cfg["view"]
        self.cfg.update(view="home", last=last)
        self.scan_view = last.get("stash", "trader")    # the one to show a new screenshot in
        if self.scan_view in PAGES:
            self.scan_view = "trader"
        if self.cfg["mode"] not in MODES:
            self.cfg["mode"] = "PvP"
        self.img = self.pic = None
        self.results, self.job, self.scanner = None, 0, None     # None: nothing to show yet
        self.rows, self.prices = [], None       # prices: the Market now in use
        self.lock = threading.Lock()
        self.no_guide = None                # the scan that key info was already asked for
        self.guide, self.guide_busy = None, False       # what keys are for, loaded when needed

        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.mode.setCurrentText(self.cfg["mode"])
        self.threshold = QSpinBox(maximum=10_000_000, singleStep=1000, groupSeparatorShown=True,
                                  suffix=" ₽", value=self.cfg["threshold"])
        self.threshold.setFixedWidth(104)
        self.level = QSpinBox(minimum=1, maximum=79, value=self.cfg["level"])
        self.fresh = not SETTINGS.exists()      # the very first start
        self.edition = QComboBox()
        for n, (name, (full, _)) in enumerate(needs.EDITIONS.items()):
            self.edition.addItem(name)
            self.edition.setItemData(n, full, Qt.ToolTipRole)
        self.edition.setCurrentText(self.cfg["edition"])
        self.wish = Switch("Keep what is on my wishlist", checked=self.cfg["skip_wishlist"])
        self.wish.setToolTip("Keep the items that have a blue frame in the game")
        self.tags = Switch("Show dogtags", checked=self.cfg["dogtags"])
        self.tags.setToolTip("Turn off to leave dogtags out of the result")
        self.scan_bar = QWidget()               # only for the views that show the screenshot
        bar = QHBoxLayout(self.scan_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(4)
        self.marks = {}
        for kind, text in (("hideout", "Keep what my hideout needs"), ("quest", "Keep what my quests need")):
            b = self.marks[kind] = Switch(text, checked=self.cfg["mark_" + kind])
            b.setToolTip("Keep what your hideout still needs. Set your levels in Hideout, under Build." if kind == "hideout" else
                         "Keep what the quests you did not complete still ask for, also later ones.\n"
                         "Press Sync quests at the top first.")
            b.toggled.connect(self.refresh)
        rules = QWidget()
        inside = QVBoxLayout(rules)
        inside.setContentsMargins(14, 12, 14, 12)
        inside.setSpacing(11)
        for w in (*self.marks.values(), self.wish, self.tags):
            inside.addWidget(w)
        self.flea_rule = QWidget()
        line = QHBoxLayout(self.flea_rule)
        line.setContentsMargins(0, 2, 0, 0)
        line.addWidget(QLabel("Sell on the flea if it earns at least"))
        line.addWidget(self.threshold)
        line.addWidget(QLabel("more"))
        inside.addWidget(self.flea_rule)
        self.rules = theme.deck(Button("What to keep"), "settings")
        popover(self.rules, rules)
        self.copier = self.action("Copy result", "copy", self.copy)
        bar.addWidget(self.action("New scan (Ctrl+V)", "paste", self.paste))
        bar.addWidget(self.action("Open a picture", "open", self.open))
        bar.addStretch()
        for w in (self.copier, self.action("Save result", "save", self.save), self.rules):
            bar.addWidget(w)

        self.view = ImageView()
        area = QWidget()
        left = QVBoxLayout(area)
        left.setContentsMargins(0, 0, 0, 0)
        self.ammo_bar = QWidget()
        sliders = QHBoxLayout(self.ammo_bar)
        sliders.setContentsMargins(4, 2, 4, 2)
        self.damage = self.slider(sliders, "Flesh damage", 200, self.cfg["ammo_damage"])
        self.damage.setToolTip("Damage of one shot. Buckshot counts all pellets together.")
        self.both = QComboBox()
        self.both.addItems(["and", "or"])
        self.both.setCurrentIndex(0 if self.cfg["ammo_both"] else 1)
        self.both.setToolTip("and: keep ammo that reaches both values\n"
                             "or: keep ammo that reaches at least one of them")
        sliders.addWidget(self.both)
        self.pen = self.slider(sliders, "Penetration", 80, self.cfg["ammo_pen"])
        self.flesh = Switch("Keep best flesh ammo", checked=self.cfg["ammo_flesh"])
        self.flesh.setToolTip("Also keep the round with the highest flesh damage in its calibre,\n"
                              "even if it does not reach the sliders")
        sliders.addWidget(self.flesh)
        left.addWidget(self.ammo_bar)
        self.key_bar, self.key_maps = QWidget(), {}     # {map: its button}, "" for all of them
        Flow(self.key_bar)
        self.key_bar.hide()
        left.addWidget(self.key_bar)
        left.addWidget(self.view, 1)
        zoom = QHBoxLayout()
        for text, fn in (("Fit", self.view.fit),
                         ("−", lambda: self.view.zoom(1 / 1.25)),
                         ("+", lambda: self.view.zoom(1.25))):
            b = Button(text)
            b.clicked.connect(lambda _=False, fn=fn: fn())
            zoom.addWidget(b)
        self.view.setToolTip("Scroll to zoom, drag to move, double-click to fit")
        zoom.addStretch()
        left.addLayout(zoom)
        self.table = QTableWidget(0, 7)
        self.table.setWordWrap(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.set_columns(self.scan_view)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setToolTip("Double-click an item to always keep it, or to undo that")
        self.table.cellDoubleClicked.connect(self.toggle_keep)
        self.total = QLabel(wordWrap=True)
        side = QWidget()
        box = QVBoxLayout(side)
        box.addWidget(self.total)
        box.addWidget(self.table)
        self.detail = theme.look(QLabel(wordWrap=True, textFormat=Qt.RichText), "soft")
        box.addWidget(self.detail)
        self.table.currentCellChanged.connect(self.show_detail)
        self.show_detail(-1)
        split = QSplitter()
        split.addWidget(area)
        split.addWidget(side)
        split.setSizes([860, 640])
        self.age = QLabel()
        self.age.setToolTip("tarkov.dev checks items one by one, all day long.\n"
                            "Items whose price is over 24 hours old get a note in the list.")
        self.reload = theme.deck(Button("Refresh prices"), "refresh")
        self.reload.clicked.connect(self.reload_prices)
        self.statusBar().addPermanentWidget(self.age)
        self.statusBar().addPermanentWidget(self.reload)
        self.clock = QTimer(self, interval=5000)
        self.clock.timeout.connect(self.show_age)
        self.clock.start()
        self.show_age()
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.bar = self.header()
        outer.addWidget(self.bar)
        self.inside = QWidget()
        lay = QVBoxLayout(self.inside)
        lay.addWidget(self.scan_bar)
        outer.addWidget(self.inside, 1)
        self.maps = MapsPage(self.status.emit, self.cfg, self.save_settings,
                             lambda: {r.item.id for r in self.results or [] if r.item}, self.level.value)
        self.sync = SyncButton(self.maps.quests)
        self.sync_place.addWidget(self.sync)
        self.again = False                  # start again after closing
        self.updates = Updates(self, self.cfg, self.save_settings, self.start_again)
        self.statusBar().insertPermanentWidget(0, self.updates.button)
        self.flips = FlipsPage(self.status.emit, self.cfg, self.level.value)
        self.flips.changed.connect(self.save_settings)
        self.flips_busy = False
        self.planner = GuidePage(self.status.emit, self.cfg, self.save_settings, self.maps.quests,
                                 self.maps.owned, self.level.value)
        self.planner.wanted.connect(self.open_raid)
        self.maps.recommender, self.maps.chose = self.planner.recommend, self.quests_chosen
        self.maps.quests.changed.connect(lambda: self.cfg["view"] in ("trader", "flea", "keys", "hideout", "guns") and self.refresh())  # loaded
        self.planner.quests_wanted.connect(lambda: self.go_to_maps(None))
        self.group = Group(self.cfg, self.save_settings, self.maps.quests)
        self.maps.friends, self.maps.give = self.group.with_quest, self.group.give
        self.maps.waiting, self.maps.for_all = self.group.waiting, self.group.given
        self.maps.players = self.group.players
        self.maps.shared, self.maps.meeting = self.group.shared, self.group.meeting
        self.maps.mine.died.connect(self.group.set_dead)
        self.maps.mine.boost.connect(self.group.boost)
        self.maps.boosted = self.group.boosted
        self.group.news.connect(self.status)
        self.group.marked.connect(self.step_marked)
        self.group.changed.connect(self.group_changed)
        self.group.problem.connect(self.status)
        self.group_page = GroupPage(self.status.emit, self.cfg, self.save_settings, self.group, self.maps.quests)
        self.group_page.wanted.connect(self.open_group_raid)
        self.hideout = HideoutPage(self.status.emit, self.cfg, self.save_settings, self.maps.quests, self.seen_items)
        self.hideout.changed.connect(lambda: self.cfg["view"] in ("trader", "flea") and self.refresh())
        self.maps.needed = lambda: needs.by_item(self.hideout.uses())
        self.guns = GunsPage(self.status.emit, self.cfg, self.save_settings, self.maps.quests, self.level.value)
        self.home = HomePage()
        self.home.opened.connect(self.open_section)
        self.home.picked.connect(self.go)
        self.pages = QStackedWidget()       # screenshot and list | maps | flea deals | quest guide | home | group
        self.pages.addWidget(split)
        self.pages.addWidget(self.maps)
        self.pages.addWidget(self.flips)
        self.pages.addWidget(self.planner)
        self.pages.addWidget(self.home)
        self.pages.addWidget(self.group_page)
        self.pages.addWidget(self.hideout)
        self.pages.addWidget(self.guns)
        self.blank = self.first_scan()
        self.pages.addWidget(self.blank)
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(root)

        QShortcut(QKeySequence.Paste, self, self.paste)
        QShortcut(QKeySequence("Alt+Home"), self, lambda: (self.leave_tour(), self.go("home")))
        self.mode.currentTextChanged.connect(self.mode_changed)
        self.threshold.valueChanged.connect(self.refresh)
        self.level.valueChanged.connect(self.refresh)
        self.edition.currentTextChanged.connect(self.edition_changed)
        self.wish.toggled.connect(self.refresh)
        self.tags.toggled.connect(self.refresh)
        self.views.idClicked.connect(self.tab_clicked)
        self.both.currentIndexChanged.connect(self.refresh)
        self.flesh.toggled.connect(self.refresh)
        self.later = QTimer(self, singleShot=True, interval=40)     # keeps dragging smooth
        self.later.timeout.connect(self.refresh)
        self.damage.valueChanged.connect(lambda: self.later.start())
        self.pen.valueChanged.connect(lambda: self.later.start())
        self.scanned.connect(self.on_scanned)
        self.refreshed.connect(self.on_refreshed)
        self.guided.connect(self.on_guided)
        self.status.connect(self.statusBar().showMessage)
        self.status.connect(self.view.step.setText)
        self.tour, self.before_tour = Tour(self, self.tour_steps()), {}
        self.tour.shown.connect(self.tour_page)
        self.tour.ended.connect(self.tour_ended)
        self.help = HelpPanel(self.centralWidget(), self.bar)
        self.help.closed.connect(self.close_help)
        self.help.tour.connect(self.start_tour)
        self.how.clicked.connect(lambda on: self.help.explain(self.cfg["view"]) if on else self.close_help())
        QShortcut(QKeySequence("F1"), self, self.how.click)
        self.arrange()
        self.show_page()
        enliven(self)

    # ---- the tutorial
    def tour_steps(self):
        """Quick on purpose: only what you need to get going."""
        tab = lambda view: self.views.button(list(VIEWS).index(view))
        return [
            Step("home", "Welcome to StashPilot", "It tells you what your loot is worth and plans your raids around your "
                 "quests. Here is a quick look around."),
            Step("home", "Your mode, level and edition", "Click here to check that they match your character, and to change your level when it goes "
                 "up. PvP, PvE and Seasonal each have their own prices and quests.", lambda: [self.profile], live=True),
            Step(self.scan_view, "Scan your stash", "In the game, open your stash and press <b>Win+Shift+S</b> to take a "
                 "screenshot. Then press <b>Ctrl+V</b> here, and every item gets its price.", lambda: [self.pages]),
            Step(self.scan_view, "One screenshot, many answers", "Switch between these tabs to see what to sell to a trader "
                 "or on the flea, which ammo to keep and what your keys open. Flea deals works without a screenshot.",
                 lambda: [b for b in self.views.buttons() if b.isVisible()]),
            Step("guide", "Get your quests in", "Press <b>Sync quests</b>, on any page, to read them from the game's log files, so you do "
                 "not have to tick them one by one. The Quest Guide then plans your best next raids.",
                 lambda: [self.sync]),
            Step("maps", "Follow your route", "Pick a map to see a route past your quests and what to bring. Press "
                 "<b>Enter raid</b> when you go in, and mark each step as done on the way.", lambda: [self.pages]),
            Step("group", "Play with friends", "Make a group and send them the code. Up to five of you see which quests you "
                 "have together. It is free and needs no account.", lambda: [tab("group"), self.pages]),
            Step("home", "That is it", "Every page has this button. It explains what the page does and how to use it. "
                 "Here it can also play this tutorial again.", lambda: [self.how])]

    def first_tour(self):
        if not self.cfg["notice_seen"]:
            Notice(self).exec()
            self.cfg["notice_seen"] = True
            self.save_settings()
        if not self.cfg["profile_set"]:
            self.ask_profile()
        if not self.cfg["tour_seen"]:
            self.start_tour()
        self.updates.look()

    def start_again(self):
        """The new version is in place"""
        self.save_settings()
        self.again = True
        self.close()
        QApplication.quit()

    def ask_profile(self):
        """Once, also for those who had StashPilot before it knew the editions"""
        dialog = Profile(self, self.mode.currentText(), 1 if self.fresh else self.level.value(), self.edition.currentText())
        if dialog.exec() == Profile.Accepted:
            mode, level, edition = dialog.chosen()
            self.mode.setCurrentText(mode)
            self.level.setValue(level)
            self.edition.setCurrentText(edition)
            self.cfg.update(profile_set=True, mode=mode, level=level, edition=edition)
            self.save_settings()
        dialog.deleteLater()

    def edition_changed(self, name):
        self.cfg["edition"] = name
        self.hideout.edition_changed()
        self.refresh()

    def close_help(self):
        self.help.hide()
        self.how.setChecked(False)

    def start_tour(self):
        self.close_help()
        self.cfg["tour_seen"] = True
        self.before_tour = dict(self.cfg["last"])
        self.tour.steps = self.tour_steps()
        self.tour.start()

    def tour_page(self, view):
        if view != self.cfg["view"]:
            self.go(view)
        self.cfg["last"] = dict(self.before_tour)       # the sections still open where you were
        self.save_settings()

    def tour_ended(self):
        self.go("home")

    def leave_tour(self):
        """You go on with something else, like a screenshot."""
        self.tour.stop()

    # ---- getting around
    def header(self):
        """The bar on top: home, the tools of the opened section, and what counts for all of them."""
        top = self.top_bar = theme.Header()
        row = QHBoxLayout(top)
        row.setContentsMargins(8, 0, 10, 0)
        row.setSpacing(2)
        self.to_home = theme.look(Shy("Home", "home"), "tab")
        self.to_home.setToolTip("Back to the home screen (Alt+Home)")
        self.to_home.setCursor(Qt.PointingHandCursor)
        self.to_home.clicked.connect(lambda: self.go("home"))
        self.name = QLabel(objectName="name")
        self.name.setFont(theme.font(21, QFont.Bold, 2.5))
        self.name.setContentsMargins(8, 0, 12, 0)
        self.logo = QLabel()                    # the name in large letters, on the home screen
        sign = theme.art("wordmark.png").scaledToHeight(156, Qt.SmoothTransformation)
        sign.setDevicePixelRatio(2)
        self.logo.setPixmap(sign)
        self.logo.setContentsMargins(12, 0, 0, 0)
        row.addWidget(self.logo)
        row.addWidget(self.to_home)
        row.addWidget(self.name)
        self.views = QButtonGroup(self)         # one tab for each view
        for n, (view, text) in enumerate(VIEWS.items()):
            b = theme.look(theme.deck(Button(text, checkable=True), view), "tab")
            b.setFont(theme.font(15, QFont.DemiBold))
            b.setCursor(Qt.PointingHandCursor)
            self.views.addButton(b, n)
            row.addWidget(b)
        self.marker = Slide(self.views, top)
        row.addStretch()
        self.sync_place = QHBoxLayout()         # made later: it needs the quests
        row.addLayout(self.sync_place)
        row.addSpacing(4)
        self.how = HelpButton()
        row.addWidget(self.how)
        row.addSpacing(8)
        fields = QWidget()                      # what you set once, behind one button
        form = QFormLayout(fields)
        form.setContentsMargins(14, 12, 14, 12)
        for name, w in (("Mode", self.mode), ("My level", self.level), ("Edition", self.edition)):
            w.setMinimumWidth(130)
            form.addRow(name, w)
        self.profile = theme.deck(Button(), "player")
        self.profile.setToolTip("Your game mode, level and edition of the game")
        popover(self.profile, fields)
        row.addWidget(self.profile)
        for changed in (self.mode.currentTextChanged, self.level.valueChanged):
            changed.connect(self.show_profile)
        self.show_profile()
        self.edition.setToolTip("The edition of the game you bought. It decides which stash you start with in the hideout.")
        self.mode.setToolTip("Prices and quest progress are kept apart for each of these")
        return top

    def show_profile(self, _=None):
        self.profile.setText(f"{self.mode.currentText()}  ·  Level {self.level.value()}")

    def arrange(self):
        """Shows the tabs and settings that belong to the current view."""
        view = self.cfg["view"]
        section = section_of(view)
        self.to_home.setVisible(section is not None)
        self.logo.setVisible(section is None)
        self.top_bar.set_home(section is None)
        self.name.setVisible(section is not None)
        self.name.setText(SECTIONS[section].name.upper() if section else "")
        tabs = list(zip(self.views.buttons(), VIEWS))
        mine = lambda key: section_of(key) == section
        for b, key in tabs:                 # hidden first: all tabs together would make a small window wider
            if not mine(key):
                b.hide()
        for b, key in tabs:
            if mine(key):
                b.show()
            if key == view:
                b.setChecked(True)
        self.scan_bar.setVisible(view not in PAGES and self.img is not None)
        for w in (self.age, self.reload):
            w.setVisible(view in PRICED)
        self.rules.setVisible(view != "keys")
        self.flea_rule.setVisible(view != "ammo")
        edge = 0 if view == "home" else 9
        self.inside.layout().setContentsMargins(edge, edge, edge, 0 if view == "home" else 4)

    def tab_clicked(self, n):
        self.go(list(VIEWS)[n])

    def go(self, view):
        """Opens a view, or "home"."""
        section, old = section_of(view), veil(self.inside) if view != self.cfg["view"] else None
        if section != section_of(self.cfg["view"]):
            self.statusBar().clearMessage()     # it was about the other section
        if section:
            self.cfg["last"][section] = view
        if view != self.cfg["view"]:
            self.close_help()               # it was about the other page
        self.cfg["view"] = view
        self.arrange()
        self.refresh()
        if old:
            old.lift()

    def where(self, section):
        """The view that you go on with in a section"""
        raid = self.cfg["raid"]
        return "maps" if raid and section == section_of("maps") else self.cfg["last"].get(section) or next(iter(SECTIONS[section].tools))

    def open_section(self, section):
        self.go(self.where(section))

    def show_home(self):
        self.pages.setCurrentWidget(self.home)
        mode = self.mode.currentText()
        self.home.show_state(mode, None if self.results is None else len(self.results),
                             len(self.cfg["quests_active"].get(MODES[mode], [])), self.cfg["raid"],
                             {section: VIEWS[self.where(section)] for section in SECTIONS})

    def set_columns(self, view):
        self.columns = view
        headers, widths = {
            "ammo": (AMMO_HEADERS, (0, 60, 125, 0, 62, 82, 45, 80)),
            "keys": (KEY_HEADERS, (0, 90, 92, 135, 0, 0, 115, 0)),
            "flea": (HEADERS, (0, 100, 0, 80, 100, 95, 75))}.get(
                view, (HEADERS, (0, 105, 125, 0, 105, 0, 85)))
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        head = self.table.horizontalHeader()
        for col, width in enumerate(widths):        # 0: not shown, only in the text below the list
            self.table.setColumnHidden(col, bool(col and not width))
            head.setSectionResizeMode(col, QHeaderView.Interactive if col else QHeaderView.Stretch)
            if width:
                self.table.setColumnWidth(col, width)

    def action(self, text, sign, fn):
        b = theme.deck(Button(text), sign)
        b.clicked.connect(lambda _=False: fn())
        return b

    def first_scan(self):
        """What the scan pages show before the first screenshot"""
        card = theme.look(QFrame(), "card")
        card.setFixedWidth(560)
        self.scan_title = QLabel()
        self.scan_title.setFont(theme.font(28, QFont.Bold, 1))
        self.scan_steps = QLabel(wordWrap=True, textFormat=Qt.RichText)
        paste = theme.look(theme.deck(Button("Paste screenshot"), "paste", dark=True), "main")
        paste.clicked.connect(lambda _=False: self.paste())
        self.scan_trouble = theme.look(QLabel(wordWrap=True), "warn")
        self.scan_trouble.hide()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(paste)
        row.addWidget(self.action("Open a picture", "open", self.open))
        row.addStretch()
        inside = QVBoxLayout(card)
        inside.setContentsMargins(32, 28, 32, 28)
        inside.setSpacing(16)
        for w in (self.scan_title, self.scan_steps):
            inside.addWidget(w)
        inside.addLayout(row)
        inside.addWidget(self.scan_trouble)
        page = QWidget()
        middle = QVBoxLayout(page)
        middle.addWidget(card, 0, Qt.AlignCenter)
        return page

    def show_scan(self):
        """The screenshot with its list, or how to make one"""
        self.pages.setCurrentIndex(0) if self.img is not None else self.pages.setCurrentWidget(self.blank)
        title, what, get = {"ammo": ("Scan your ammo", "your ammo case or stash", "which rounds to keep"),
                            "keys": ("Scan your keys", "your keys", "what each of them opens"),
                            "flea": ("Scan your stash", "your stash", "what earns more on the flea")}.get(
                                self.cfg["view"], ("Scan your stash", "your stash", "which trader pays the most"))
        self.scan_title.setText(title)
        self.scan_steps.setText("<table cellspacing=0 cellpadding=5 style='font-size: 15px'>" + "".join(
            f"<tr><td style='color:#f5c542'><b>{n}</b>&nbsp;</td><td>{text}</td></tr>" for n, text in enumerate((
                f"In the game, open {what}", "Press <b>Win+Shift+S</b> and drag a box around the items",
                f"Come back here, press <b>Ctrl+V</b> and see {get}"), 1)) + "</table>")
        self.scan_trouble.hide()

    def show_detail(self, row, *_):
        """Everything about the row you clicked, also what has no column of its own"""
        cell = self.table.item(row, 0)
        tip = cell.data(Qt.UserRole) if cell else ""
        self.detail.setText(tip or "Click an item to read more about it. Double-click it to always keep it, or to undo that.")

    @staticmethod
    def slider(layout, name, top, value):
        label = QLabel()
        s = QSlider(Qt.Horizontal, minimum=0, maximum=top, pageStep=5)
        show = lambda v: label.setText(f"{name}: <b>{v}+</b>" if v else f"{name}: <b>any</b>")
        s.valueChanged.connect(show)
        s.setValue(value)
        show(s.value())
        label.setMinimumWidth(130)
        layout.addWidget(label)
        layout.addWidget(s, 1)
        return s

    # ---- input
    def paste(self):
        md = QApplication.clipboard().mimeData()
        if md.hasImage():
            q = QImage(QApplication.clipboard().image()).convertToFormat(QImage.Format_RGB888)
            a = np.frombuffer(q.constBits(), np.uint8).reshape(q.height(), q.bytesPerLine())
            a = a[:, :q.width() * 3].reshape(q.height(), q.width(), 3)
            img = cv2.cvtColor(a, cv2.COLOR_RGB2BGR)
            self.leave_tour()
            if self.for_raid():
                self.maps.read_shots([img])
            else:
                self.start(img)
        elif md.hasUrls() and md.urls()[0].isLocalFile():
            self.take(md.urls())
        else:
            self.status.emit("There is no image on the clipboard.")
            self.scan_trouble.setText("There is no picture to paste yet. Press Win+Shift+S in the game first.")
            self.scan_trouble.show()

    def open(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open screenshot", "",
                                              "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if path:
            self.load(path)

    def load(self, path):
        try:
            self.start(scan.read_image(path))
        except Exception as e:
            self.status.emit(str(e))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.take(e.mimeData().urls())

    def for_raid(self):
        """Whether a picture is meant for the raid on the opened map, not for the stash."""
        return self.cfg["view"] == "maps" and self.maps.takes_shots()

    def take(self, urls):
        """Files that were dropped or pasted"""
        paths = [u.toLocalFile() for u in urls if u.isLocalFile()]
        self.leave_tour()
        if paths and self.for_raid():
            self.maps.read_shots(paths)
        elif paths:
            self.load(paths[0])

    # ---- scanning
    def start(self, img, show=True):
        self.job += 1
        self.img, self.results, self.pic, self.rows = img, None, None, []
        self.table.setRowCount(0)
        self.key_bar.hide()
        self.total.clear()
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        self.view.show_image(QPixmap.fromImage(QImage(
            rgb.tobytes(), rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3, QImage.Format_RGB888)))
        self.view.show_panel("Scanning, please wait…", "")
        if show and self.cfg["view"] in PAGES:     # go where the result will appear
            self.go(self.scan_view)
        elif self.cfg["view"] not in PAGES:
            self.arrange()
            self.show_scan()
        self.status.emit("Loading prices…")
        threading.Thread(target=self.work, daemon=True,
                         args=(self.job, img, MODES[self.mode.currentText()])).start()

    def work(self, job, img, mode):
        with self.lock:
            if job != self.job:         # a newer request replaced this one
                return
            try:
                scan.CACHE.mkdir(exist_ok=True)     # kept so a misread can be looked into
                cv2.imencode(".png", img)[1].tofile(scan.CACHE / "last_screenshot.png")
                if self.scanner is None:
                    self.scanner = scan.Scanner(mode)
                else:
                    self.scanner.set_mode(mode)     # also refreshes prices older than 1 h
                self.scanned.emit(job, img, self.scanner.scan(img, self.status.emit), "")
            except Exception as e:
                self.scanned.emit(job, img, None, str(e) or repr(e))

    def on_scanned(self, job, img, results, error):
        if job != self.job:
            return
        if error:
            self.status.emit("Failed: " + error)
            self.view.show_panel("Scan failed", error, busy=False)
            return
        self.view.panel.hide()
        self.results, self.prices = results, self.scanner.market
        self.show_age()
        self.refresh()

    # ---- price age
    def show_age(self):
        mode, now = MODES[self.mode.currentText()], time.time()
        m = self.prices if self.prices and self.prices.mode == mode else None
        got = m.downloaded if m else downloaded(mode)
        if not got:
            text, old = "No prices downloaded yet", False
        else:
            text = f"Flea prices: downloaded {age(now - got)} ago"
            if m and m.newest:
                text += f", newest check {age(now - m.newest)} ago"
            old = now - got > TTL
            if m and m.failed:
                text, old = "Download failed, using old prices. " + text, True
        self.age.setText(text)
        self.age.setStyleSheet("color: #f5c542" if old else "")

    def reload_prices(self):
        self.reload.setEnabled(False)
        self.reload.setText("Downloading…")
        threading.Thread(target=self.reload_work, daemon=True,
                         args=(MODES[self.mode.currentText()],)).start()

    def reload_work(self, mode, force=True):
        with self.lock:             # not while a scan is using the prices
            try:
                self.refreshed.emit(Market(mode, force=force), "")
            except Exception as e:
                self.refreshed.emit(None, str(e) or repr(e))

    def on_refreshed(self, market, error):
        self.reload.setEnabled(True)
        self.reload.setText("Refresh prices")
        self.flips_busy = False
        if error:
            self.status.emit("Could not download prices: " + error)
            if self.flips.market is None:
                self.flips.message("Could not download prices. Press “Refresh prices” to try again.")
        elif market.mode == MODES[self.mode.currentText()]:     # else: switched meanwhile
            self.prices = market
            if self.cfg["view"] == "flips":
                self.flips.show_market(market)
            elif self.cfg["view"] == "guide":
                self.planner.show_market(market)
            elif self.cfg["view"] == "hideout":
                self.hideout.show_market(market)
            if self.scanner and self.results is not None:
                self.scanner.set_market(market, self.results)
                if self.cfg["view"] not in PAGES:
                    self.refresh()
        elif self.cfg["view"] in ("flips", "guide", "hideout"):
            self.show_page()
        self.show_age()

    def mode_changed(self):
        self.save_settings()
        self.show_age()
        self.show_page()
        if self.img is not None:
            self.start(self.img, show=False)

    # ---- output
    def save_settings(self):
        self.cfg.update(mode=self.mode.currentText(), threshold=self.threshold.value(),
                        level=self.level.value(), skip_wishlist=self.wish.isChecked(),
                        dogtags=self.tags.isChecked(),
                        **{"mark_" + kind: b.isChecked() for kind, b in self.marks.items()},
                        ammo_damage=self.damage.value(), ammo_pen=self.pen.value(),
                        ammo_both=self.both.currentIndex() == 0,
                        ammo_flesh=self.flesh.isChecked())
        SETTINGS.write_text(json.dumps(self.cfg, indent=1), "utf8")
        self.group.note()               # your friends may want to know

    def refresh(self):
        self.save_settings()
        c = self.cfg
        if self.show_page():
            return
        self.scan_view = c["view"]
        self.show_scan()
        self.show_detail(-1)
        self.table.clearSelection()
        ammo = c["view"] == "ammo"
        self.ammo_bar.setVisible(ammo)
        self.key_bar.setVisible(c["view"] == "keys" and bool(self.key_maps) and self.results is not None)
        if c["view"] != self.columns:
            self.table.setRowCount(0)
            self.set_columns(c["view"])
        if self.results is None:
            return
        if c["view"] == "keys":
            self.show_keys()
            return
        self.view.panel.hide()
        mode = self.scanner.market.mode
        if not ammo:
            self.maps.quests.load(mode)
            self.hideout.load(mode)
        self.scanner.judge(self.img, self.results, c["threshold"], c["level"], c["keep"],
                           c["skip_wishlist"], c["dogtags"],
                           (c["ammo_damage"], c["ammo_pen"], c["ammo_both"],
                            c["ammo_flesh"]) if ammo else None, self.hideout.needed(mode))
        if not ammo and any(r.item and r.item.is_key for r in self.results):
            if self.guide and self.guide.mode == mode:
                self.scanner.key_quests(self.results, self.guide, self.maps.quests.standing_of)
            elif not self.guide_busy and self.no_guide != (mode, id(self.results)):
                self.no_guide = mode, id(self.results)      # once for each scan, also when it fails
                self.load_guide(self.scanner.market, quiet=True)
        self.show_marked()
        t = scan.totals(self.results)
        self.total.setText("<b>Sell to traders: {:,} ₽</b><br>".format(sum(v for _, v in t.values()))
                           + "<table cellspacing=3>" + "".join(
            "<tr><td style='background:rgb{};color:rgb{};font-weight:bold'>&nbsp;{}&nbsp;</td>"
            "<td>&nbsp;{} {}{}, {:,} ₽</td></tr>".format(
                scan.trader_color(k), scan.text_on(scan.trader_color(k)), k, n,
                "stack" if ammo else "item", "s" * (n != 1), v)
            for k, (n, v) in t.items()) + "</table>")
        flea = c["view"] == "flea"
        if flea:
            n, net, extra = scan.flea_total(self.results)
            self.total.setText(f"<b>Sell on flea: {net:,} ₽ after fees</b><br>{n} item{'s' * (n != 1)},"
                               f" {extra:,} ₽ more than traders pay<br>Best earners first")
        needed = [f"{n} for {what}" for kind, what in (("hideout", "your hideout"), ("quest", "quests"))
                  if (n := sum(r.verdict == kind for r in self.results))]
        if needed:
            self.total.setText(self.total.text() + f"<b>Needed: {' and '.join(needed)}</b>")
        if ammo:
            kept = [r for r in self.results if r.verdict == "keep"]
            self.total.setText(self.total.text() + "<b>Keep: {} stack{}, {:,} rounds</b>".format(
                len(kept), "s" * (len(kept) != 1), sum(r.count for r in kept)))
        best = list(t)      # traders, most valuable first
        order = ["flea", "later", *[v for v in ORDER if v not in ("flea", "later")]] \
            if flea else ["trader", "unknown", "none", "keep",
                          *[v for v in ORDER if v not in ("trader", "unknown", "none", "keep")]] \
            if ammo else ORDER
        shown = [r for r in self.results if r.verdict != "ignored"]
        groups = {}         # the same items share a row
        for r in shown:
            groups.setdefault((r.item.id, r.verdict) if r.item else id(r), []).append(r)

        def rank(g):
            r = g[0]
            return (order.index(r.verdict), best.index(r.item.trader) if r.verdict == "trader" else 0,
                    -(sum(x.extra or 0 for x in g) if flea else r.item.pen if ammo and r.verdict == "keep"
                      else sum(x.value for x in g)) if r.item else 0)

        groups = sorted(groups.values(), key=rank)
        self.rows = [g[0] for g in groups]
        self.table.setRowCount(len(groups))
        for n, g in enumerate(groups):
            r, i = g[0], g[0].item
            quests = self.quests_text(r) if not ammo and i and i.is_key and r.quest_mark else ""
            notes = "; ".join(dict.fromkeys(t for x in g for t in (quests, x.note, x.warn) if t))
            cells = [i.name if i else f"“{r.slot.text}”", LABELS[r.verdict],
                     f"{i.trader} {sum(x.value for x in g):,}" if i and i.trader else "",
                     f"{i.flea:,}" if r.net is not None else "",
                     f"{sum(x.net or 0 for x in g):,}" if r.net is not None else "",
                     f"{sum(x.extra or 0 for x in g):+,}" if r.net is not None else "", notes]
            rounds = sum(x.count for x in g) if i else 0
            if i and i.is_ammo and not ammo and rounds > 1:
                cells[0] += f" ×{rounds:,}" + (f" ({len(g)} stacks)" if len(g) > 1 else "")
            elif len(g) > 1 and not ammo:
                cells[0] = f"{len(g)}× {cells[0]}"
            if ammo:
                cells[3:6] = [str(len(g)), "", "", ""]
            if ammo and i:
                unread = any(x.slot.count is None for x in g)
                cells[4:7] = [f"{rounds:,}" + "+?" * unread, str(i.total_damage) + (
                    f" ({i.pellets}×{i.damage})" if i.pellets > 1 else ""), str(i.pen)]
            about = "<qt><b>" + html.escape(cells[0]) + "</b><br>" + " · ".join(
                f"{h}: {html.escape(t)}" for h, t in list(zip(AMMO_HEADERS if ammo else HEADERS, cells))[1:-1] if t) + (
                f"<br><span style='color:#f5c542'>{html.escape(notes)}</span>" if notes else "") + "</qt>"
            for col, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if col == 1 and r.verdict in scan.COLORS:
                    cell.setForeground(QColor(*scan.COLORS[r.verdict]))
                if ammo and col == 1 and r.verdict == "keep":
                    cell.setForeground(QColor(*scan.FLEA_COLOR))
                if flea and col in (1, 5) and r.verdict == "flea":
                    cell.setForeground(QColor(*scan.FLEA_COLOR))
                if col == 2 and r.verdict == "trader":
                    theme.paint_cell(cell, scan.trader_color(i.trader))
                cell.setToolTip(about)
                if not col:
                    cell.setData(Qt.UserRole, about)
                if quests and col == len(cells) - 1:
                    cell.setForeground(QColor(*scan.QUEST_TAGS[r.quest_mark]))
                if col == 1 and r.verdict in scan.NEEDED:
                    cell.setForeground(QColor(*scan.NEEDED[r.verdict]))
                if r.warn and (col == len(cells) - 1 or col == 3 and not ammo):
                    cell.setForeground(theme.GOLD)
                    if col == 3:
                        cell.setText(text + " ⚠")
                self.table.setItem(n, col, cell)
        checks = sum(r.verdict in ("unknown", "gun", "noprice") for r in shown)
        self.status.emit(f"{len(shown)} {'ammo stack' if ammo else 'item'}{'s' * (len(shown) != 1)}, {checks} to check yourself. "
                         f"{c['mode']} prices."
                         + (f" Flea is in {self.scanner.market.currency}, shown in roubles at "
                            f"{self.scanner.market.rate} ₽ each."
                            if self.scanner.market.rate != 1 else ""))

    def show_marked(self):
        self.pic = scan.draw(self.img, self.results, self.cfg["view"], self.cfg["keys_maps"] if self.cfg["view"] == "keys" else ())
        q = QImage(self.pic.tobytes(), self.pic.width, self.pic.height, self.pic.width * 3,
                   QImage.Format_RGB888)
        self.view.show_image(QPixmap.fromImage(q))

    def show_page(self):
        """Shows a view that is not about the screenshot. -> whether the current one is"""
        view = self.cfg["view"]
        if view == "home":
            self.show_home()
        elif view == "maps":
            self.show_maps()
        elif view == "flips":
            self.show_flips()
        elif view == "guide":
            self.show_guide()
        elif view == "hideout":
            self.show_hideout()
        elif view == "guns":
            self.pages.setCurrentWidget(self.guns)
            self.maps.quests.load(MODES[self.mode.currentText()])
            self.guns.load(MODES[self.mode.currentText()])
        elif view == "group":
            self.pages.setCurrentWidget(self.group_page)
            self.group_page.load(MODES[self.mode.currentText()])
        return view in PAGES

    def step_marked(self, goal, on, text):
        """A friend marked a step for everyone, or took that back."""
        self.maps.step_done(goal, on)
        self.status.emit(text)
        self.group.changed.emit()

    def group_changed(self):
        """Somebody in your group has other quests now: show that in the list beside the map."""
        if self.cfg["view"] == "maps" and (self.maps.place or self.maps.boost_moved()):
            self.maps.refresh()

    def show_flips(self):
        self.pages.setCurrentIndex(2)
        mode, got = MODES[self.mode.currentText()], None
        if self.prices and self.prices.mode == mode:
            got = self.prices
            self.flips.show_market(got)
        elif self.flips.market is None or self.flips.market.mode != mode:
            self.flips.message("<span style='font-size: 17px'><b>Loading prices…</b></span>")
        self.fresh_prices(mode, got)

    def fresh_prices(self, mode, got):
        """Loads prices in the background when there are none in use (got) or they are old."""
        if not self.flips_busy and (got is None or time.time() - (downloaded(mode) or 0) > TTL):
            self.flips_busy = True
            threading.Thread(target=self.reload_work, daemon=True, args=(mode, False)).start()

    def show_guide(self):
        """Works without prices too; they only add what things cost."""
        self.pages.setCurrentIndex(3)
        mode = MODES[self.mode.currentText()]
        got = self.prices if self.prices and self.prices.mode == mode else None
        self.planner.load(mode, got)
        self.fresh_prices(mode, got)

    def seen_items(self):
        """How many of each item the last screenshot holds."""
        out = {}
        for r in self.results or []:
            if r.item:
                out[r.item.id] = out.get(r.item.id, 0) + r.count
        return out

    def show_hideout(self):
        self.pages.setCurrentWidget(self.hideout)
        mode = MODES[self.mode.currentText()]
        got = self.prices if self.prices and self.prices.mode == mode else None
        self.maps.quests.load(mode)
        self.hideout.load(mode)
        self.hideout.show_market(got)
        self.fresh_prices(mode, got)

    def go_to_maps(self, place):
        self.go("maps")
        self.maps.open(place)

    def open_group_raid(self, place, quests):
        """The quests of your group on a map: opens it with only these switched on."""
        if self.group.boosted():        # it shows only theirs by itself
            self.go_to_maps(place)
            return
        mode = self.maps.quests.mode
        off = self.cfg["quests_off"].get(mode, {}).get(place, [])
        new = {q.id for q in self.maps.quests.book.quests if q.id in self.maps.quests.active() and q.id not in quests
               and (place in q.maps or not q.maps)}
        if off and set(off) != new and set(off) != self.planner.sent.get(place) and QMessageBox.question(
                self, "Plan with your group", f"You switched some quests off yourself on {place}. "
                "Replace that with the quests of your group?") != QMessageBox.Yes:
            return
        self.planner.sent[place] = new
        self.go_to_maps(place)
        self.maps.set_off(list(new))
        self.maps.refresh()
        self.status.emit(f"{place} with the {len(quests)} quests from your group list. Your other quests are only switched "
                         "off for this map: tick them beside the map to add them." if new else f"{place}, with all your quests.")

    def quests_chosen(self, place, before, after):
        """The app switched quests off on a map. before: what was off, None when you asked for it. Not your own choice: no question about it later"""
        if not before or before == self.planner.sent.get(place):
            self.planner.sent[place] = after

    def open_raid(self, place, quests):
        """A raid from the Quest Guide: opens its map with only these quests switched on."""
        self.go_to_maps(place)
        self.maps.set_off([q.id for q in self.maps.quests.here()
                           if q.id in self.maps.quests.active() and q.id not in quests])
        book = self.maps.quests.book
        way = book and next(iter(book.ways(place, set(quests), self.maps.finished())), None)
        if way:                         # a quest of this raid goes on to another map
            self.maps.set_trip(way[1])
        self.maps.refresh()

    def show_maps(self):
        self.pages.setCurrentIndex(1)
        self.hideout.load(MODES[self.mode.currentText()])       # knows what is needed
        self.maps.load(MODES[self.mode.currentText()])

    # ---- keys
    def load_guide(self, market, quiet=False):
        self.guide_busy = True
        if not quiet:
            self.view.show_panel("Loading key info…", "Maps, quests and loot for every key")

        def work():
            try:
                self.guided.emit(KeyGuide(market), "")
            except Exception as e:
                self.guided.emit(None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_guided(self, guide, error):
        self.guide_busy = False
        if self.cfg["view"] != "keys" or self.results is None:
            self.guide = guide or self.guide
            if guide and self.results is not None and self.cfg["view"] in ("trader", "flea"):
                self.refresh()              # now the keys in it can tell about their quests
        elif error:
            self.view.show_panel("Could not load key info", error, busy=False)
        else:
            self.guide = guide
            self.view.panel.hide()
            self.refresh()

    def pick_map(self, name):
        """Only marks the keys for this map too, or not any more. name: "" for all maps"""
        old = self.cfg["keys_maps"]
        self.cfg["keys_maps"] = [m for m in old if m != name] + [name] * (name not in old) if name else []
        self.refresh()

    def show_key_maps(self, count):
        """The buttons above your keys. count: {map: how many keys}"""
        chosen = self.cfg["keys_maps"]
        names = ["", *sorted({*count, *chosen}, key=lambda m: (-count.get(m, 0), m))]
        if names != list(self.key_maps):
            for b in self.key_maps.values():
                self.key_bar.layout().removeWidget(b)
                b.hide()
                b.deleteLater()
            self.key_maps = {}
            for name in names:
                b = self.key_maps[name] = Button(checkable=True)
                b.setToolTip(f"Only mark the keys for {name}. You can choose more than one map." if name else "Mark the keys for every map")
                b.clicked.connect(lambda _=False, name=name: self.pick_map(name))
                self.key_bar.layout().addWidget(b)
        for name, b in self.key_maps.items():
            b.setText(f"{short_maps([name])}  {count.get(name, 0)}" if name else "All maps")
            b.setChecked(name in chosen if name else not chosen)
        self.key_bar.show()
        self.key_bar.updateGeometry()

    def show_keys(self):
        if self.guide is None or self.guide.mode != self.scanner.market.mode:
            if not self.guide_busy:
                self.load_guide(self.scanner.market)
            else:                           # already loading, for another view
                self.view.show_panel("Loading key info…", "Maps, quests and loot for every key")
            return
        self.maps.quests.load(self.guide.mode)
        self.scanner.judge_keys(self.results, self.guide, self.maps.quests.standing_of)
        self.show_marked()
        chosen = set(self.cfg["keys_maps"])
        groups = {}             # the same key twice shares a row
        for r in self.results:
            if r.verdict != "ignored" and (not chosen or r.where & chosen):
                groups.setdefault((r.item.id, r.verdict) if r.item else id(r), []).append(r)
        # unclear ones last, the rest by map and then by use
        groups = sorted(groups.values(), key=lambda g: (
            g[0].verdict != "key", *((g[0].key.map_text in ("None", "Unknown"), g[0].key.map_text,
            KEY_ORDER.index(g[0].key_use), -g[0].key.score) if g[0].verdict == "key" else ())))
        self.rows = [g[0] for g in groups]
        maps = {}
        for r in self.results:
            if r.verdict == "key":
                for m in r.key.maps or [r.key.map_text]:
                    maps.setdefault(m, []).append(r.key_use)
            elif r.verdict == "unknown":
                for m in r.where:
                    maps.setdefault(m, []).append("check")
        maps.pop("None", None)
        self.show_key_maps({m: len(u) for m, u in maps.items() if m != "Unknown"})
        lost = sum(r.verdict == "unknown" and not r.where for r in self.results)
        if chosen:
            maps = {m: maps.get(m, []) for m in chosen}
        self.total.setText("<b>Keys per map</b><table cellspacing=3>" + "".join(
            f"<tr><td><b>{m}</b></td><td>&nbsp;{len(u)} key{'s' * (len(u) != 1)}: "
            f"{sum(x in ('loot', 'both') for x in u)} for loot, "
            f"{sum(x in ('quest', 'both') for x in u)} for quests"
            + (f", {u.count('check')} to check yourself" if "check" in u else "")
            + (f", <b>{u.count('done')} not needed any more</b>" if "done" in u else "") + "</td></tr>"
            for m, u in sorted(maps.items(), key=lambda kv: (-len(kv[1]), kv[0]))) + "</table>"
            + (f"{lost} key{'s' * (lost != 1)} could not be read, so {'they' if lost > 1 else 'it'} may be for any map." if chosen and lost else ""))
        self.table.setRowCount(len(groups))
        for n, g in enumerate(groups):
            r, i, k = g[0], g[0].item, g[0].key
            name = i.name if i else f"“{r.slot.text}”"
            if len(g) > 1:
                name = f"{len(g)}× {name}"
            if i and i.id in self.cfg["keep"]:
                name += " (kept)"
            if r.verdict == "key":
                cells = [name, k.map_text, r.key_label, self.quests_text(r), ", ".join(q for q, _ in r.quests), k.opens,
                         k.loot]
            else:
                cells = [f"“{r.slot.text}” key", "?", "Check", "", "", r.note, ""]
            cells.append(f"{i.flea:,}" if i and i.flea and r.verdict == "key" else "")
            tip = "\n".join(f"{h}: {t}" for h, t in zip(KEY_HEADERS, cells) if t) \
                + (f"\nNote: {r.note}" if r.note and r.verdict == "key" else "")
            for col, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip("<qt>" + html.escape(tip).replace("\n", "<br>") + "</qt>")
                if not col:
                    cell.setData(Qt.UserRole, cell.toolTip())
                if col == 2:
                    theme.paint_cell(cell, scan.KEY_COLORS[r.key_use] if r.verdict == "key" else scan.COLORS["unknown"])
                elif col == 3 and r.verdict == "key":
                    states = [s for _, s in r.quests]
                    cell.setForeground(theme.GREEN if r.quests_over else theme.GOLD if "mine" in states
                                       else theme.DIM)
                self.table.setItem(n, col, cell)
        checks = sum(r.verdict == "unknown" for g in groups for r in g)
        self.status.emit(
            f"{(n := sum(len(g) for g in groups))} key{'s' * (n != 1)}, {checks} to check yourself. "
            + ("Could not update key info, some may be missing. " if self.guide.failed else "")
            + "Places and loot: Escape from Tarkov Wiki, CC BY-NC-SA.")

    @staticmethod
    def quests_text(r):
        """How far you are with the quests of a key, the ones that still need it first."""
        if r.quests_over:
            return "✓ Quest completed already" if len(r.quests) == 1 else f"✓ All {len(r.quests)} quests completed"
        return "; ".join(f"{text}: {', '.join(names)}" for state, text in QUEST_STATES.items()
                         if (names := [q for q, s in r.quests if s == state]))

    def toggle_keep(self, row, _):
        i = self.rows[row].item
        if i:
            keep = self.cfg["keep"]
            keep.remove(i.id) if i.id in keep else keep.append(i.id)
            self.refresh()

    def copy(self):
        if self.pic:
            QApplication.clipboard().setPixmap(self.view.pixmap())
            self.status.emit("Copied the marked image.")
            confirm(self.copier)

    def save(self):
        if self.pic:
            path, _ = QFileDialog.getSaveFileName(self, "Save result", "marked.png", "PNG (*.png)")
            if path:
                self.pic.save(path, "PNG")


def main():
    if sys.platform == "win32":        # its own icon on the taskbar instead of the one of Python
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StashPilot")
    app = QApplication(sys.argv)
    theme.apply(app)
    w = Window()
    w.show()
    QTimer.singleShot(500, w.first_tour)
    code = app.exec()
    if w.again:
        os.startfile(ROOT / update.START)       # also gets new parts when the new version needs them
        os._exit(0)                             # now: they cannot be replaced while this still runs
    sys.exit(code)
