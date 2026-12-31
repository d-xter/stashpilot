"""The Maps tab: every location of the game as a picture card.

Pictures come from the Escape from Tarkov Wiki, raid facts from json.tarkov.dev.
"""
import html
import json
import math
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QKeySequence, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QWidgetAction, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core import prices, raidshot, scan
from ..core.debrief import Debrief
from ..core.keys import API_TTL, WIKI, _values
from .map_view import Drawing, MapView
from ..core.loot import MARK, LootBook
from ..core.planner import Plan, Stop
from .loot_panel import LootPanel
from .motion import Button, Hover, Parts, Switch, mix, tool, veil
from .quest_panels import PlanPanel, QuestPanel
from .raid_panels import LeaveDialog, RaidList, StepCard
from .theme import BACK, BLUE, DIM, EDGE, GOLD, PANEL, SOFT, SURFACE, TEXT, deck, emblem, font, look

# name on tarkov.dev -> (picture on the wiki, other versions of the same map)
MAPS = {
    "Ground Zero": ("Ground Zero Banner.png", ["Ground Zero 21+"]),
    "Factory": ("Factory-Day Banner.png", ["Night Factory"]),
    "Customs": ("Customs Banner.png", []),
    "Woods": ("Banner woods.png", []),
    "Shoreline": ("Banner shoreline.png", []),
    "Interchange": ("Banner interchange.png", []),
    "Reserve": ("Reserve.png", []),
    "Lighthouse": ("Banner lighthouse.png", []),
    "Streets of Tarkov": ("Banner streets.png", []),
    "The Lab": ("TheLabBanner.png", []),
    "The Labyrinth": ("The Labyrinth Banner.png", []),
    "Terminal": ("Terminal Banner Temp.png", []),
    "Icebreaker": ("Icebreaker Banner.png", []),
    "End of the Line": ("End of Line Banner.png", []),
}
SHAPE = 1.5             # preferred width / height of a card
GAP, RADIUS = 10, 2
AROUND = 6              # minutes that every raid costs besides its route
LOCKED = {"The Lab", "The Labyrinth", "Terminal"}       # you cannot just go there: never the best map to loot


def _span(values, unit=""):
    values = sorted(set(values))
    return (f"{values[0]}–{values[-1]}" if len(values) > 1 else str(values[0])) + unit


def facts(mode):
    """-> {map name: (raid text, boss text)}, whether the download failed"""
    failed = []
    data, names = (prices._load(f"{mode}/{p}", failed=failed, ttl=API_TTL) for p in ("maps", "maps_en"))
    found = {names.get(m["name"], ""): m for m in _values(data["maps"])}
    out = {}
    for name, (_, others) in MAPS.items():
        versions = [found[n] for n in [name, *others] if n in found]
        if not versions:
            continue
        players = sorted({int(p) for m in versions for p in (m.get("players") or "").split("-") if p.isdigit()})
        raid = _span([m["raidDuration"] for m in versions], " min")
        if players:
            raid += f"  ·  {_span(players)} players"
        bosses = {}         # name -> spawn chance in each version of the map
        for n, m in enumerate(versions):
            for b in m.get("bosses") or []:
                for mob in [b["mob"], *[e.get("mob", "") for e in b.get("escorts") or []]]:
                    if mob.startswith("boss") and not mob.endswith(("BlackDiv", "Sniper")):
                        c = bosses.setdefault(names.get(mob, mob), {})
                        c[n] = max(c.get(n, 0), round(b["spawnChance"] * 100))
        out[name] = raid, "  ·  ".join(f"{b} {_span(c.values())}%" for b, c in sorted(
            bosses.items(), key=lambda bc: -max(bc[1].values())))
    return out, bool(failed)


def pictures(got):
    """Calls got(name, QImage) for each map. Downloads only what is not on disk yet.
    -> whether any are missing"""
    folder = prices.CACHE / "maps"
    todo = {}
    for name, (file, _) in MAPS.items():
        image = QImage(str(folder / file))
        if image.isNull():
            todo["File:" + file] = name
        else:
            got(name, image)
    if not todo:
        return False
    try:
        pages = json.loads(prices.fetch(WIKI + urllib.parse.urlencode(dict(
            action="query", prop="imageinfo", iiprop="url", iiurlwidth=764, format="json",
            formatversion=2, titles="|".join(todo)))))["query"]["pages"]
    except Exception:
        return True

    def one(page):
        try:
            raw = prices.fetch(page["imageinfo"][0]["thumburl"])
            image = QImage.fromData(raw)
            if image.isNull():
                return False
            prices.save_atomic(folder / page["title"].removeprefix("File:"), raw)
            got(todo[page["title"]], image)
            return True
        except Exception:
            return False
    with ThreadPoolExecutor(6) as pool:
        return sum(pool.map(one, pages)) < len(todo)


def drawings(got, names):
    """For pictures that the wiki does not give, it refuses some connections: the drawing of the map instead."""
    for name in names:
        try:
            drawn = Drawing(name.lower().replace(" ", "-")).image.scaledToWidth(1000, Qt.SmoothTransformation)
        except Exception:           # no drawing of this map, or offline: the card stays grey
            continue
        image = QImage(drawn.size(), QImage.Format_RGB32)
        image.fill(BACK)
        p = QPainter(image)
        p.drawImage(0, 0, drawn)
        p.end()
        got(name, image)


