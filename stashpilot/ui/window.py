"""The StashPilot window: stash screenshots, and the pages for maps, deals and quests."""
import copy
import html
import json
import sys
import threading
import time

import cv2
import numpy as np
from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QGraphicsScene,
                               QGraphicsView, QHBoxLayout,
                               QLabel, QMainWindow, QMenu, QProgressBar, QPushButton, QSlider,
                               QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ..core import scan
from ..paths import ASSETS, ROOT
from .flips_page import FlipsPage
from .guide_page import GuidePage
from ..core.keys import KeyGuide
from .maps_page import MapsPage
from ..core.prices import MODES, TTL, Market, age, downloaded

SETTINGS = ROOT / "settings.json"
DEFAULTS = {"mode": "PvP", "threshold": 10000, "level": 79, "skip_wishlist": True, "dogtags": True, "view": "trader",
            "keep": [], "ammo_damage": 0, "ammo_pen": 40, "ammo_both": True, "ammo_flesh": False,
            "quests_open": True, "quests_only_mine": False,
            "quests_active": {}, "quests_steps": {}, "quests_done": {}, "quests_off": {}, "raid": None,
            "quests_synced": {}, "logs_folder": "",
            "flip_least": 2000, "flip_hours": "6 hours", "flip_earlier": True, "flip_worn": False,
            "guide_focus": "Balanced", "guide_goal": {}, "guide_raids": 5, "guide_most": 8, "guide_pace": "Normal",
            "guide_scavs": 6, "guide_pmcs": 3, "guide_keys": 500_000, "guide_avoid": [],
            "guide_pins": {}, "guide_counts": {}, "guide_have": {}}
MAIN = 5                       # this many views get a tab, the ones after them are in the + menu
PAGES = ("maps", "flips", "guide")     # views that do not show the screenshot
LABELS = {"trader": "Sell to trader", "noprice": "No flea price", "later": "Keep for flea", "flea": "Flea", "none": "Can't sell", "keep": "Keep",
          "gun": "Check gun", "key": "Key", "unknown": "Check"}
ORDER = list(LABELS)
VIEWS = {"trader": "Sell to traders", "flea": "Sell on flea", "ammo": "Ammo", "keys": "Keys",
         "maps": "Maps", "flips": "Flea deals", "guide": "Quest Guide"}
HEADERS = ["Item", "Do", "Trader", "Flea price", "After fee", "Extra on flea", "Note"]
AMMO_HEADERS = ["Ammo", "Do", "Trader pays", "Stacks", "Rounds", "Damage", "Pen.", "Note"]
KEY_HEADERS = ["Key", "Map", "Use", "Quests", "Opens", "Behind the lock", "Flea price"]
KEY_ORDER = ["loot", "both", "quest", "access", "unknown", "poor", "nolock"]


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
        self.hint.setDefaultTextColor(QColor(150, 150, 150))
        self.item, self.fitted = None, True

        self.panel = QFrame(self)       # "please wait" / error box on top of the picture
        self.panel.setObjectName("panel")
        self.panel.setStyleSheet(
            "#panel {background: rgba(20, 20, 20, 235); border: 2px solid #c7a14a;"
            " border-radius: 10px} QLabel {color: white; background: transparent}")
        self.title = QLabel(alignment=Qt.AlignCenter)
        self.title.setStyleSheet("font-size: 20px; font-weight: bold")
        self.step = QLabel(alignment=Qt.AlignCenter, wordWrap=True)
        self.step.setStyleSheet("font-size: 14px")
        self.bar = QProgressBar(maximum=0, textVisible=False)       # 0 = keeps moving
        self.bar.setFixedHeight(10)
        self.bar.setStyleSheet("QProgressBar {background: #3a3a3a; border: 0; border-radius: 5px}"
                               "QProgressBar::chunk {background: #c7a14a; border-radius: 5px}")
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


