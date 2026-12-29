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

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core import prices
from ..core.keys import API_TTL, WIKI, _values
from .map_view import MapView
from ..core.planner import Plan
from .quest_panels import PlanPanel, QuestPanel
from .raid_panels import LeaveDialog, RaidList, StepCard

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
GAP, RADIUS = 10, 10
GOLD = QColor(199, 161, 74)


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


def _font(size, weight=QFont.Normal, spacing=0.0):
    f = QFont("Bahnschrift")
    f.setPixelSize(max(9, round(size)))
    f.setWeight(weight)
    f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


class MapCard(QWidget):
    clicked = Signal(str)

    def __init__(self, name, parent):
        super().__init__(parent)
        self.name, self.raid, self.bosses = name, "", ""
        self.total, self.mine = None, 0     # quests on this map | the ones you have
        self.image = self.scaled = None
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)      # repaints when the mouse enters or leaves

    def set_facts(self, raid, bosses):
        self.raid, self.bosses = raid, bosses
        self.setToolTip("<qt><b>{}</b><br>{}{}</qt>".format(*map(html.escape, (
            self.name, raid)), "<br>Bosses: " + html.escape(bosses) if bosses else ""))
        self.update()

    def set_image(self, image):
        self.image, self.scaled = image, None
        self.update()

    def mark(self, total, mine):
        self.total, self.mine = total, mine
        self.update()

    def mouseReleaseEvent(self, e):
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
        hover = self.underMouse()
        shape = QPainterPath()
        shape.addRoundedRect(box.adjusted(1, 1, -1, -1), RADIUS, RADIUS)
        p.setClipPath(shape)
        if self.image:
            p.drawPixmap(box, self.picture(), QRectF(self.picture().rect()))
        else:
            back = QLinearGradient(box.topLeft(), box.bottomRight())
            back.setColorAt(0, QColor(58, 58, 54))
            back.setColorAt(1, QColor(30, 30, 28))
            p.fillRect(box, back)
        shade = QLinearGradient(0, box.height() * 0.3, 0, box.height())     # makes the text readable
        shade.setColorAt(0, QColor(0, 0, 0, 0))
        shade.setColorAt(0.55, QColor(8, 8, 8, 150))
        shade.setColorAt(1, QColor(8, 8, 8, 235))
        p.fillRect(box, shade)
        if hover:
            p.fillRect(box, QColor(255, 255, 255, 14))

        h, left = box.height(), 16
        width = box.width() - 2 * left
        small = _font(min(15, max(12, h * 0.065)))
        line = QFontMetricsF(small).height() + 2
        y = h - 14
        for text, color in ((self.bosses or self.raid and "No boss", GOLD.lighter(125) if self.bosses
                             else QColor(150, 150, 145)), (self.raid, QColor(225, 225, 220))):
            if text:
                p.setFont(small)
                p.setPen(color)
                p.drawText(QPointF(left, y - QFontMetricsF(small).descent()),
                           QFontMetricsF(small).elidedText(text, Qt.ElideRight, width))
                y -= line
        size = min(30, max(17, h * 0.13))
        title = _font(size, QFont.Bold, 1.5)
        wide = QFontMetricsF(title).horizontalAdvance(self.name.upper())
        if wide > width:
            title = _font(size * width / wide, QFont.Bold, 1.2)
        p.setFont(title)
        p.setPen(Qt.white)
        base = y - 4 - QFontMetricsF(title).descent()
        p.drawText(QPointF(left, base), self.name.upper())
        top = base - QFontMetricsF(title).capHeight() - 11
        p.fillRect(QRectF(left, top, 64 if hover else 34, 3), GOLD)

        if self.total:
            n = self.mine or self.total
            text = f"{n}{' active' * bool(self.mine)} quest{'s' * (n != 1)}"
            wide = QFontMetricsF(small).horizontalAdvance(text) + 18
            badge = QRectF(box.width() - wide - 10, 10, wide, line + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(GOLD if self.mine else QColor(15, 15, 15, 200))
            p.drawRoundedRect(badge, 6, 6)
            p.setFont(small)
            p.setPen(Qt.black if self.mine else QColor(235, 235, 230))
            p.drawText(badge, Qt.AlignCenter, text)

        p.setClipping(False)
        p.setPen(QPen(GOLD, 2) if hover else QPen(QColor(255, 255, 255, 38), 1))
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
            threading.Thread(target=lambda: self.finished.emit(pictures(self.got_image.emit)),
                             daemon=True).start()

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
        self.status("Could not download all map pictures. Open Maps again to retry." if missing
                    else "Map pictures: Escape from Tarkov Wiki. Raid info: tarkov.dev.")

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

    def __init__(self, status, cfg, save, owned, level):
        """owned: function that gives the ids of the items in the last screenshot,
        level: function that gives your level"""
        super().__init__()
        self.cfg, self.save, self.owned, self.level, self.status, self.mode = cfg, save, owned, level, status, None
        self.place, self.start, self.end, self.plan, self.job, self.stop = None, None, None, None, 0, 0
        self.grid = MapGrid(status)
        self.view = MapView()
        self.card = StepCard(self.view)
        self.quests = QuestPanel(cfg, save)
        self.mine = RaidList()
        self.text = PlanPanel()
        style = ("QPushButton {font-weight: bold; padding: 5px 16px; background: #333; color: #ccc;"
                 " border: 1px solid #555; border-radius: 5px} QPushButton:checked {background: #c7a14a; color: black}")
        self.back = QPushButton("←  All maps")
        self.toggle = QPushButton("Quest list", checkable=True, checked=cfg["quests_open"])
        self.adding = QPushButton("Add quests", checkable=True)
        self.adding.setToolTip("Show all quests of this map, to tick the ones you have")
        self.raid = QPushButton()
        for b in (self.back, self.toggle, self.adding):
            b.setStyleSheet(style)
        self.hint = QLabel()
        top = QHBoxLayout()
        top.addWidget(self.back)
        top.addWidget(self.hint)
        top.addStretch()
        top.addWidget(self.raid)
        top.addWidget(self.adding)
        top.addWidget(self.toggle)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.grid)
        self.stack.addWidget(self.view)
        self.side = QSplitter(Qt.Vertical)
        self.side.setFixedWidth(430)
        self.side.setChildrenCollapsible(False)
        self.side.addWidget(self.quests)
        self.side.addWidget(self.mine)
        self.side.addWidget(self.text)
        self.side.setSizes([400, 400, 500])
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.stack, 1)
        body.addWidget(self.side)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(top)
        box.addLayout(body, 1)
        self.back.clicked.connect(lambda: self.open(None))
        self.toggle.toggled.connect(self.toggled)
        self.adding.toggled.connect(self.arrange)
        self.raid.clicked.connect(self.raid_clicked)
        self.quests.changed.connect(self.refresh)
        self.mine.changed.connect(self.set_off)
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
        self.text.stop_clicked.connect(self.show_stop)
        self.planned.connect(self.on_planned)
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
        if first and now and now["mode"] == mode:       # the app was closed during a raid
            self.open(now["place"])
        elif self.place:            # what the last screenshot holds may have changed
            self.later.start()
        self.show_clock()

    def arrange(self, _=None):
        """Shows the parts that belong to the cards or to an opened map."""
        opened = self.place is not None
        self.stack.setCurrentIndex(int(opened))
        self.back.setVisible(opened)
        self.hint.setText(f"<b style='font-size: 17px'>{self.place}</b>&nbsp;&nbsp; Click a number to see the step, "
                          "the map where you spawned, or a green exit. Right-click to reset."
                          if opened else "Tick the quests you have, then open a map to plan the raid.")
        self.toggle.setVisible(not opened)
        self.adding.setVisible(opened)
        self.quests.setVisible(self.adding.isChecked() if opened else self.toggle.isChecked())
        self.mine.setVisible(opened and not self.adding.isChecked())
        self.text.setVisible(opened)
        self.side.setVisible(opened or self.toggle.isChecked())
        self.show_clock()

    def toggled(self, on):
        self.cfg["quests_open"] = on
        self.arrange()
        self.save()

    def open(self, place):
        self.place, self.start, self.end, self.plan, self.stop = place, None, None, None, 0
        self.job += 1               # a plan still being made is for the old map
        self.text.clear()
        self.card.hide()
        self.adding.setChecked(False)
        self.arrange()
        self.quests.show_place(place)
        if place:
            self.view.open(place.lower().replace(" ", "-"))
            self.view.show_plan(Plan(), [], None)
        self.refresh()

    def off(self):
        """Quests you have but do not want to do on this map now."""
        return self.cfg["quests_off"].setdefault(self.quests.mode or "", {}).setdefault(self.place or "", [])

    def set_off(self, ids):
        self.off()[:] = ids
        self.save()
        self.later.start()

    def refresh(self):
        """Your quests changed: new numbers on the cards, new lists, new plan."""
        book, mine = self.quests.book, self.quests.active()
        for name, card in self.grid.cards.items():
            quests = [q for q in book.quests if name in q.maps] if book else None
            card.mark(quests and len(quests), sum(q.id in mine for q in quests or []))
        if self.place:
            self.mine.fill(self.place, [q for q in self.quests.here() if q.id in mine], set(self.off()))
            self.later.start()

    # ---- plan
    def pick_start(self, at):
        self.start = at
        if at is None:
            self.end = None
        self.make_plan()

    def pick_exit(self, name):
        self.end = None if self.end == name else name
        self.make_plan()

    def finished(self):
        return set(self.quests.saved("quests_steps"))

    def make_plan(self):
        book = self.quests.book
        if not book or self.place not in book.places:
            return
        self.job += 1
        job, place, end = self.job, self.place, self.end
        mine, finished = self.quests.active() - set(self.off()), self.finished()
        if self.in_raid_here():     # steps done in this raid stay on the map, so the numbers do not change
            finished -= set(self.now()["done"])
        # the height you spawn at is unknown: 0 is close enough for a route
        start = (self.start[0], 0, self.start[1]) if self.start else None

        def work():
            try:
                self.planned.emit(job, book.plan(place, mine, finished, start, end), "")
            except Exception as e:
                self.planned.emit(job, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_planned(self, job, plan, error):
        if job != self.job or not self.place or not self.quests.book:       # outdated
            return
        old = self.plan.stops[self.stop - 1].tasks[0][3] if self.stop and self.plan else None
        self.plan = plan
        self.text.show_plan(plan, self.owned(), self.start is not None, error)
        # the card stays with its step, also when that has another number now
        self.stop = next((n for n, s in enumerate(plan.stops if plan else [], 1)
                          if any(t[3] == old for t in s.tasks)),
                         min(self.stop, len(plan.stops)) if plan else 0)     # it is gone: the one after it
        self.draw()

    def draw(self):
        if self.plan:
            self.view.show_plan(self.plan, self.quests.book.places[self.place].exits, self.start,
                                self.stop, self.finished())
        if self.stop:
            self.card.show_stop(self.stop, len(self.plan.stops), self.plan.stops[self.stop - 1].tasks,
                                self.finished(), self.plan.links)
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
        name = next((q.name for q in self.quests.book.quests if q.id == quest), None)
        n = next((n for n, s in enumerate(self.plan.stops if self.plan else [], 1)
                  if any(t[0] == name for t in s.tasks)), 0)
        self.show_stop(n)
        if not n:
            self.status("This quest has no known place on this map, or it is switched off.")

    def step_done(self, goal, on):
        saved = self.quests.saved("quests_steps")
        lists = [saved, self.now()["done"]] if self.in_raid_here() else [saved]
        for l in lists:
            if on and goal not in l:
                l.append(goal)
            elif not on and goal in l:
                l.remove(goal)
        self.save()
        self.quests.fill()
        # after the click is over: the card is made again
        QTimer.singleShot(0, self.draw if self.in_raid_here() else self.make_plan)

    # ---- raid
    def now(self):
        """The raid you are in: {mode, place, since, done}, or None"""
        return self.cfg["raid"]

    def in_raid_here(self):
        r = self.now()
        return bool(r) and r["place"] == self.place and r["mode"] == self.quests.mode

    def show_clock(self):
        r = self.now()
        self.raid.setVisible(bool(r or self.place))
        color = "#a33a2c" if r else "#2f7d3b"
        look = f"QPushButton {{font-weight: bold; padding: 5px 16px; background: {color}; color: white; " \
               "border: 1px solid #555; border-radius: 5px}"
        if self.raid.styleSheet() != look:
            self.raid.setStyleSheet(look)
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
            self.cfg["raid"] = dict(mode=self.quests.mode, place=self.place, since=time.time(), done=[])
            self.save()
            self.show_clock()
            if self.plan and self.plan.stops and not self.stop:
                self.show_stop(1)
        elif r["mode"] != self.quests.mode or not self.quests.book:
            mode = next((k for k, v in prices.MODES.items() if v == r["mode"]), r["mode"])
            self.status(f"This raid was started in {mode}. Switch Prices to {mode} to leave it.")
        else:
            self.leave()

    def leave(self):
        r, book, mine = self.now(), self.quests.book, self.quests.active()
        off = set(self.cfg["quests_off"].get(r["mode"], {}).get(r["place"], []))
        yours = [q for q in book.quests if q.id in mine]
        here = [q for q in yours if q.id not in off and (r["place"] in q.maps or not q.maps)]
        here.sort(key=lambda q: r["place"] not in q.maps)       # quests for any map last
        done = self.quests.saved("quests_done")
        dialog = LeaveDialog(self, r["place"], self.time_text(), here, [q for q in yours if q not in here],
                             self.finished(), lambda ids: book.unlocked(ids, mine, done, self.level()))
        if dialog.exec() == LeaveDialog.Accepted:
            self.finish(dialog.completed(), dialog.added(), dialog.failed, dialog.step_states())
        dialog.deleteLater()

    def finish(self, completed, added, failed, steps):
        """Saves what the raid brought."""
        self.quests.store(completed, added, failed, steps)
        self.cfg["raid"] = None
        self.start = self.end = None
        self.stop = 0
        self.save()
        self.quests.fill()
        self.refresh()
        self.draw()
        self.show_clock()
        self.status(f"Raid saved: {len(completed)} quest{'s' * (len(completed) != 1)} completed, "
                    f"{len(added)} new one{'s' * (len(added) != 1)} added.")