class MapCard(Hover, QWidget):
    clicked = Signal(str)

    def __init__(self, name, parent):
        super().__init__(parent)
        self.name, self.raid, self.bosses = name, "", ""
        self.total, self.mine = None, 0     # quests on this map | the ones you have
        self.tag = None                     # (text, whether it is the best map): shown instead of the quests
        self.image = self.scaled = None
        self.setCursor(Qt.PointingHandCursor)

    def set_facts(self, raid, bosses):
        self.raid, self.bosses = raid, bosses
        self.setToolTip("<qt><b>{}</b><br>{}{}</qt>".format(*map(html.escape, (
            self.name, raid)), "<br>Bosses: " + html.escape(bosses) if bosses else ""))
        self.update()

    def set_image(self, image):
        self.image, self.scaled = image, None
        self.update()

    def set_tag(self, tag):
        self.tag = tag
        self.update()

    def mark(self, total, mine):
        self.total, self.mine = total, mine
        self.update()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.name)

    def picture(self):
        """The picture scaled to cover the card, kept until the size changes."""
        ratio = self.devicePixelRatioF()
        size = self.size() * ratio
        if self.scaled is None or self.scaled.size() != size:
            big = self.image.scaled(size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            self.scaled = QPixmap.fromImage(big.copy((big.width() - size.width()) // 2,
                                                     (big.height() - size.height()) // 2,
                                                     size.width(), size.height()))
        return self.scaled

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        box = QRectF(self.rect())
        hover = self.at("hover")
        shape = QPainterPath()
        shape.addRoundedRect(box.adjusted(1, 1, -1, -1), RADIUS, RADIUS)
        p.setClipPath(shape)
        if self.image:
            more = 0.06 * hover - 0.02 * self.at("down")        # comes a little closer
            p.drawPixmap(box.adjusted(-box.width() * more / 2, -box.height() * more / 2, box.width() * more / 2, box.height() * more / 2),
                         self.picture(), QRectF(self.picture().rect()))
        else:
            back = QLinearGradient(box.topLeft(), box.bottomRight())
            back.setColorAt(0, SURFACE)
            back.setColorAt(1, PANEL)
            p.fillRect(box, back)
            sign = emblem(self.name, int(box.width() * 0.6), int(box.height() * 0.5), self.devicePixelRatioF())
            if not sign.isNull():                   # no picture of the wiki yet: the drawing of the icon set
                p.drawPixmap(QPointF((box.width() - sign.deviceIndependentSize().width()) / 2, box.height() * 0.08), sign)
        shade = QLinearGradient(0, box.height() * 0.3, 0, box.height())     # makes the text readable
        shade.setColorAt(0, QColor(0, 0, 0, 0))
        shade.setColorAt(0.55, QColor(11, 13, 15, round(150 - 45 * hover)))
        shade.setColorAt(1, QColor(11, 13, 15, 240))
        p.fillRect(box, shade)

        h, left = box.height(), 16
        width = box.width() - 2 * left
        small = font(min(15, max(12, h * 0.065)))
        line = QFontMetricsF(small).height() + 2
        y = h - 14
        for text, color in ((self.bosses or self.raid and "No boss", GOLD if self.bosses else DIM),
                            (self.raid, SOFT)):
            if text:
                p.setFont(small)
                p.setPen(color)
                p.drawText(QPointF(left, y - QFontMetricsF(small).descent()),
                           QFontMetricsF(small).elidedText(text, Qt.ElideRight, width))
                y -= line
        size = min(30, max(17, h * 0.13))
        title = font(size, QFont.Bold, 1.5)
        wide = QFontMetricsF(title).horizontalAdvance(self.name.upper())
        if wide > width:
            title = font(size * width / wide, QFont.Bold, 1.2)
        p.setFont(title)
        p.setPen(TEXT)
        base = y - 4 - QFontMetricsF(title).descent()
        p.drawText(QPointF(left, base), self.name.upper())
        top = base - QFontMetricsF(title).capHeight() - 11
        p.fillRect(QRectF(left, top, 34 + (width - 34) * hover * hover, 3), BLUE)

        sign = emblem(self.name, 58, 34, self.devicePixelRatioF())      # the drawing of the icon set, on its own little plate
        if self.image and not sign.isNull():
            plate, size_ = QRectF(10, 10, 70, 44), sign.deviceIndependentSize()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(11, 13, 15, 205))
            p.drawRoundedRect(plate, 6, 6)
            p.drawPixmap(QPointF(plate.center().x() - size_.width() / 2, plate.center().y() - size_.height() / 2), sign)
        if self.tag or self.total:
            n = self.mine or self.total
            text, gold = self.tag or (f"{n}{' active' * bool(self.mine)} quest{'s' * (n != 1)}", self.mine)
            wide = QFontMetricsF(small).horizontalAdvance(text) + 18
            badge = QRectF(box.width() - wide - 10, 10, wide, line + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(GOLD if gold else QColor(11, 13, 15, 215))
            p.drawRoundedRect(badge, 6, 6)
            p.setFont(small)
            p.setPen(BACK if gold else TEXT)
            p.drawText(badge, Qt.AlignCenter, text)

        p.setClipping(False)
        p.setPen(QPen(mix(EDGE, SOFT, 0.7 * hover), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(shape)


class MapGrid(QWidget):
    """The cards always fill the page exactly, in as many rows as suits its shape."""
    got_image = Signal(str, QImage)
    got_facts = Signal(str, object, str)    # mode, facts, problem
    finished = Signal(bool)                 # whether pictures are missing

    def __init__(self, status):
        super().__init__()
        self.setMinimumSize(640, 440)
        self.status = status
        self.cards = {name: MapCard(name, self) for name in MAPS}
        self.mode, self.busy, self.complete = None, False, False
        self.got_image.connect(lambda name, image: self.cards[name].set_image(image))
        self.got_facts.connect(self.on_facts)
        self.finished.connect(self.on_finished)

    def load(self, mode):
        """Call whenever the page is shown: fetches what is still missing."""
        if self.mode != mode:
            self.mode = mode
            threading.Thread(target=self.facts_work, args=(mode,), daemon=True).start()
        if not self.complete and not self.busy:
            self.busy = True
            shown = {name for name, card in self.cards.items() if card.image}
            threading.Thread(target=self.pictures_work, args=(shown,), daemon=True).start()

    def pictures_work(self, shown):
        def got(name, image):
            shown.add(name)
            self.got_image.emit(name, image)
        try:
            missing = pictures(got)
            if missing:
                drawings(got, [name for name in MAPS if name not in shown])
            self.finished.emit(missing)
        except RuntimeError:        # the window is closed
            pass

    def facts_work(self, mode):
        try:
            found, failed = facts(mode)
            self.got_facts.emit(mode, found, "using saved map info" if failed else "")
        except Exception as e:
            self.got_facts.emit(mode, None, str(e) or repr(e))

    def on_facts(self, mode, found, problem):
        if mode != self.mode:       # switched meanwhile
            return
        if found is None:
            self.mode = None        # try again next time
        for name, card in self.cards.items():
            card.set_facts(*(found or {}).get(name, ("", "")))
        if problem:
            self.status("Could not download map info: " + problem)

    def on_finished(self, missing):
        self.busy, self.complete = False, not missing
        self.status("The wiki did not give all map pictures, so some maps show their drawing. Open Maps again to retry." if missing
                    else "Map photos: © Battlestate Games, from the Escape from Tarkov Wiki. Raid info: tarkov.dev.")

    def resizeEvent(self, _):
        cards, w, h = list(self.cards.values()), self.width() + GAP, self.height() + GAP
        rows = min(range(1, len(cards) + 1), key=lambda r: abs(math.log(
            (w * r / len(cards) - GAP) / max(1, h / r - GAP) / SHAPE)))
        short, extra = divmod(len(cards), rows)
        n = 0
        for r in range(rows):
            count = short + (r >= rows - extra)     # the wider cards go on top
            y, y2 = round(h * r / rows), round(h * (r + 1) / rows)
            for c in range(count):
                x, x2 = round(w * c / count), round(w * (c + 1) / count)
                cards[n].setGeometry(x, y, x2 - x - GAP, y2 - y - GAP)
                n += 1


class MapsPage(QWidget):
    """The map cards or one opened map, with your quests and the raid plan beside it."""
    planned = Signal(int, object, str)      # job, Plan, error
    shot_read = Signal(object, object, str)     # the raid it was for, [Shot], error
    got_loot = Signal(object, object, str)      # the QuestBook it is for, LootBook, error
    recommended = Signal(int, object, str)      # job, Raid or None, error
    ranked = Signal(int, object)                # job, {map: (text, whether it is the best)}

    def __init__(self, status, cfg, save, owned, level):
        """owned: function that gives the ids of the items in the last screenshot,
        level: function that gives your level"""
        super().__init__()
        self.cfg, self.save, self.owned, self.level, self.status, self.mode = cfg, save, owned, level, status, None
        self.place, self.start, self.end, self.plan, self.job, self.stop = None, None, None, None, 0, 0
        self.spawn_y, self.exits, self.fresh = 0, None, False   # exits: {name: sure} from a screenshot
        self.friends = lambda quest: []     # names of those in your group who have a quest too
        self.waiting, self.for_all = lambda goal: [], lambda goal: False      # see StepCard.show_stop
        self.players = lambda: []           # [(id, name, dead)] of your group
        self.needed = lambda: {}            # what your hideout and quests need: {item id: [Use]}
        self.lootbook, self.loading, self.looted, self.ranking, self.routed = None, None, set(), 0, False
        self.shared = lambda: ({}, set())   # what the others in your raid have to do and did, see Group.shared
        self.meeting = lambda start: (start, {}, "")        # one start for everyone, see Group.meeting
        self.boosted = lambda: []           # [(id, name)] of those whose quests are the only ones to show, see Group.boosting
        self.helped, self.aside = None, {}  # who that was at the last look | see team
        self.made = None                    # what the plan of this raid was made of
        self.give = lambda goal, on: None   # marks a step for the whole group, or takes that back
        self.trip = None                # (map, map you go on to by transit), also while you look at the second one
        self.kept, self.given, self.seek = None, [], None   # spot on the first map | last pictures | quest to show
        self.grid = MapGrid(status)
        self.view = MapView()
        self.card = StepCard(self.view)
        self.quests = QuestPanel(cfg, save)
        self.mine = RaidList()
        self.boosts, self.boost_note, self.no_boost = look(QFrame(), "chosen"), QLabel(textFormat=Qt.RichText), Button("Stop boosting")
        self.boost_note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.no_boost.setToolTip("For everyone in the group")
        self.no_boost.clicked.connect(lambda: self.mine.boost.emit("", False))
        line = QHBoxLayout(self.boosts)
        line.setContentsMargins(12, 5, 8, 5)
        line.addWidget(self.boost_note, 1)
        line.addWidget(self.no_boost)
        self.boosts.hide()
        self.loot = LootPanel(cfg, save)
        self.loot.needed = lambda: self.needed()
        self.text = PlanPanel()
        self.text.part, self.text.brief = "route", True
        self.parts = Parts({"route": "Route", "quests": "Quests", "loot": "Loot"})      # what you see beside an opened map
        self.parts.choose("route")
        self.parts.picked.connect(self.show_part)
        self.back = deck(Button("All maps"), "back")
        self.toggle = deck(Button("Quest list", checkable=True, checked=cfg["quests_list"]), "quests")
        self.toggle.setToolTip("All quests of the game, to tick the ones you have. Sync quests does that for you.")
        self.looks = deck(Button("Loot", checkable=True), "loot")
        self.looks.setToolTip("Choose what to see on the maps, and which map has the most of it")
        self.best = look(deck(Button("Select recommended"), "priority", dark=True), "main")
        self.best.setToolTip("Switches on what you can really get done here in one raid,\n"
                             "with your pace and kills from the Plan settings of the Quest Guide")
        self.best.clicked.connect(self.recommend)
        self.recommender, self.asked = None, 0      # see GuidePage.recommend
        self.chose = lambda place, before, after: None      # the app switched quests off here, not you
        self.recommended.connect(self.on_recommended)
        self.adding = deck(Button("Add quests", checkable=True), "add")
        self.adding.setToolTip("Show all quests of this map, to tick the ones you have")
        self.raid = deck(Button(), "raid")
        self.shot = deck(Button("Raid screenshot"), "camera")
        self.shot.setToolTip("In the game: press O twice so your extracts show, then Print Screen.\n"
                             "Then click here: it takes your newest Tarkov screenshot of the last 5 minutes by itself.\n"
                             "Your route then starts where you stand and ends at an extract you have.\n"
                             "Right-click to choose another picture, or drop one on the window.")
        self.shot.clicked.connect(self.latest_shot)
        self.shot.setContextMenuPolicy(Qt.CustomContextMenu)
        self.shot.customContextMenuRequested.connect(self.choose_shot)
        self.picked = ""                    # which screenshot was taken by itself, to tell you
        self.shot_read.connect(self.on_shot)
        self.transits = Switch("Let the route end at a transit", checked=cfg["use_transits"])
        self.transits.setToolTip("Let the route end at a transit to another map, also when a quest asks for one.\n"
                                 "Off: it ends at a normal extract. You can still click a transit on the map.")
        self.transits.toggled.connect(self.transits_toggled)
        self.view.transits = self.transits.isChecked()
        self.onward = deck(Button("Route options"), "settings")
        self.onward.setToolTip("Ending at a transit, and two maps in one raid")
        look(self.onward, "menu")
        self.ending = QWidgetAction(self.onward)        # belongs to the button: the menu is emptied each time
        self.transits.setContentsMargins(0, 0, 0, 0)
        room = QWidget()
        inside = QVBoxLayout(room)
        inside.setContentsMargins(14, 8, 14, 8)
        inside.setSpacing(10)
        inside.addWidget(self.transits)
        self.ending.setDefaultWidget(room)
        menu = QMenu(self.onward)
        menu.aboutToShow.connect(self.fill_onward)
        self.onward.setMenu(menu)
        self.bar = look(QFrame(), "chosen")
        self.legs = [Button(checkable=True), Button(checkable=True)]
        self.arrow, self.trip_text = QLabel("→"), QLabel()
        self.through, self.undo, self.stay = Button(), Button(), tool("close", "Do not take the transit")
        self.through.setToolTip("Press this once you are on the next map. The raid goes on there.\n"
                                "A raid screenshot from the next map does the same.")
        line = QHBoxLayout(self.bar)
        line.setContentsMargins(8, 5, 8, 5)
        for w in (self.legs[0], self.arrow, self.legs[1], self.trip_text):
            line.addWidget(w)
        line.addStretch()
        for w in (self.through, self.undo, self.stay):
            line.addWidget(w)
        look(self.through, "go")
        for n, b in enumerate(self.legs):
            b.clicked.connect(lambda _, n=n: self.show_leg(n))
        self.through.clicked.connect(self.go_through)
        self.undo.clicked.connect(self.go_back)
        self.stay.clicked.connect(self.cancel_trip)
        self.undo_step = deck(Button(), "undo", 16)
        self.undo_step.clicked.connect(self.undo_done)
        QShortcut(QKeySequence.Undo, self, self.undo_done, context=Qt.WidgetWithChildrenShortcut)
        self.again = None               # step to show again when the next plan is ready
        self.hint = QLabel()
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)     # never makes the window wider
        top = QHBoxLayout()
        top.addWidget(self.back)
        top.addSpacing(6)
        top.addWidget(self.hint, 1)
        top.addWidget(self.undo_step)
        top.addWidget(self.onward)
        top.addWidget(self.shot)
        top.addWidget(self.raid)
        top.addWidget(self.looks)
        top.addWidget(self.toggle)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.view)
        self.side = QWidget()
        self.side.setFixedWidth(430)
        column = QVBoxLayout(self.side)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.parts)
        picks = QHBoxLayout()
        picks.addWidget(self.best, 1)
        picks.addWidget(self.adding, 1)
        column.addLayout(picks)
        for w in (self.loot, self.quests, self.mine, self.text):
            column.addWidget(w, 1)
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.stack, 1)
        body.addWidget(self.side)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(top)
        box.addWidget(self.boosts)
        box.addWidget(self.bar)
        box.addLayout(body, 1)
        self.back.clicked.connect(lambda: self.open(None))
        self.toggle.toggled.connect(self.toggled)
        self.looks.toggled.connect(self.looks_toggled)
        self.adding.toggled.connect(self.arrange)
        self.raid.clicked.connect(self.raid_clicked)
        self.quests.changed.connect(self.refresh)
        self.mine.changed.connect(self.quests_ticked)
        self.card.skipped.connect(self.skip)
        self.text.skip_clicked.connect(self.skip)
        self.mine.wanted.connect(self.show_quest)
        self.view.start_picked.connect(self.pick_start)
        self.view.exit_picked.connect(self.pick_exit)
        self.view.stop_picked.connect(self.show_stop)
        self.view.key_moved.connect(self.step)
        self.view.key_closed.connect(lambda: self.show_stop(0))
        self.view.resized.connect(self.card.place)
        self.card.moved.connect(self.step)
        self.card.closed.connect(lambda: self.show_stop(0))
        self.card.done.connect(self.step_done)
        self.card.everyone.connect(self.everyone_done)
        self.text.stop_clicked.connect(self.show_stop)
        self.text.trip_clicked.connect(lambda what, to: self.set_trip(to) if what == "trip" else self.show_leg(1))
        self.planned.connect(self.on_planned)
        self.got_loot.connect(self.on_loot)
        self.ranked.connect(self.on_ranked)
        self.loot.changed.connect(self.loot_changed)
        self.later = QTimer(self, singleShot=True, interval=120)    # several ticks, one plan
        self.later.timeout.connect(self.make_plan)
        self.clock = QTimer(self, interval=1000)
        self.clock.timeout.connect(self.show_clock)
        self.clock.start()
        for card in self.grid.cards.values():
            card.clicked.connect(self.open)
        self.arrange()

    def load(self, mode):
        first, self.mode = self.mode is None, mode
        self.grid.load(mode)
        self.quests.load(mode)
        now = self.now()
        if first and now:
            self.looted = set(now.get("looted", []))
        self.load_loot()
        if first and now and now["mode"] == mode:       # the app was closed during a raid
            self.open(now["place"])
        elif self.boost_moved():
            self.refresh()
        elif self.place:            # what the last screenshot holds may have changed
            self.later.start()
        self.show_clock()

    # ---- looting
    def routing(self):
        """Whether the route goes past loot"""
        return self.cfg["loot_route"] and self.loot.any()

    def with_quests(self):
        return bool(self.boosted()) or not (self.routing() and self.cfg["loot_only"])

    def wants_loot(self):
        """Whether the loot has to be known: something is on, or you look at the list"""
        return self.loot.any(True) or (self.parts.now() == "loot" if self.place else self.looks.isChecked())

    def load_loot(self):
        """Gets the loot of all maps, once it is asked for and the maps are there."""
        book = self.quests.book
        if self.lootbook and self.lootbook.book is not book:
            self.lootbook = None
        self.loot.show_book(self.lootbook, self.place)
        if self.place:
            self.draw_loot()
        if not book or self.lootbook or self.loading is book or not self.wants_loot():
            return
        self.loading = book

        def work():
            try:
                self.got_loot.emit(book, LootBook(book), "")
            except Exception as e:
                self.got_loot.emit(book, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def looks_toggled(self, on):
        if on:
            self.toggle.setChecked(False)
        self.load_loot()
        self.arrange()
        self.rank()

    def loot_changed(self):
        """You switched some loot on or off. The route stays as it is when it does not go past loot."""
        if self.trip and not self.with_quests():        # a route for loot stays on one map
            self.cancel_trip()
        if self.routed or self.routing():       # it did, or it does now
            self.refresh()
        else:
            self.load_loot()
            if not self.place:
                self.rank()

    def draw_loot(self):
        book, here = self.lootbook, self.quests.book.places.get(self.place) if self.quests.book else None
        self.view.show_loot([(*row, here.floor(row[0])) for row in book.layer(self.place, self.loot.goal())]
                            if book and here and self.loot.any(True) else [])

    def on_loot(self, book, found, error):
        if self.loading is book:
            self.loading = None
        if book is not self.quests.book:        # switched meanwhile
            self.load_loot()
            return
        if found is None:
            self.status("Could not load the loot: " + error)
            return
        self.lootbook = found
        self.refresh()

    def rank(self):
        """Works out what each map gives in your time, for the labels on the cards."""
        self.ranking += 1
        job, book = self.ranking, self.lootbook
        if not book or not self.loot.any() or not (self.looks.isChecked() or self.cfg["loot_route"]):
            self.on_ranked(job, {})
            return
        aim, minutes, pace = self.loot.goal(), self.cfg["loot_extra"], self.cfg["guide_pace"]

        def work():
            found = {}
            for name in self.grid.cards:
                if name in book.spots and job == self.ranking:
                    plan = book.add(Plan(), name, aim, minutes, pace=pace)
                    if plan.loot and plan.loot[0]:
                        found[name] = plan.loot[1] / (plan.loot[2] + AROUND), \
                            f"{plan.loot[0]} stop{'s' * (plan.loot[0] != 1)} in {plan.loot[2]:.0f} min"
            top = max((v for name, (v, _) in found.items() if name not in LOCKED), default=0)
            try:
                self.ranked.emit(job, {name: (found[name][1], found[name][0] == top and name not in LOCKED) if name in found else
                                       ("none here", False) for name in self.grid.cards})
            except RuntimeError:        # the window is closed
                pass
        threading.Thread(target=work, daemon=True).start()

    def on_ranked(self, job, tags):
        if job == self.ranking:
            for name, card in self.grid.cards.items():
                card.set_tag(tags.get(name))

    def loot_text(self):
        """How much loot the route takes in, above the plan"""
        if not self.routing():
            return ""
        if not self.lootbook:
            return "<p style='margin:3px 0'>Loading the loot…</p>"
        n, _, minutes = self.plan.loot or (0, 0, 0) if self.plan else (0, 0, 0)
        if not n:
            return "<p style='margin:3px 0'>Your loot is not on this map, or it takes more time than you gave it.</p>"
        return f"<p style='margin:3px 0'><b style='color:#f5c542'>{n} loot stop{'s' * (n != 1)}</b>. The whole route takes about {minutes:.0f} minutes" + (
            "." if self.start else ", from its first step. Click your spawn to begin there.") + "</p>"

    def arrange(self, _=None):
        """Shows the parts that belong to the cards or to an opened map."""
        opened = self.place is not None
        if self.stack.currentIndex() != opened:
            old = veil(self.stack)
            self.stack.setCurrentIndex(int(opened))
            if old:
                old.lift()
        self.back.setVisible(opened)
        self.hint.setText(f"<b style='font-size: 17px'>{self.place}</b>&nbsp;&nbsp; " + (
                              "<span style='color:#f5c542'>Where did you spawn? Click the nearest blue ?</span>" + (
                                  " Your extracts are set." if self.exits else "")
                              if self.asking() else
                              "This map comes after the transit."
                              if self.ahead() else
                              "In the game: O twice, then the screenshot key. Then “Raid screenshot”."
                              if self.in_raid_here() and not (self.start and self.exits) else
                              "")
                          if opened else "<b>Pick a map</b> to see your route"
                          if self.quests.active() or self.boosted() or self.looks.isChecked() else
                          "Press <b>Sync quests</b> to get your quests from the game, then pick a map")
        for b in (self.toggle, self.looks):
            b.setVisible(not opened)
        self.show_trip()
        names = [name for _, name in self.boosted()]
        self.boosts.setVisible(bool(names))
        self.boost_note.setText(f"<b>Boosting {html.escape(' and '.join(names))}</b>: you see only {'your' if names == ['you'] else 'their'} quests, "
                                "and so does everyone in the group.")
        self.parts.buttons["quests"].setVisible(self.with_quests())
        if not self.parts.buttons[self.parts.now()].isVisibleTo(self.parts):
            self.parts.choose("route")
        part = self.parts.now() if opened else ""
        self.parts.setVisible(opened)
        self.adding.setVisible(part == "quests")
        self.best.setVisible(part == "quests" and not self.adding.isChecked() and bool(self.shown()))
        self.adding.setText("Back to the quests of this raid" if self.adding.isChecked() else "Add quests")
        deck(self.adding, "back" if self.adding.isChecked() else "add")
        for w, on in ((self.loot, part == "loot" if opened else self.looks.isChecked()),
                      (self.quests, part == "quests" and self.adding.isChecked() if opened else self.toggle.isChecked()),
                      (self.mine, part == "quests" and not self.adding.isChecked()), (self.text, part == "route")):
            if not on:
                w.hide()                # first, or both would need room for a moment
            else:
                w.show()
        self.side.setVisible(opened or self.looks.isChecked() or self.toggle.isChecked())
        self.show_undo()
        self.show_clock()

    def show_part(self, part):
        """The part of the plan to see beside the map"""
        self.parts.choose(part)
        if part == "loot":
            self.load_loot()
        self.arrange()

    def count_parts(self):
        """How much there is in each part, on its button"""
        on = sum(i.checkState(0) == Qt.Checked for i in self.mine.items())
        for key, name, n in (("quests", "Quests", on), ("route", "Route", len(self.plan.stops) if self.plan else 0)):
            self.parts.buttons[key].setText(f"{name}  {n}" if n else name)

    def toggled(self, on):
        self.cfg["quests_list"] = on
        if on:
            self.looks.setChecked(False)
        self.arrange()
        self.save()

    def transits_toggled(self, on):
        self.cfg["use_transits"] = self.view.transits = on
        self.save()
        if self.place:
            self.make_plan()

    # ---- two maps in one raid
    def target(self):
        """The map you go on to from the opened one, or None"""
        return self.trip[1] if self.trip and self.trip[0] == self.place else None

    def ahead(self):
        """Whether you are looking at the map after the transit."""
        return bool(self.trip) and self.trip[1] == self.place

    def raid_on_trip(self):
        r = self.now()
        return bool(r and self.trip) and r["mode"] == self.quests.mode and r["place"] == self.trip[0]

    def fill_onward(self):
        menu, book, r = self.onward.menu(), self.quests.book, self.now()
        menu.clear()
        menu.addAction(self.ending)
        if not book or self.place not in book.places or self.ahead() or not self.with_quests():
            return
        menu.addSeparator()
        menu.addAction("Go on to another map in the same raid:").setEnabled(False)
        mine = self.own() | self.boost_quests()
        asked = {}
        for q, to, _ in book.ways(self.place, mine, self.finished()):
            asked.setdefault(to, []).append(q.name)
        count = {to: sum(q.id in mine and to in q.maps for q in book.quests) for to in book.transits(self.place)}
        read = [n for n in self.exits or {} if n.startswith("Transit to ")]
        for to in sorted(count, key=lambda t: (t not in asked, -count[t])):
            text = f"{to}:  {count[to]} of {'their' if self.helping() else 'your'} quests"
            if to in asked:
                text += ",  needed for " + " and ".join(dict.fromkeys(asked[to]))
            if read and "Transit to " + to not in read:
                text += "  (not on your list of extracts)"
            menu.addAction(text, lambda to=to: self.set_trip(to))
        if not count:
            menu.addAction("There is no transit on this map").setEnabled(False)

    def set_trip(self, to):
        """to: map to go on to from the opened one, or None to stay"""
        if self.ahead() or not self.quests.book or to and to not in self.quests.book.transits(self.place):
            return
        self.trip, self.end, self.kept = (self.place, to) if to else None, None, None
        if self.in_raid_here():
            self.now()["to"] = to
        if to:                          # one choice for both maps: quests that are off here are off there too
            here, there = self.off(), self.off(to)
            both = {q.id for q in self.shown() if self.place in q.maps or not q.maps}
            there[:] = [i for i in there if i not in both] + [i for i in here if i in both]
        self.save()
        self.arrange()
        self.refresh()

    def cancel_trip(self):
        if self.ahead():
            self.show_leg(0)
        self.set_trip(None)

    def show_leg(self, n):
        """Looks at the first or second map of the trip."""
        trip = self.trip
        if not trip or self.place == trip[n]:
            self.show_trip()
            return
        kept = self.kept if n == 0 else (self.start, self.spawn_y)
        self.open(trip[n], trip)
        self.kept = kept
        if n == 0 and kept and not self.in_raid_here():
            self.start, self.spawn_y = kept
            self.make_plan()

    def show_trip(self):
        r, trip = self.now(), self.trip
        been = r["been"][-1]["place"] if self.in_raid_here() and r.get("been") else ""
        self.bar.setVisible(self.place is not None and bool(trip or been))
        self.onward.setVisible(self.place is not None)
        for w in (*self.legs, self.arrow, self.stay):
            w.setVisible(bool(trip))
        self.through.setVisible(self.raid_on_trip())
        self.undo.setVisible(bool(been) and not trip)
        if trip:
            for n, b in enumerate(self.legs):
                b.setText(f"{n + 1}  {trip[n]}")
                b.setChecked(trip[n] == self.place)
            self.trip_text.setText("One raid, two maps. " + (
                "The bring list covers both." if self.target() else ""))
            self.through.setText(f"I took the transit: go to {trip[1]}")
        elif been:
            self.trip_text.setText(f"You came from <b>{been}</b> in this raid.")
            self.undo.setText(f"Not there yet: back to {been}")

    def go_through(self):
        """You took the transit: the raid goes on on the next map."""
        r, book = self.now(), self.quests.book
        if not self.raid_on_trip() or not book:
            return
        old, to = r["place"], self.trip[1]
        saved = self.quests.saved("quests_steps")
        ways = [(q, goal) for q, there, goal in book.ways(
            old, self.quests.active() - set(self.off(old)), saved) if there == to]
        saved += [goal for _, goal in ways]
        r.setdefault("been", []).append({k: r.get(k) for k in ("place", "since", "done", "path", "theirs", "start", "height", "exits", "to")}
                                        | {"ticked": [goal for _, goal in ways]})
        r.update(place=to, since=time.time(), done=[], path=[], theirs={}, start=None, height=0, exits=None, to=None)
        self.save()
        self.quests.fill()
        self.open(to)
        self.status(f"The raid goes on on {to}." + "".join(
            f" Ticked for {n}: the transit." for n in dict.fromkeys(q.name for q, _ in ways)))

    def go_back(self):
        """The transit was not taken after all."""
        r = self.now()
        if self.in_raid_here() and r.get("been"):
            old = r["been"].pop()
            ticked = old.pop("ticked")
            saved = self.quests.saved("quests_steps")
            saved[:] = [i for i in saved if i not in ticked]
            r.update({**old, "path": old["path"] or [], "theirs": old["theirs"] or {}} if "path" in old else old)
            self.save()
            self.quests.fill()
            self.open(r["place"])

    def shown(self):
        """Your quests for the opened map, and for the one after it"""
        mine, to = self.own(), self.target()
        return [q for q in self.quests.book.quests if q.id in mine and (
            not q.maps or self.place in q.maps or to in q.maps)] if self.quests.book else []

    def open(self, place, trip=None):
        r = self.now()
        if r and r.get("to") and r["mode"] == self.quests.mode and place in (r["place"], r["to"]):
            trip = r["place"], r["to"]
        self.trip, self.kept = trip, None
        self.place, self.start, self.end, self.plan, self.stop = place, None, None, None, 0
        self.spawn_y, self.exits, self.fresh, self.made, self.aside = 0, None, False, None, {}
        if self.in_raid_here():     # what a screenshot told earlier in this raid
            r = self.now()
            self.start, self.spawn_y, self.exits = r.get("start"), r.get("height", 0), r.get("exits")
        self.job += 1               # a plan still being made is for the old map
        self.asked += 1
        self.best.setEnabled(True)
        self.best.setText("Select recommended")
        self.text.say("Working out the route…" if place and self.quests.book else "")
        self.card.hide()
        self.adding.setChecked(False)
        self.show_part("quests" if place and not self.routing() and self.quests.book and not any(
            place in q.maps or not q.maps for q in self.quests.book.quests if q.id in self.own() | self.boost_quests()) else "route")
        self.quests.show_place(place)
        if place:
            self.view.open(place.lower().replace(" ", "-"))
            self.view.show_plan(Plan(), [], None)
        self.refresh()

    def off(self, place=None):
        """Quests you have but do not want to do on this map now."""
        return self.cfg["quests_off"].setdefault(self.quests.mode or "", {}).setdefault(place or self.place or "", [])

    def special(self):
        """Your quests that make you take a weapon or clothes along on this map. -> {quest id: what}"""
        book, done = self.quests.book, self.finished()
        return {q.id: what for q in self.shown() if (what := book.gear(q, self.place, done))} if book else {}

    def one_special(self):
        """You can only carry the gear of one quest: of several that are on, the one with the least left to do stays."""
        off, special = self.off(), self.special()
        on = [q for q in self.shown() if q.id in special and q.id not in off]
        if len(on) < 2 or self.in_raid_here():
            return
        left = lambda q: sum(g.raw.get("count") or 1 for g in q.goals if g.id not in self.finished())
        keep, before = min(on, key=lambda q: (not q.maps, left(q), q.name)), set(off)
        off += [q.id for q in on if q is not keep]
        self.chose(self.place, before, set(off))
        self.save()

    def recommend(self):
        if not self.quests.book or not self.recommender:
            return
        self.asked += 1
        job = self.asked
        self.best.setEnabled(False)
        self.best.setText("Thinking…")
        self.recommender(self.place, self.finished(), lambda raid, error: self.recommended.emit(job, raid, error))

    def on_recommended(self, job, raid, error):
        if job != self.asked:
            return
        self.best.setEnabled(True)
        self.best.setText("Select recommended")
        if raid is None or raid.place != self.place:
            if self.place and (error or raid is None):
                self.mine.note = "Could not work it out: " + error if error else "None of your quests has something to do here in a raid."
                self.mine.color()
            return
        ids, before = {q.id for q in raid.quests}, set(self.off())
        self.set_off([q.id for q in self.shown() if q.id not in ids and (not q.maps or self.place in q.maps)]
                     + [i for i in before if i not in {q.id for q in self.shown()}])
        self.chose(self.place, None, set(self.off()))
        done = len(raid.finishes) + len(raid.hand_in)
        self.mine.place = self.place
        self.mine.note = f"Recommended: {len(ids)} quest{'s' * (len(ids) != 1)}, about {raid.minutes:.0f} minutes" + (
            f". You can finish {done} of them." if done else ".")
        self.refresh()

    def set_off(self, ids):
        self.off()[:] = ids
        if self.target():
            there, both = self.off(self.target()), {q.id for q in self.shown()}
            there[:] = [i for i in there if i not in both] + list(ids)
        self.save()
        self.later.start()

    # ---- boosting somebody in the group: only their quests
    def helping(self):
        """Whether only others are boosted: your own quests are out of sight then"""
        return bool(who := self.boosted()) and all(name != "you" for _, name in who)

    def own(self):
        """Your quests that count for the maps now"""
        return set() if self.helping() else self.quests.active()

    def boost_quests(self):
        """The quests of all who are boosted, on any map. -> {quest ids}"""
        now = self.shared("")[0] if self.boosted() and self.quests.book else {}
        return {q.id for q in self.quests.book.quests if any(g.id in now for g in q.goals)} if now else set()

    def boost_moved(self):
        """Whether somebody else is boosted than at the last look"""
        return self.helped is not None and self.helped != {i for i, _ in self.boosted()}

    def team(self):
        """What you keep about the steps of others on this map: in a raid it stays with the raid. None if there are none"""
        if self.in_raid_here():
            return self.now()
        if not self.boosted() or not self.place:
            return None
        for key in ("done", "path", "mine", "hide"):
            self.aside.setdefault(key, [])
        return self.aside

    # ---- the same raid for everyone in the group
    def theirs(self):
        """Steps on your map that only others need, those they did meanwhile too. -> {goal id: names}"""
        r = self.team()
        if r is None:
            return {}
        now, _ = self.shared(self.place)
        return {g: now.get(g) or ["your group"] for g in r.get("theirs", {})}

    def their_quests(self):
        """The quests of the others in your raid. -> {quest id: names}, also those you have too"""
        book, out = self.quests.book, {}
        now = self.shared(self.place)[0] if self.team() is not None and book and self.with_quests() else {}
        for q in book.quests if now else ():
            names = [n for g in q.goals for n in now.get(g.id, ())]
            if names:
                out[q.id] = list(dict.fromkeys(names))
        return out

    def quests_ticked(self, ids):
        """ids: what is unticked in the list. A quest of the others is only hidden for you, and what you switched off
        before the raid stays off for you while they do it."""
        theirs, r, off = self.their_quests(), self.team(), set(ids)
        if self.helping():              # what you switched off for yourself stays as it is
            r["hide"] = [i for i in ids if i in theirs]
            self.save()
            self.later.start()
            return
        if theirs:
            before = set(r.get("hide", []))
            r["hide"] = [i for i in ids if i in theirs]
            mine, was = self.quests.active(), set(self.off())
            for i in theirs:
                if i in off and i not in before and i in mine:
                    was.add(i)
                elif i not in off and i in before:
                    was.discard(i)
            off = {i for i in off if i not in theirs} | {i for i in was if i in theirs}
        self.set_off([i for i in off if i in self.quests.active()])

    def skip(self, goal, on=True):
        """Leaves a step out of this raid, or brings it back. Not for the next raid, and it does not count as done."""
        if self.in_raid_here():
            r = self.now()
            r["skip"] = [g for g in r.get("skip", []) if g != goal] + [goal] * on
            self.save()
            self.status("Skipped for this raid. You can bring it back at the end of the plan." if on else "The step is back.")
            QTimer.singleShot(0, self.refresh)      # after the click is over: the card is made again

    def skipped_text(self):
        """The skipped steps, below the plan"""
        skip = set(self.now().get("skip", [])) if self.in_raid_here() else ()
        rows = [(q.name, g.text, g.id) for q in self.quests.book.quests for g in q.goals if g.id in skip] if skip and self.quests.book else []
        rows += [("Loot", "A place on the way", g) for g in skip if g.startswith(MARK)]
        return "<h3>Skipped in this raid</h3>" + "".join(
            f"<p style='margin:3px 0'>• {html.escape(text)} <span style='color:#a8b2bb'>{html.escape(name)}</span> &nbsp;"
            f"<a style='color:#5eb3ff' href='back:{urllib.parse.quote(goal, safe='')}'>Bring back</a></p>"
            for name, text, goal in rows) if rows else ""

    def meet(self):
        """Somebody in your raid knows where you all spawned: then you do not need a screenshot for it."""
        if self.asking():
            start, exits, name = self.meeting(None)
            if start:
                self.start, self.spawn_y, self.exits = (start[0], start[2]), start[1], self.exits or exits or None
                self.fresh = True
                self.remember()
                self.status(f"Your spawn and extracts come from {name}. Wrong? Make a raid screenshot, or click your own spawn.")

    def refresh(self):
        """Your quests changed: new numbers on the cards, new lists, new plan."""
        if self.boost_moved():
            r = self.team() or {}       # begin again with what others need, but keep what was done for them
            kept = {*r.get("mine", []), *r.get("done", [])}
            r["theirs"], r["hide"] = {g: only for g, only in r.get("theirs", {}).items() if g in kept}, []
            self.fresh = self.fresh or not self.in_raid_here()
        self.helped = {i for i, _ in self.boosted()}
        self.show_undo()
        self.load_loot()
        self.arrange()
        if not self.place:
            self.rank()
        book, mine = self.quests.book, self.own() | self.boost_quests()
        for name, card in self.grid.cards.items():
            quests = [q for q in book.quests if name in q.maps] if book else None
            card.mark(quests and len(quests), sum(q.id in mine for q in quests or []))
        if self.place:
            self.one_special()
            to, off = self.target(), set(self.off())
            if to:                      # quests that are only for the next map follow the choice made there
                later = {q.id for q in self.shown() if q.maps and self.place not in q.maps}
                off = off - later | set(self.off(to)) & later
            theirs = self.their_quests()
            mine = {q.id for q in self.shown()}
            off = off - theirs.keys() | set(self.team().get("hide", [])) & theirs.keys() if theirs else off
            self.mine.fill(self.place, [q for q in book.quests if q.id in mine or q.id in theirs] if book else [], off, to or "",
                           self.friends, {i: names for i, names in theirs.items() if i not in mine}, self.special(),
                           [name for _, name in self.boosted()])
            self.meet()
            self.mine.set_players(self.players(), self.helped)
            self.later.start()

    # ---- plan
    def pick_start(self, at):
        self.start, self.spawn_y = at, 0
        if at and self.quests.book and self.place in self.quests.book.places:       # the floor of the spawn you clicked
            self.spawn_y = next((y for x, y, z in self.quests.book.places[self.place].spawns
                                 if math.dist((x, z), at) < 1), 0)
        self.fresh = at is not None and self.in_raid_here()
        if at is None:
            self.end = self.exits = None
        self.remember()
        self.make_plan()

    def pick_exit(self, name):
        to = name[11:] if name.startswith("Transit to ") else ""
        if to and not self.ahead():
            self.set_trip(None if self.target() == to else to)
            return
        if self.target():
            self.set_trip(None)
        self.end = None if self.end == name else name
        self.make_plan()

    def asking(self):
        """In a raid without a known spawn: any route would be a guess."""
        return self.in_raid_here() and not self.start

    def remember(self):
        """Keeps your start and extracts with the raid, for when the app or the map is closed."""
        if self.in_raid_here():
            self.now().update(start=self.start, height=self.spawn_y, exits=self.exits)
            self.save()
        self.arrange()

    @staticmethod
    def game_shots():
        """Where the game saves its own screenshots"""
        return str(Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation))
                   / "Escape from Tarkov" / "Screenshots")

    def latest_shot(self):
        """Reads the screenshot that you just made in the game. If there is none, you choose one."""
        raid = self.now()
        got = raidshot.newest(self.game_shots(), raid["since"]) if raid else None
        if not got:
            self.status("No Tarkov screenshot from the last 5 minutes of this raid found: choose one yourself.")
            self.choose_shot()
            return
        old = got[1]
        self.picked = "Took your screenshot from " + (f"{old:.0f} seconds ago. " if old < 90 else f"{old / 60:.0f} minutes ago. ")
        self.read_shots([got[0]])

    def choose_shot(self):
        own = self.game_shots()         # those hold your position, so they come first
        folder = own if Path(own).is_dir() else self.cfg["shots_folder"]
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose your raid screenshot", folder if Path(folder).is_dir() else "",
                                                "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if paths:
            self.cfg["shots_folder"] = str(Path(paths[0]).parent)
            self.save()
            self.read_shots(paths)

    def read_shots(self, shots):
        """shots: paths, or pictures from the clipboard"""
        if self.ahead() and self.raid_on_trip():
            self.open(self.trip[0])
        self.given = shots
        raid, book, place = self.now(), self.quests.book, self.place
        folders = {self.game_shots(), self.cfg["shots_folder"] or self.game_shots()}
        if not self.in_raid_here() or not book:
            return
        self.shot.setEnabled(False)
        self.status("Reading your raid screenshot…")
        asked = time.time()

        def work():
            try:
                found = [raidshot.read(Path(s).name, scan.read_image(s), book.places, place) if isinstance(s, str)
                         else raidshot.read("", s, book.places, place) for s in shots]
                if not any(f.spot for f in found):      # made with Windows: the game may have saved one too
                    last = shots[-1]
                    found[-1].spot = raidshot.nearby(folders, Path(last).stat().st_mtime if isinstance(last, str) else asked)
                    found[-1].borrowed = True
                self.shot_read.emit(raid, found, "")
            except Exception as e:
                self.shot_read.emit(raid, [], str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_shot(self, raid, shots, error):
        self.shot.setEnabled(True)
        picked, self.picked = self.picked, ""
        if raid is not self.now() or not self.in_raid_here():      # that raid is over
            return
        if error:
            self.status(picked + "Could not read the screenshot: " + error)
            return
        spot = next((s.spot for s in reversed(shots) if s.spot), None)
        exits = {}
        for s in shots:
            exits.update(s.exits)
        other = next((s.other for s in shots if s.other), "")
        if other and not exits and other == self.target():      # you are already through the transit
            self.go_through()
            self.picked = picked
            self.read_shots(self.given)
            return
        if other and not exits:
            self.status(picked + f"These are extracts of {other}, but this raid is on {self.place}. Nothing was changed.")
            return
        off_map = spot and not self.view.covers(spot[0], spot[2])
        if off_map:
            spot = None
            off_map = not any(s.borrowed for s in shots)    # that picture was of another raid
        if spot:
            self.start, self.spawn_y = (spot[0], spot[2]), spot[1]
            raid.update(done=[], path=[], theirs={})     # go on from here: finished steps leave the map
        if exits:
            self.exits, self.end = exits, None
        said = ["Found where you are." if spot else
                f"The place in the file name is not on {self.place}." if off_map else
                "Your extracts are set." if exits and self.start else
                "Your extracts are set. Now click the blue ? where you spawned: a picture made with Windows does not "
                "hold your position, only one that the game saves itself." if exits else
                "No position or extracts found. In the game, press O twice and then Print Screen."]
        if exits:
            said.append(f"{len(exits)} extract{'s' * (len(exits) != 1)} read: {', '.join(exits)}.")
        elif spot:
            said.append("No extracts read" + (", keeping the ones from before." if self.exits else
                        ": press O twice in the game before you take the screenshot."))
        self.status(picked + " ".join(said))
        if spot or exits:
            self.fresh = True
            self.remember()
            self.make_plan()

    def exits_text(self):
        """Your extracts, above the plan"""
        ask = "<h3 style='color:#f5c542'>Where did you spawn?</h3><p style='margin:3px 0'>Click the nearest blue ? on " \
            "the map. Until then the order of the steps below means nothing.</p>" if self.asking() else ""
        for quest, to in dict.fromkeys(self.plan.wants) if self.plan and not self.ahead() else ():
            if to != self.target():
                ask += f"<p style='margin:3px 0'><b>{html.escape(quest)}</b> needs the transit to {html.escape(to)}. " \
                       f"<a style='color:#5eb3ff' href='trip:{urllib.parse.quote(to)}'>Plan both maps</a></p>"
        exits = {n: sure for n, sure in (self.exits or {}).items()
                 if self.transits.isChecked() or not n.startswith("Transit to ")}
        if not exits:
            return ask
        return ask + "<h3>Your extracts</h3><p style='margin:3px 0'>" + ", ".join(
            html.escape(n) + ("" if sure else " <span style='color:#f5c542'>(???)</span>")
            for n, sure in exits.items()) + "</p>" + (
            "" if all(exits.values()) else "<p style='margin:3px 0'><span style='color:#a8b2bb'>??? may be closed or "
            "need something. The route avoids these when it can.</span></p>")

    def later_text(self):
        """What waits after the transit, below the plan"""
        to, plan = self.target(), self.plan
        if not to or not plan or plan.later is None:
            return ""
        e, todo = html.escape, plan.later.todo
        return f"<h3>Then: {e(to)}</h3><p style='margin:3px 0'>" + (
            f"{len(todo)} quest{'s' * (len(todo) != 1)} to work on: {e(', '.join(todo))}."
            if todo else "None of your quests has something to do there.") + \
            f" <a style='color:#5eb3ff' href='leg:{urllib.parse.quote(to)}'>Look at {e(to)}</a></p>"

    def finished(self):
        """Steps that are done. In a raid also those that somebody else needed, when you or they did them."""
        done, r = set(self.quests.saved("quests_steps")) | self.looted, self.team()
        if r is not None:
            now, _ = self.shared(self.place)
            theirs = r.get("theirs", {})
            done = done - theirs.keys() | set(r.get("mine", [])) | {g for g in theirs if g not in now}
        return done

    def make_plan(self):
        book = self.quests.book
        if not book or self.place not in book.places:
            return
        place, end, have = self.place, self.end, self.exits
        self.routed = self.routing()
        transits, to = self.transits.isChecked(), self.target()
        mine, finished = self.own() - set(self.off()), self.finished()
        if to:
            end, there, known = "Transit to " + to, self.own() - set(self.off(to)), set(finished)
            if self.boosted():
                there = self.add_boosted(to, there, known)
        r, path, extra, skip = self.now() if self.in_raid_here() else None, [], set(), set()
        if r:       # steps done in this raid stay on the map, in the order you did them. The route goes on from the last one
            path, skip = [p for p in r.get("path", []) if p[0] in r["done"]], set(r.get("skip", []))
        if self.team() is not None:
            extra = self.add_theirs(mine, finished)
        own = mine, (finished - set(r["done"]) if r else set(finished)) | skip     # what to bring is only for your own quests
        finished = finished | skip | self.not_theirs(mine | extra, mine)
        found, minutes = self.lootbook, 0
        if found and self.routing():
            aim, minutes = self.loot.goal(), self.cfg["loot_extra"]
        if not self.with_quests():
            mine, extra = set(), set()
        helping = self.helping()            # then what to bring is for them
        gone = skip | self.looted if r else skip        # loot that is not there any more
        pace = self.cfg["guide_pace"]
        # the height is only known from a screenshot: 0 is close enough for a route
        start = (self.start[0], self.spawn_y, self.start[1]) if self.start else None
        if r and start:
            start, exits, _ = self.meeting(start)
            have = have or exits or None
        if r:                       # nothing new: the order stays while you tick things off
            theirs = r.get("theirs", {})
            new = (id(book), place, start, end, repr(have), transits, to, frozenset(mine), frozenset(extra), frozenset(theirs), frozenset(skip),
                   frozenset(finished - set(r["done"]) - set(theirs) - self.looted), minutes and (repr(aim), minutes, id(found), pace))
            if new == self.made and self.plan:
                self.show_text()
                self.draw()
                return
            self.made = new
        else:
            self.made = None
        self.job += 1           # only now: a plan that is still being made for the same things has to count
        job = self.job

        def work():
            try:
                here = tuple(path[-1][1]) if path else start
                plan = book.plan(place, mine | extra, finished, here, end, have, transits)
                if extra and not helping:
                    bring = book.plan(place, *own, route=False)
                    plan.bring, plan.needs, plan.hand_in, plan.wants = bring.bring, bring.needs, bring.hand_in, bring.wants
                if to:
                    plan.later = book.plan(to, there, known, route=False)
                    book.add_later(plan, plan.later, to)
                if minutes:
                    found.add(plan, place, aim, minutes, here, pace, end, have, transits, gone)
                if path:
                    been = []
                    for goal, spot, *task in path:
                        if been and list(been[-1].spot) == spot:
                            been[-1].tasks.append((*task, goal))
                        else:
                            been.append(Stop(tuple(spot), [(*task, goal)]))
                    plan.stops = been + plan.stops
                    if not plan.end:        # all done: where to go now
                        some = book.exits(place, end, have, transits)
                        plan.end = min(some, key=lambda e: book.places[place].metres(here, e[1]), default=None)
                    book.connect(plan, place, start)
                self.planned.emit(job, plan, "")
            except Exception as e:
                self.planned.emit(job, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def add_theirs(self, mine, finished):
        """Remembers what the others in your raid need and you do not. Changes finished to fit. -> ids of their quests
        mine: the quests that you do in this raid"""
        r, book, (now, did) = self.team(), self.quests.book, self.shared(self.place)
        theirs, hide, over, out = r.setdefault("theirs", {}), set(r.get("hide", [])), set(r.get("mine", [])), set()
        saved = set(self.quests.saved("quests_steps"))
        for g in [g for g in theirs if g not in now and g not in did and g not in over]:
            del theirs[g]                   # skipped by them, or they are out of the raid
        for q in book.quests:
            for g in q.goals:
                if g.id in now and g.id not in theirs and g.id not in over and (q.id not in mine or g.id in saved):
                    theirs[g.id] = q.id not in self.quests.active() or g.id in saved      # whether it is nothing for your own progress
                if g.id in theirs:
                    if q.id in hide:
                        finished.add(g.id)
                    else:
                        out.add(q.id)
                        finished.difference_update([g.id] if g.id in now and g.id not in over else [])
        return out

    def add_boosted(self, place, mine, finished):
        """The quests of those who are boosted on the map after the transit. Changes finished to fit. -> mine with these"""
        now, hide, out = self.shared(place)[0], set((self.team() or {}).get("hide", [])), set(mine)
        for q in self.quests.book.quests:
            some = {g.id for g in q.goals if g.id in now}
            if some and q.id not in hide:
                finished -= some
                if q.id not in mine:
                    finished |= {g.id for g in q.goals} - some
                out.add(q.id)
        return out

    def not_theirs(self, quests, mine):
        """The steps of the others' quests that nobody has to do, so that they are not on the map"""
        theirs = (self.team() or {}).get("theirs", {})
        return {g.id for q in self.quests.book.quests if q.id in quests and q.id not in mine for g in q.goals if g.id not in theirs}

    def show_text(self, error=""):
        names = [name for _, name in self.boosted()]
        nothing = f"<p style='margin:3px 0'>{html.escape(' and '.join(names))} {'have' if len(names) > 1 or names == ['you'] else 'has'} nothing " \
                  "to do on this map now.</p>" if names and self.plan and not (self.plan.stops or self.plan.anywhere) else ""
        self.text.show_plan(self.plan, self.owned(), self.start is not None, error, nothing + self.exits_text() + self.loot_text(),
                            self.later_text() + self.skipped_text(), theirs=self.theirs(), skip=self.in_raid_here())
        self.count_parts()

    def on_planned(self, job, plan, error):
        if job != self.job or not self.place or not self.quests.book:       # outdated
            return
        old = self.again or (self.plan.stops[self.stop - 1].tasks[0][3] if self.stop and self.plan else None)
        self.again = None
        self.plan = plan
        self.show_text(error)
        # the card stays with its step, also when that has another number now
        self.stop = next((n for n, s in enumerate(plan.stops if plan else [], 1)
                          if any(t[3] == old for t in s.tasks)),
                         min(self.stop, len(plan.stops)) if plan else 0)     # it is gone: the one after it
        if self.fresh and plan:         # a new route: begin at its first step
            self.fresh, self.stop = False, 0 if self.asking() else min(1, len(plan.stops))
        self.draw()
        if self.seek and plan:
            quest, self.seek = self.seek, None
            self.show_quest(quest)

    def draw(self):
        if self.plan:
            self.view.show_plan(self.plan, self.quests.book.places[self.place].exits, self.start,
                                self.stop, self.finished(), self.exits,
                                self.quests.book.places[self.place].spawns if self.asking() else (), self.quests.book.places[self.place].asks)
        if self.stop:
            self.card.show_stop(self.stop, len(self.plan.stops), self.plan.stops[self.stop - 1].tasks,
                                self.finished(), self.plan.links, self.waiting, self.for_all,
                                self.plan.legs.get(self.stop, ()), self.theirs(), self.in_raid_here())
        else:
            self.card.hide()

    def show_stop(self, n):
        if self.plan and self.quests.book and 0 <= n <= len(self.plan.stops):
            self.stop = n
            self.draw()
            if n:
                self.view.setFocus()        # for the arrow keys
                self.view.reveal(self.plan.stops[n - 1].spot, self.card.height() + 14)

    def step(self, way):
        if self.plan and self.plan.stops:
            self.show_stop(max(1, min(len(self.plan.stops), self.stop + way)))

    def show_quest(self, quest):
        name, maps = next(((q.name, q.maps) for q in self.quests.book.quests if q.id == quest), (None, []))
        if self.target() in maps and self.place not in maps:       # it is on the next map: show it there
            self.show_leg(1)
            self.seek = quest
            return
        n = next((n for n, s in enumerate(self.plan.stops if self.plan else [], 1)
                  if any(t[0] == name for t in s.tasks)), 0)
        self.show_stop(n)
        if not n:
            self.status("This quest has no known place on this map, or it is switched off.")

    def everyone_done(self, goal):
        self.give(goal, True)
        self.step_done(goal, True)

    def step_done(self, goal, on):
        if not on and self.for_all(goal):
            self.give(goal, False)      # it was not done after all, for nobody
        r = self.team()
        if r is not None:               # where you did it, for a route that goes on from there
            at = next(((s, t) for s in self.plan.stops for t in s.tasks if t[3] == goal), None) if on and self.plan else None
            r["path"] = [p for p in r.get("path", []) if p[0] != goal] + ([[goal, list(at[0].spot), *at[1][:3]]] if at else [])
            r["mine"] = [g for g in r.get("mine", []) if g != goal] + [goal] * on
        if goal.startswith(MARK):       # loot: only counts for this raid
            done = self.now()["done"] if self.in_raid_here() else []
            (self.looted.add if on else self.looted.discard)(goal)
            done[:] = [g for g in done if g != goal] + [goal] * on
            if self.in_raid_here():
                self.now()["looted"] = sorted(self.looted)
                self.save()
            QTimer.singleShot(0, self.draw)
            return
        saved = self.quests.saved("quests_steps")
        lists = [saved, r["done"]] if r is not None else [saved]
        if r and r.get("theirs", {}).get(goal):     # a step of somebody else: nothing for your own quests
            lists = [r["done"]]
        for l in lists:
            if on and goal not in l:
                l.append(goal)
            elif not on and goal in l:
                l.remove(goal)
        ticks = self.quests.saved("map_ticks")
        ticks[:] = [g for g in ticks if g != goal][-49:] + [goal] * on
        self.save()
        self.show_undo()
        self.quests.fill()
        # after the click is over: the card is made again
        QTimer.singleShot(0, self.make_plan)

    def last_done(self):
        """The step you marked last on a map, if it still is. -> (quest, goal) or None"""
        finished = self.finished()
        goal = next((g for g in reversed(self.quests.saved("map_ticks")) if g in finished), None)
        return next(((q, g) for q in self.quests.book.quests for g in q.goals if g.id == goal),
                    None) if goal and self.quests.book else None

    def show_undo(self):
        last = self.last_done()
        self.undo_step.setVisible(bool(last and self.place))
        if last:
            quest, goal = last
            self.undo_step.setText("Undo")
            self.undo_step.setToolTip(f"<qt>Take back the last step that you marked as done (Ctrl+Z):<br><b>{html.escape(quest.name)}</b><br>"
                                      f"{html.escape(goal.text)}</qt>")

    def undo_done(self):
        """Takes back the last “Done” on a map. Press again for the one before it."""
        last = self.last_done()
        if not last:
            return
        quest, goal = last
        self.again = goal.id
        self.step_done(goal.id, False)
        if self.in_raid_here():         # the plan stays as it is
            self.again = None
            n = next((n for n, s in enumerate(self.plan.stops if self.plan else [], 1)
                      if any(t[3] == goal.id for t in s.tasks)), 0)
            if n:
                self.stop = n
        self.status(f"Not done any more: {quest.name}, {goal.text}")

    # ---- raid
    def now(self):
        """The raid you are in: {mode, place, since, done}, or None"""
        return self.cfg["raid"]

    def in_raid_here(self):
        r = self.now()
        return bool(r) and r["place"] == self.place and r["mode"] == self.quests.mode

    def takes_shots(self):
        return self.in_raid_here() or self.ahead() and self.raid_on_trip()

    def show_clock(self):
        r = self.now()
        self.raid.setVisible(bool(r or self.place))
        self.shot.setVisible(self.in_raid_here())
        look(self.raid, "danger" if r else "go")
        self.raid.setText(f"Leave raid  ·  {r['place']}  {self.time_text()}" if r else "Enter raid")

    def time_text(self):
        r, book = self.now(), self.quests.book
        gone = max(0, int(time.time() - r["since"]))
        length = book.places[r["place"]].minutes * 60 if book and r["place"] in book.places else 0
        text = f"{gone // 60}:{gone % 60:02}"
        if length:
            left = length - gone
            text += f"  ({left // 60}:{left % 60:02} left)" if left > 0 else "  (time is up)"
        return text

    def raid_clicked(self):
        r = self.now()
        if not r:
            if not self.quests.book:
                return
            if self.ahead():            # the raid begins on the first map
                self.show_leg(0)
            self.cfg["raid"] = dict(mode=self.quests.mode, place=self.place, since=time.time(), done=[], path=[], theirs={}, mine=[], skip=[], hide=[],
                                    to=self.target(), had=list(self.quests.saved("quests_steps")))
            self.looted = set()
            self.show_part("route")
            self.remember()         # a start you clicked before
            self.refresh()          # the quests of the others in this raid
            if self.asking():
                self.show_stop(0)
            elif self.plan and self.plan.stops and not self.stop:
                self.show_stop(1)
        elif r["mode"] != self.quests.mode or not self.quests.book:
            mode = next((k for k, v in prices.MODES.items() if v == r["mode"]), r["mode"])
            self.status(f"This raid was started in {mode}. Switch your profile to {mode} at the top right to leave it.")
        else:
            self.leave()

    def leave(self):
        r, book, mine = self.now(), self.quests.book, self.quests.active()
        if not self.with_quests():      # nothing to tick off
            self.finish([], [], [], {})
            self.status("The raid is over.")
            return
        legs = [b["place"] for b in r.get("been", [])] + [r["place"]]
        off = {leg: set(self.cfg["quests_off"].get(r["mode"], {}).get(leg, [])) for leg in legs}
        yours = [q for q in book.quests if q.id in mine]
        here = [q for q in yours if any(q.id not in off[leg] and (leg in q.maps or not q.maps) for leg in legs)]
        if self.helping():              # you went for their quests: of your own only those that are the same
            seen = {g for part in (*r.get("been", []), r) for g in part.get("theirs") or {}}
            here = [q for q in yours if any(g.id in seen for g in q.goals)]
        done, steps = self.quests.saved("quests_done"), set(self.quests.saved("quests_steps"))
        before = set(r["had"]) if "had" in r else steps - set(r.get("mine", []))     # a raid from before an update has no "had"
        ids = {i for leg in legs if leg in book.places for i in book.places[leg].ids}
        last = book.places[r["place"]].ids if r["place"] in book.places else ()
        group = self.players()          # you first, empty without a group
        dead = bool(group) and group[0][2]
        dialog = LeaveDialog(self, " → ".join(legs), self.time_text(),
                             Debrief(yours, {q.id for q in here}, steps, before, ids, last, dead),
                             lambda ids: book.unlocked(ids, mine, done, self.level()))
        left = dialog.exec() == LeaveDialog.Accepted
        if left and dialog.to_sync:
            self.finish([], [], [], dialog.step_states())
            self.quests.syncer.start(self.window())
        elif left:
            self.finish(dialog.completed(), dialog.added(), dialog.failed, dialog.step_states())
        dialog.deleteLater()

    def finish(self, completed, added, failed, steps):
        """Saves what the raid brought."""
        self.quests.store(completed, added, failed, steps)
        self.cfg["raid"], self.looted, self.made = None, set(), None
        self.start = self.end = self.exits = self.trip = self.kept = None
        self.spawn_y, self.stop = 0, 0
        self.save()
        self.arrange()
        self.quests.fill()
        self.refresh()
        self.draw()
        self.show_clock()
        self.status(f"Raid saved: {len(completed)} quest{'s' * (len(completed) != 1)} completed, "
                    f"{len(added)} new one{'s' * (len(added) != 1)} added.")