class PlusButton(QPushButton):
    """The gold + button; opens the menu with the extra features."""

    def __init__(self):
        super().__init__()
        self.picture = QPixmap(str(ASSETS / "plus.png"))
        self.active = False             # one of the extra features is open
        self.setFixedSize(QSize(54, 34))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("More features")
        self.setAccessibleName("More features")
        self.menu = QMenu(self)
        self.menu.setStyleSheet("QMenu {background: #2b2b2b; color: #eee; border: 1px solid #c7a14a; font-size: 15px}"
                                "QMenu::item {padding: 8px 28px} QMenu::item:selected {background: #c7a14a; color: black}")
        self.clicked.connect(self.open_menu)

    def open_menu(self):
        size = self.menu.sizeHint()     # its right edge lines up with the button
        self.menu.popup(self.mapToGlobal(QPoint(self.width() - size.width(), self.height() + 3)))

    def set_active(self, on):
        self.active = on
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        area = self.rect().adjusted(3, 2, -3, -2)
        if self.isDown():
            area.translate(0, 1)
        if self.picture.isNull():       # the picture file is gone
            p.setBrush(QColor(235, 180, 70))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(area, 5, 5)
            p.setPen(Qt.black)
            p.drawText(area, Qt.AlignCenter, "+")
        else:
            p.drawPixmap(area, self.picture)
        p.setBrush(QColor(255, 255, 255, 45) if self.underMouse() and not self.isDown() else Qt.NoBrush)
        p.setPen(QPen(Qt.white, 2) if self.active or self.hasFocus() else Qt.NoPen)
        p.drawRoundedRect(area, 5, 5)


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
        if self.cfg["view"] not in VIEWS:
            self.cfg["view"] = "trader"
        if self.cfg["mode"] not in MODES:
            self.cfg["mode"] = "PvP"
        self.img = self.pic = None
        self.results, self.job, self.scanner = None, 0, None     # None: nothing to show yet
        self.rows, self.prices = [], None       # prices: the Market now in use
        self.lock = threading.Lock()
        self.guide, self.guide_busy = None, False       # what keys are for, loaded when needed

        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.mode.setCurrentText(self.cfg["mode"])
        self.threshold = QSpinBox(maximum=10_000_000, singleStep=1000, groupSeparatorShown=True,
                                  suffix=" ₽", value=self.cfg["threshold"])
        self.level = QSpinBox(minimum=1, maximum=79, value=self.cfg["level"])
        self.wish = QCheckBox("Keep wishlisted items (blue frame)",
                              checked=self.cfg["skip_wishlist"])
        self.tags = QCheckBox("Dogtags", checked=self.cfg["dogtags"])
        self.tags.setToolTip("Turn off to leave dogtags out of the result")
        bar = QHBoxLayout()
        for text, fn in (("Paste (Ctrl+V)", self.paste), ("Open…", self.open),
                         ("Copy result", self.copy), ("Save result…", self.save)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            bar.addWidget(b)
        for label, w in (("  Prices:", self.mode), ("  Flea must earn extra:", self.threshold),
                         ("  My level:", self.level)):
            bar.addWidget(QLabel(label))
            bar.addWidget(w)
        bar.addWidget(self.wish)
        bar.addWidget(self.tags)
        bar.addStretch()
        self.plus = PlusButton()
        bar.addWidget(self.plus)

        self.view = ImageView()
        area = QWidget()
        left = QVBoxLayout(area)
        left.setContentsMargins(0, 0, 0, 0)
        switch = QHBoxLayout()
        switch.setSpacing(0)
        self.views = QButtonGroup(self)         # exactly one of them is on
        for n, (key, text) in enumerate(VIEWS.items()):
            b = QPushButton(text, self, checkable=True, checked=self.cfg["view"] == key)
            b.setMinimumHeight(34)
            b.setStyleSheet("QPushButton {font-size: 15px; font-weight: bold; padding: 4px;"
                            " background: #333; color: #aaa; border: 1px solid #555}"
                            "QPushButton:checked {background: #c7a14a; color: black}")
            self.views.addButton(b, n)
            if n < MAIN:
                switch.addWidget(b)
            else:                       # chosen from the menu instead
                b.hide()
                action = self.plus.menu.addAction(text, b.click)
                action.setCheckable(True)
                b.toggled.connect(action.setChecked)
                action.triggered.connect(lambda _, a=action: a.setChecked(True))    # also when it was open already
                b.toggled.connect(lambda: self.plus.set_active(self.views.checkedId() >= MAIN))
                action.setChecked(b.isChecked())
        self.plus.set_active(self.views.checkedId() >= MAIN)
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
        self.flesh = QCheckBox("Keep best flesh ammo", checked=self.cfg["ammo_flesh"])
        self.flesh.setToolTip("Also keep the round with the highest flesh damage in its calibre,\n"
                              "even if it does not reach the sliders")
        sliders.addWidget(self.flesh)
        self.ammo_bar.setVisible(self.cfg["view"] == "ammo")
        left.addWidget(self.ammo_bar)
        left.addWidget(self.view, 1)
        zoom = QHBoxLayout()
        for text, fn in (("Fit", self.view.fit), ("100%", self.view.actual_size),
                         ("−", lambda: self.view.zoom(1 / 1.25)),
                         ("+", lambda: self.view.zoom(1.25))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, fn=fn: fn())
            zoom.addWidget(b)
        zoom.addWidget(QLabel("Scroll to zoom, drag to move, double-click to fit"))
        zoom.addStretch()
        left.addLayout(zoom)
        self.table = QTableWidget(0, 7)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.set_columns(self.cfg["view"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setToolTip("Double-click an item to always keep it, or to undo that")
        self.table.cellDoubleClicked.connect(self.toggle_keep)
        self.total = QLabel(wordWrap=True)
        side = QWidget()
        box = QVBoxLayout(side)
        box.addWidget(self.total)
        box.addWidget(self.table)
        box.addWidget(QLabel("Double-click an item to always keep it, or to undo that."))
        split = QSplitter()
        split.addWidget(area)
        split.addWidget(side)
        split.setSizes([900, 600])
        self.age = QLabel()
        self.age.setToolTip("tarkov.dev checks items one by one, all day long.\n"
                            "Items whose price is over 24 hours old get a note in the list.")
        self.reload = QPushButton("Refresh prices")
        self.reload.clicked.connect(self.reload_prices)
        self.statusBar().addPermanentWidget(self.age)
        self.statusBar().addPermanentWidget(self.reload)
        self.clock = QTimer(self, interval=5000)
        self.clock.timeout.connect(self.show_age)
        self.clock.start()
        self.show_age()
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.addLayout(bar)
        lay.addLayout(switch)
        self.maps = MapsPage(self.status.emit, self.cfg, self.save_settings,
                             lambda: {r.item.id for r in self.results or [] if r.item}, self.level.value)
        self.flips = FlipsPage(self.status.emit, self.cfg, self.level.value)
        self.flips.changed.connect(self.save_settings)
        self.flips_busy = False
        self.planner = GuidePage(self.status.emit, self.cfg, self.save_settings, self.maps.quests,
                                 self.maps.owned, self.level.value)
        self.planner.wanted.connect(self.open_raid)
        self.planner.quests_wanted.connect(lambda: self.go_to_maps(None))
        self.pages = QStackedWidget()       # screenshot and list | maps | flea deals | quest guide
        self.pages.addWidget(split)
        self.pages.addWidget(self.maps)
        self.pages.addWidget(self.flips)
        self.pages.addWidget(self.planner)
        lay.addWidget(self.pages, 1)
        self.setCentralWidget(root)

        QShortcut(QKeySequence.Paste, self, self.paste)
        self.mode.currentTextChanged.connect(self.mode_changed)
        self.threshold.valueChanged.connect(self.refresh)
        self.level.valueChanged.connect(self.refresh)
        self.wish.toggled.connect(self.refresh)
        self.tags.toggled.connect(self.refresh)
        self.views.idClicked.connect(self.refresh)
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
        self.scan_view = self.cfg["view"] if self.cfg["view"] not in PAGES else "trader"
        self.show_page()

    def set_columns(self, view):
        self.columns = view
        headers, widths = {
            "ammo": (AMMO_HEADERS, (165, 85, 120, 48, 55, 80, 40)),
            "keys": (KEY_HEADERS, (150, 80, 85, 120, 150, 230))}.get(
                view, (HEADERS, (170, 90, 125, 80, 70, 85)))
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        for col, width in enumerate(widths):
            self.table.setColumnWidth(col, width)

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
            self.start(cv2.cvtColor(a, cv2.COLOR_RGB2BGR))
        elif md.hasUrls() and md.urls()[0].isLocalFile():
            self.load(md.urls()[0].toLocalFile())
        else:
            self.status.emit("There is no image on the clipboard.")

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
        self.load(e.mimeData().urls()[0].toLocalFile())

    # ---- scanning
    def start(self, img, show=True):
        self.job += 1
        self.img, self.results, self.pic, self.rows = img, None, None, []
        self.table.setRowCount(0)
        self.total.clear()
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        self.view.show_image(QPixmap.fromImage(QImage(
            rgb.tobytes(), rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3, QImage.Format_RGB888)))
        self.view.show_panel("Scanning, please wait…", "")
        if show and self.cfg["view"] in PAGES:     # go where the result will appear
            self.views.button(list(VIEWS).index(self.scan_view)).click()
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
        self.age.setStyleSheet("color: #e08a00; font-weight: bold" if old else "")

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
            if self.scanner and self.results is not None:
                self.scanner.set_market(market, self.results)
                if self.cfg["view"] not in PAGES:
                    self.refresh()
        elif self.cfg["view"] in ("flips", "guide"):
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
                        view=list(VIEWS)[self.views.checkedId()],
                        ammo_damage=self.damage.value(), ammo_pen=self.pen.value(),
                        ammo_both=self.both.currentIndex() == 0,
                        ammo_flesh=self.flesh.isChecked())
        SETTINGS.write_text(json.dumps(self.cfg, indent=1), "utf8")

    def refresh(self):
        self.save_settings()
        c = self.cfg
        if self.show_page():
            return
        self.scan_view = c["view"]
        self.pages.setCurrentIndex(0)
        ammo = c["view"] == "ammo"
        self.ammo_bar.setVisible(ammo)
        if c["view"] != self.columns:
            self.table.setRowCount(0)
            self.set_columns(c["view"])
        if self.results is None:
            return
        if c["view"] == "keys":
            self.show_keys()
            return
        self.view.panel.hide()
        self.scanner.judge(self.img, self.results, c["threshold"], c["level"], c["keep"],
                           c["skip_wishlist"], c["dogtags"],
                           (c["ammo_damage"], c["ammo_pen"], c["ammo_both"],
                            c["ammo_flesh"]) if ammo else None)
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
        groups = {}         # stacks of the same ammo share a row
        for r in shown:
            same = r.item and r.item.is_ammo
            groups.setdefault((r.item.id, r.verdict) if same else id(r), []).append(r)

        def rank(g):
            r = g[0]
            return (order.index(r.verdict), best.index(r.item.trader) if r.verdict == "trader" else 0,
                    -((r.extra or 0) if flea else r.item.pen if ammo and r.verdict == "keep"
                      else sum(x.value for x in g)) if r.item else 0)

        groups = sorted(groups.values(), key=rank)
        self.rows = [g[0] for g in groups]
        self.table.setRowCount(len(groups))
        for n, g in enumerate(groups):
            r, i = g[0], g[0].item
            notes = "; ".join(dict.fromkeys(t for x in g for t in (x.note, x.warn) if t))
            cells = [i.name if i else f"“{r.slot.text}”", LABELS[r.verdict],
                     f"{i.trader} {sum(x.value for x in g):,}" if i and i.trader else "",
                     f"{i.flea:,}" if r.net is not None else "",
                     f"{r.net:,}" if r.net is not None else "",
                     f"{r.extra:+,}" if r.net is not None else "", notes]
            rounds = sum(x.count for x in g) if i else 0
            if i and i.is_ammo and not ammo and rounds > 1:
                cells[0] += f" ×{rounds:,}" + (f" ({len(g)} stacks)" if len(g) > 1 else "")
            if ammo:
                cells[3:6] = [str(len(g)), "", "", ""]
            if ammo and i:
                unread = any(x.slot.count is None for x in g)
                cells[4:7] = [f"{rounds:,}" + "+?" * unread, str(i.total_damage) + (
                    f" ({i.pellets}×{i.damage})" if i.pellets > 1 else ""), str(i.pen)]
            for col, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if col == 1 and r.verdict in scan.COLORS:
                    cell.setForeground(QColor(*scan.COLORS[r.verdict]).darker(130))
                if ammo and col == 1 and r.verdict == "keep":
                    cell.setForeground(QColor(*scan.FLEA_COLOR))
                if flea and col in (1, 5) and r.verdict == "flea":
                    cell.setForeground(QColor(*scan.FLEA_COLOR))
                if col == 2 and r.verdict == "trader":
                    color = scan.trader_color(i.trader)
                    cell.setBackground(QColor(*color))
                    cell.setForeground(QColor(*scan.text_on(color)))
                cell.setToolTip(notes)
                if r.warn and (col == len(cells) - 1 or col == 3 and not ammo):
                    cell.setForeground(QColor(224, 138, 0))
                    if col == 3:
                        cell.setText(text + " ⚠")
                self.table.setItem(n, col, cell)
        checks = sum(r.verdict in ("unknown", "gun", "noprice") for r in shown)
        self.status.emit(f"{len(shown)} {'ammo stacks' if ammo else 'items'}, {checks} to check yourself. "
                         f"{c['mode']} prices."
                         + (f" Flea is in {self.scanner.market.currency}, shown in roubles at "
                            f"{self.scanner.market.rate} ₽ each."
                            if self.scanner.market.rate != 1 else ""))

    def show_marked(self):
        self.pic = scan.draw(self.img, self.results, self.cfg["view"])
        q = QImage(self.pic.tobytes(), self.pic.width, self.pic.height, self.pic.width * 3,
                   QImage.Format_RGB888)
        self.view.show_image(QPixmap.fromImage(q))

    def show_page(self):
        """Shows a view that is not about the screenshot. -> whether the current one is"""
        view = self.cfg["view"]
        if view == "maps":
            self.show_maps()
        elif view == "flips":
            self.show_flips()
        elif view == "guide":
            self.show_guide()
        return view in PAGES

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

    def go_to_maps(self, place):
        self.views.button(list(VIEWS).index("maps")).click()
        self.maps.open(place)

    def open_raid(self, place, quests):
        """A raid from the Quest Guide: opens its map with only these quests switched on."""
        self.go_to_maps(place)
        self.maps.set_off([q.id for q in self.maps.quests.here()
                           if q.id in self.maps.quests.active() and q.id not in quests])
        self.maps.refresh()

    def show_maps(self):
        self.pages.setCurrentIndex(1)
        self.maps.load(MODES[self.mode.currentText()])

    # ---- keys
    def load_guide(self, market):
        self.guide_busy = True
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
        elif error:
            self.view.show_panel("Could not load key info", error, busy=False)
        else:
            self.guide = guide
            self.view.panel.hide()
            self.refresh()

    def show_keys(self):
        if self.guide is None or self.guide.mode != self.scanner.market.mode:
            if not self.guide_busy:
                self.load_guide(self.scanner.market)
            return
        self.scanner.judge_keys(self.results, self.guide)
        self.show_marked()
        groups = {}             # the same key twice shares a row
        for r in self.results:
            if r.verdict != "ignored":
                groups.setdefault((r.item.id, r.verdict) if r.item else id(r), []).append(r)
        # unclear ones last, the rest by map and then by use
        groups = sorted(groups.values(), key=lambda g: (
            g[0].verdict != "key", *((g[0].key.map_text in ("None", "Unknown"), g[0].key.map_text,
            KEY_ORDER.index(g[0].key.use), -g[0].key.score) if g[0].verdict == "key" else ())))
        self.rows = [g[0] for g in groups]
        maps = {}
        for r in self.results:
            if r.verdict == "key":
                for m in r.key.maps or [r.key.map_text]:
                    maps.setdefault(m, []).append(r.key.use)
        maps.pop("None", None)
        self.total.setText("<b>Keys per map</b><table cellspacing=3>" + "".join(
            f"<tr><td><b>{m}</b></td><td>&nbsp;{len(u)} key{'s' * (len(u) != 1)}: "
            f"{sum(x in ('loot', 'both') for x in u)} for loot, "
            f"{sum(x in ('quest', 'both') for x in u)} for quests</td></tr>"
            for m, u in sorted(maps.items(), key=lambda kv: -len(kv[1]))) + "</table>")
        self.table.setRowCount(len(groups))
        for n, g in enumerate(groups):
            r, i, k = g[0], g[0].item, g[0].key
            name = i.name if i else f"“{r.slot.text}”"
            if len(g) > 1:
                name += f" ×{len(g)}"
            if i and i.id in self.cfg["keep"]:
                name += " (kept)"
            if r.verdict == "key":
                cells = [name, k.map_text, k.label, ", ".join(k.quests), k.opens, k.loot]
            else:
                cells = [f"“{r.slot.text}” key", "?", "Check", "", r.note, ""]
            cells.append(f"{i.flea:,}" if i and i.flea and r.verdict == "key" else "")
            tip = "\n".join(f"{h}: {t}" for h, t in zip(KEY_HEADERS, cells) if t) \
                + (f"\nNote: {r.note}" if r.note and r.verdict == "key" else "")
            for col, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip("<qt>" + html.escape(tip).replace("\n", "<br>") + "</qt>")
                if col == 2:
                    color = scan.KEY_COLORS[k.use] if r.verdict == "key" else scan.COLORS["unknown"]
                    cell.setBackground(QColor(*color))
                    cell.setForeground(QColor(*scan.text_on(color)))
                self.table.setItem(n, col, cell)
        checks = sum(r.verdict == "unknown" for r in self.results)
        self.status.emit(
            f"{sum(len(g) for g in groups)} keys, {checks} to check yourself. "
            + ("Could not update key info, some may be missing. " if self.guide.failed else "")
            + "Places and loot: Escape from Tarkov Wiki.")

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

    def save(self):
        if self.pic:
            path, _ = QFileDialog.getSaveFileName(self, "Save result", "marked.png", "PNG (*.png)")
            if path:
                self.pic.save(path, "PNG")


def main():
    app = QApplication(sys.argv)
    w = Window()
    w.show()
    sys.exit(app.exec())
