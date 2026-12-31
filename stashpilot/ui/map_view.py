"""One opened map: the drawing with your stops, exits and route on it."""
import html
import math
import re
import threading
from functools import cache
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView, QLabel,
                               QVBoxLayout)

from ..core import loot, planner
from ..core import prices
from .credits import CC, link
from .motion import Alive, Button, OUT, Slide
from .theme import BACK, BLUE, EDGE2, FIELD, GOLD, GREEN, RED, TEXT, icon, look

CLOSE = 27              # pixels on the screen: loot closer together than this is one mark
LONG_SIDE = 3200        # pixels of the drawing; enough to zoom in on a building


class Drawing:
    """A map picture and how to get from game coordinates to its pixels."""

    def __init__(self, slug):
        c = planner.map_configs().get(slug)
        if not c:
            raise LookupError("There is no drawing of this map yet")
        self.slug, self.config = slug, c
        self.floors = {f["name"]: f for f in c.get("layers") or [] if f.get("svgLayer") or f.get("tilePath")}
        self.turn = math.radians(c.get("coordinateRotation") or 0)
        self.labels = c.get("labels") or []
        self.credit = "Map: " + link(c.get("authorLink") or "https://tarkov.dev", html.escape(c.get("author") or "tarkov.dev"))
        if c.get("svgPath"):              # the license of the drawings. The other maps have none that we know of
            self.credit += f" / tarkov.dev, {link(CC, 'CC BY-NC-SA 4.0')}, markers added"
        if c.get("svgPath"):
            self.from_svg(slug, c)
        else:
            self.from_tiles(slug, c)

    def flat(self, x, z):
        """Game x and z turned the way the map is drawn, y pointing down."""
        s, c = math.sin(self.turn), math.cos(self.turn)
        return x * c - z * s, -(x * s + z * c)

    def pixel(self, x, z):
        u, v = self.flat(x, z)
        return QPointF((u - self.left) * self.sx, (v - self.top) * self.sy)

    def game(self, p):
        """The way back: pixels -> game x and z"""
        u, v = p.x() / self.sx + self.left, -(p.y() / self.sy + self.top)
        s, c = math.sin(self.turn), math.cos(self.turn)
        return u * c + v * s, -u * s + v * c

    def frame(self, box):
        (u1, v1), (u2, v2) = self.flat(*box[0]), self.flat(*box[1])
        self.left, self.top = min(u1, u2), min(v1, v2)
        return abs(u1 - u2), abs(v1 - v2)

    def from_svg(self, slug, c):
        self.svg = planner.cached(slug + ".svg", c["svgPath"]).decode("utf8")
        w, h = self.frame(c.get("svgBounds") or c["bounds"])
        k = LONG_SIDE / max(w, h)
        self.size = round(w * k), round(h * k)
        self.sx, self.sy = self.size[0] / w, self.size[1] / h
        self.image = self.render([f.get("svgLayer") for f in self.floors.values()])

    def render(self, hidden):
        """The svg drawing without these groups"""
        text = self.svg
        for name in filter(None, hidden):
            text = re.sub(rf'(<g\b[^>]*\bid="{re.escape(name)}")', r'\1 display="none"', text)
        svg = QSvgRenderer(QByteArray(text.encode("utf8")))
        if not svg.isValid():
            raise ValueError("The map drawing could not be read")
        image = QImage(*self.size, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing)
        svg.render(p, QRectF(image.rect()))
        p.end()
        return image

    def floor(self, name):
        """-> picture of only this floor, in the same place and size as the ground floor"""
        f = self.floors[name]
        if self.config.get("svgPath") and f.get("svgLayer"):
            groups = re.findall(r'<g\b[^>]*\bid="(\w+_(?:Level|Floor)|Basement|Bunkers)"', self.svg)
            return self.render({*groups, self.config.get("svgLayer")} - {f["svgLayer"]})
        file = f"{self.slug}_{re.sub(r'[^a-z0-9-]+', '_', name.lower())}.png"
        return self.tiles(file, self.config, f["tilePath"])

    def from_tiles(self, slug, c):
        w, h = self.frame(c["bounds"])
        k = self.sharpness(c, w, h)[0]
        self.sx, self.sy = c["transform"][0] * k, c["transform"][2] * k
        self.size = round(w * self.sx), round(h * self.sy)
        self.image = self.tiles(f"{slug}.png", c, c["tilePath"])

    def sharpness(self, c, w, h):
        """-> pixels per unit, zoom, and which tiles cover the drawing"""
        ax, bx, ay, by = c["transform"]
        size = c.get("tileSize") or 256
        for zoom in range(min(5, c["maxZoom"]), c["minZoom"] - 1, -1):      # as sharp as is reasonable
            k = 2 ** zoom
            x0, y0 = (self.left * ax + bx) * k, (self.top * ay + by) * k
            cols = range(math.floor(x0 / size), math.floor((x0 + w * ax * k) / size) + 1)
            rows = range(math.floor(y0 / size), math.floor((y0 + h * ay * k) / size) + 1)
            if len(cols) * len(rows) <= 90:
                break
        return k, zoom, x0, y0, size, [(x, y) for x in cols for y in rows]

    def tiles(self, name, c, path):
        """The picture made of these tiles, kept on disk"""
        file = prices.CACHE / "maps" / name
        image = QImage(str(file))
        if not image.isNull():
            return image
        k, zoom, x0, y0, size, places = self.sharpness(c, self.size[0] / self.sx, self.size[1] / self.sy)
        errors = []

        def tile(at):
            url = path.format(z=zoom, x=at[0], y=at[1])
            try:
                return at, QImage.fromData(prices.fetch(url))
            except Exception as e:
                if getattr(e, "code", None) not in (403, 404):      # those are just empty corners
                    errors.append(e)
                return at, QImage()
        with ThreadPoolExecutor(8) as pool:
            tiles = list(pool.map(tile, places))
        if all(t.isNull() for _, t in tiles):
            raise errors[0] if errors else ValueError("The map drawing could not be downloaded")
        image = QImage(*self.size, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.scale(self.sx / (c["transform"][0] * k), self.sy / (c["transform"][2] * k))
        for (x, y), t in tiles:
            if not t.isNull():
                p.drawImage(QRectF(x * size - x0, y * size - y0, size, size), t)
        p.end()
        if not errors:
            image.save(str(file))
        return image


class Marker(Alive, QGraphicsItem):
    """A numbered stop, an exit or the start. Keeps its size when zooming."""

    def __init__(self, kind, text, at, tip="", strong=False, tag="", hard=False):
        """tag: behind the name, what an exit asks. hard: an exit where you cannot just walk out"""
        super().__init__()
        self.label, self.hard = f"{text}  ·  {tag}" if tag else text, hard
        self.kind, self.text, self.strong = kind, text, strong
        self.done = False       # a stop where everything is finished
        self.closed = False     # an exit that is not on your list
        self.left = False       # whether the name stands on the left, at the right edge of the view
        self.setPos(at)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue({"label": 1, "exit": 3, "spawn": 4, "stop": 5, "start": 6, "door": 4}[kind] + strong)
        self.setToolTip(tip)
        self.setAcceptHoverEvents(kind in ("stop", "exit", "spawn"))
        self.font = QFont("Bahnschrift")
        self.font.setPixelSize({"stop": 14, "start": 13, "exit": 12, "label": 12, "spawn": 13, "door": 12}[kind])
        self.font.setBold(kind != "label")
        m = QFontMetricsF(self.font)
        self.wide = m.horizontalAdvance(self.label)

    def put(self, name, value):
        super().put(name, value)
        self.setScale(1 + 0.2 * self.at("hover"))

    def hoverEnterEvent(self, _):
        self.setZValue(self.zValue() + 10)      # in front of what lies close to it
        self.glide("hover", 1)

    def hoverLeaveEvent(self, _):
        self.setZValue(self.zValue() - 10)
        self.glide("hover", 0, OUT)

    def boundingRect(self):
        if self.kind in ("stop", "spawn"):
            return QRectF(-20, -20, 40, 40) if self.kind == "stop" else QRectF(-11, -11, 22, 22)
        if self.kind == "label":
            return QRectF(-self.wide / 2 - 4, -10, self.wide + 8, 20)
        return QRectF(-self.wide - 22 if self.left else -12, -12, self.wide + 34, 24)

    def turn(self, left):
        if left != self.left:
            self.prepareGeometryChange()
            self.left = left

    def paint(self, p, *_):
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self.font)
        if self.kind == "label":
            path = QPainterPath()
            path.addText(-self.wide / 2, 5, self.font, self.text)
            p.strokePath(path, QPen(QColor(0, 0, 0, 190), 3))
            p.fillPath(path, TEXT)
        elif self.kind == "spawn":
            p.setPen(QPen(Qt.black, 1.5))
            p.setBrush(BLUE)
            p.drawEllipse(QPointF(0, 0), 9, 9)
            p.drawText(QRectF(-10, -10, 20, 20), Qt.AlignCenter, "?")
        elif self.kind == "stop":
            color, size = EDGE2 if self.done else GOLD, 16 if self.strong else 12     # larger: the one on the card
            p.setPen(QPen(QColor(11, 13, 15, 210), 7))
            p.drawEllipse(QPointF(0, 0), size + 1, size + 1)
            p.setPen(QPen(TEXT if self.strong else color, 2))       # a ring around it
            p.setBrush(BACK)
            p.drawEllipse(QPointF(0, 0), size + 1, size + 1)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(0, 0), size - 2, size - 2)
            p.setPen(BACK)
            p.drawText(QRectF(-14, -14, 28, 28), Qt.AlignCenter, "✓" if self.done else self.text)
        else:
            transit = self.text.startswith("Transit to ")
            color = BLUE if self.kind == "door" or transit else EDGE2 if self.closed else GREEN
            p.setPen(QPen(Qt.black, 1.5))
            p.setBrush(color)
            if self.kind == "exit":
                p.setOpacity(0.45 if self.closed else 1)
                if self.hard:           # hollow: it takes more than walking there
                    p.setPen(QPen(color, 1.8))
                    p.setBrush(BACK)
                p.drawRoundedRect(QRectF(-10, -10, 20, 20), 4, 4)
                icon("map_transit" if transit else "map_exit", color.name() if self.hard else BACK.name()).paint(p, -8, -8, 16, 16)
                p.setOpacity(1)
            elif self.kind == "start":
                p.setBrush(BACK)
                p.drawEllipse(QPointF(0, 0), 11, 11)
                icon("map_start", color.name()).paint(p, -10, -10, 20, 20)
            else:                       # an entrance to what lies under the ground
                p.drawRoundedRect(QRectF(-9, -9, 18, 18), 4, 4)
                icon("map_hatch", BACK.name()).paint(p, -7, -7, 14, 14)
            back = QRectF(-self.wide - 20 if self.left else 12, -9, self.wide + 8, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(color if self.strong else QColor(11, 13, 15, 205))
            p.drawRoundedRect(back, 4, 4)
            p.setPen(BACK if self.strong else color)
            p.drawText(back, Qt.AlignCenter, self.label)


class LootMark(Alive, QGraphicsItem):
    """Loot at one place, or a door, boss and so on. When you zoom out it stands for all that is close to it."""

    def __init__(self, rows, at):
        """rows: [(place, kind, text, how much it counts, floor)], the best first"""
        super().__init__()
        self.kind, self.count = rows[0][1], len(rows)
        self.color = RED if self.kind in ("bosses", "mines", "snipers") else BLUE if self.kind in loot.PLACES else GOLD if self.kind in loot.LYING or self.kind == loot.ITEM else TEXT
        self.setPos(at)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue(2.6 if self.kind in loot.PLACES else 2.5)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor if self.count > 1 else Qt.ArrowCursor)
        lines = {}
        for _, _, text, _, floor in rows:
            line = html.escape(text) + (f" <span style='color:#a8b2bb'>({html.escape(floor)})</span>" if floor else "")
            lines[line] = lines.get(line, 0) + 1
        lines = [f"{n}× {line}" if n > 1 else line for line, n in lines.items()]
        self.setToolTip("<qt>" + "<br>".join(lines[:9]) + (f"<br>and {len(lines) - 9} more" if len(lines) > 9 else "") + "</qt>")

    def put(self, name, value):
        super().put(name, value)
        self.setScale(1 + 0.2 * self.at("hover"))

    def hoverEnterEvent(self, _):
        self.glide("hover", 1)

    def hoverLeaveEvent(self, _):
        self.glide("hover", 0, OUT)

    def boundingRect(self):
        return QRectF(-14, -14, 34, 34)

    def paint(self, p, *_):
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setPen(QPen(self.color, 1.2))
        p.setBrush(QColor(16, 20, 24, 235))
        p.drawRoundedRect(QRectF(-12, -12, 24, 24), 5, 5)
        icon(f"loot_{self.kind}", self.color.name()).paint(p, -9, -9, 18, 18)
        if self.count > 1:
            p.setFont(small())
            text = str(self.count)
            wide = QFontMetricsF(p.font()).horizontalAdvance(text) + 6
            box = QRectF(min(4, 18 - wide), 4, max(wide, 13), 13)
            p.setPen(Qt.NoPen)
            p.setBrush(self.color)
            p.drawRoundedRect(box, 6, 6)
            p.setPen(BACK)
            p.drawText(box, Qt.AlignCenter, text)


@cache
def small():
    """The font of the number on a mark"""
    f = QFont("Bahnschrift")
    f.setPixelSize(10)
    f.setBold(True)
    return f


class MapView(QGraphicsView):
    drawn = Signal(str, object, str)        # slug, Drawing, error
    floor_drawn = Signal(object, str, object, str)      # Drawing, floor, QImage, error
    start_picked = Signal(object)           # (x, z), or None to forget it
    exit_picked = Signal(str)
    stop_picked = Signal(int)               # number of the stop
    key_moved = Signal(int)                 # arrow keys: -1 or 1
    key_closed = Signal()
    resized = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(QBrush(FIELD))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setMinimumSize(500, 400)
        self.slug, self.drawing, self.fitted, self.pressed = None, None, True, None
        self.base, self.marks, self.todo = None, [], None
        self.loot, self.loot_marks, self.grouped = [], [], None     # see show_loot
        self.transits = True        # whether a route may end at a transit
        self.note = QLabel(self)
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setStyleSheet("color: #ebe8e6; font-size: 16px; background: transparent")
        self.credit = QLabel(self, openExternalLinks=True)
        self.credit.setStyleSheet("color: #a8b2bb; background: rgba(11,13,15,150); padding: 2px 6px")
        self.drawn.connect(self.on_drawn)
        self.floor_drawn.connect(self.on_floor)
        self.level, self.over = "", None        # floor you look at ("" is the ground) and its picture
        self.floors = look(QFrame(self), "card")
        self.floors.setCursor(Qt.ArrowCursor)
        column = QVBoxLayout(self.floors)
        column.setContentsMargins(5, 5, 5, 5)
        column.setSpacing(3)
        self.floor_group = QButtonGroup(self)
        self.marker = Slide(self.floor_group, self.floors, solid=True)
        self.floors.hide()

    def open(self, slug):
        if slug == self.slug and self.drawing:
            self.fit()
            return
        self.looked = None
        self.slug, self.drawing, self.base, self.marks, self.todo = slug, None, None, [], None
        self.loot, self.loot_marks, self.grouped = [], [], None
        self.scene().clear()
        self.level, self.over = "", None
        self.floors.hide()
        self.credit.hide()
        self.say("Loading map…")

        def work():
            try:
                self.drawn.emit(slug, Drawing(slug), "")
            except Exception as e:
                self.drawn.emit(slug, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def say(self, text):
        self.note.setText(text)
        self.note.setVisible(bool(text))
        self.place_notes()

    def on_drawn(self, slug, drawing, error):
        if slug != self.slug:
            return
        if not drawing:
            self.say(error + "\nThe plan on the right still works.")
            return
        self.drawing = drawing
        self.say("")
        self.base = self.scene().addPixmap(QPixmap.fromImage(drawing.image))
        self.base.setTransformationMode(Qt.SmoothTransformation)
        r = self.base.boundingRect()
        self.setSceneRect(QRectF())
        self.scene().setSceneRect(r.adjusted(-r.width() * .15, -r.height() * .15, r.width() * .15, r.height() * .15))
        for label in drawing.labels:
            self.scene().addItem(Marker("label", label["text"].replace("\n", " "),
                                        drawing.pixel(*label["position"])))
        self.credit.setText(drawing.credit)
        self.credit.show()
        self.list_floors()
        self.place_notes()
        self.fit()
        if self.todo:
            self.show_plan(*self.todo)

    def list_floors(self):
        """A button for each floor, the highest on top."""
        self.marker.to = None
        for b in self.floor_group.buttons():
            self.floor_group.removeButton(b)
            self.floors.layout().removeWidget(b)
            b.hide()
            b.deleteLater()
        names = list(self.drawing.floors)
        above = [n for n in names if not planner.BELOW.search(n)]
        for name in above[::-1] + [""] + [n for n in names if n not in above][::-1]:
            b = Button(name or ("Infirmary (0)" if self.slug == "icebreaker" else "Ground floor"))
            look(b, "part")
            b.setCheckable(True)
            b.setProperty("floor", name)
            b.setChecked(not name)
            b.setFocusPolicy(Qt.NoFocus)        # the arrow keys stay with the map
            b.clicked.connect(lambda _=False, n=name: self.show_floor(n))
            self.floor_group.addButton(b)
            self.floors.layout().addWidget(b)
            b.show()
            self.marker.watch(b)
        self.floors.setVisible(bool(names))

    def show_floor(self, name):
        """Puts this floor on top of a dark ground floor. "" is the ground floor itself."""
        for b in self.floor_group.buttons():
            b.setChecked(b.property("floor") == name)
        if name == self.level and (self.over or not name):
            return
        self.level = name
        self.group_loot()
        if self.over:
            self.scene().removeItem(self.over)
            self.over = None
        self.base.setOpacity(0.25 if name else 1)
        self.say("Loading floor…" if name else "")
        if not name:
            return
        drawing = self.drawing

        def work():
            try:
                self.floor_drawn.emit(drawing, name, drawing.floor(name), "")
            except Exception as e:
                try:
                    self.floor_drawn.emit(drawing, name, None, str(e) or repr(e))
                except RuntimeError:        # the window is closed
                    pass
        threading.Thread(target=work, daemon=True).start()

    def on_floor(self, drawing, name, image, error):
        if drawing is not self.drawing or name != self.level or self.over:      # another one was chosen meanwhile
            return
        self.say("Could not load this floor: " + error if error else "")
        if image:
            self.over = self.scene().addPixmap(QPixmap.fromImage(image))
            self.over.setTransformationMode(Qt.SmoothTransformation)
            self.over.setZValue(0.5)

    def show_plan(self, plan, exits, start, chosen=0, done=(), have=None, spawns=(), asks={}):
        """start: (x, z) or None. chosen: number of the stop on the card. done: finished goals
        have: names of the exits that are open to you, or None if not known
        spawns: places to choose your start from; there is no route line until you did
        asks: {name of an exit: Asks}"""
        self.todo = plan, exits, start, chosen, done, have, spawns, asks
        if not self.drawing:
            return
        for m in self.marks:
            self.scene().removeItem(m)
        self.marks = []
        at = lambda spot: self.drawing.pixel(spot[0], spot[2])
        spot = plan.stops[chosen - 1].spot if 0 < chosen <= len(plan.stops) else None
        if spot and spot != self.looked:        # another step: look at its floor
            floor = plan.stops[chosen - 1].tasks[0][2]
            self.show_floor(floor if floor in self.drawing.floors else "")
        self.looked = spot
        # [(point, whether you are under the ground from there on)]
        below, line = plan.below, []
        if start:
            line.append((self.drawing.pixel(*start), below))
        for n, to in enumerate([s.spot for s in plan.stops] + ([plan.end[1]] if plan.end and (line or plan.stops) else []), 1):
            around = iter(plan.around.get(n, ()) if line else ())       # without a start nothing leads to the first stop
            for _, door, down in plan.legs.get(n, ()):
                line += [(self.drawing.pixel(*p), below) for p in next(around, ())]
                below = down
                line.append((at(door), below))
            line += [(self.drawing.pixel(*p), below) for p in next(around, ())]
            line.append((at(to), below))
        if len(line) > 1 and not spawns:
            paths = {True: QPainterPath(), False: QPainterPath()}
            for (p, under), (q, _) in zip(line, line[1:]):
                paths[under].moveTo(p)
                paths[under].lineTo(q)
            for under, path in paths.items():
                for color, width, style in ((QColor(0, 0, 0, 170), 6, Qt.SolidLine),
                                            (BLUE if under else GOLD, 3, Qt.DashLine)):
                    pen = QPen(color, width, style, Qt.RoundCap, Qt.RoundJoin)
                    pen.setCosmetic(True)               # same width at every zoom
                    item = self.scene().addPath(path, pen)
                    item.setZValue(2)
                    self.marks.append(item)
        new = []
        for name, spot in exits:
            ask, transit = asks.get(name), name.startswith("Transit to ")
            says = ask.text() if ask else ""
            new.append(Marker("exit", name, at(spot), "<qt>" + (f"<b>{html.escape(says)}</b><br>" if says else "") + (
                f"Click to go on to {html.escape(name[11:])} in the same raid" if transit else "Click to end the route here") + "</qt>",
                bool(plan.end and plan.end[0] == name and not spawns), ask.tag if ask else "", bool(ask and ask.kind and not transit)))
        new += [Marker("stop", str(n), at(s.spot), "\n".join(f"{q}: {t}" + (f" [{f}]" if f else "")
                                                             for q, t, f, _ in s.tasks), n == chosen)
                for n, s in enumerate(plan.stops, 1)]
        doors = {}
        for name, door, down in (d for leg in plan.legs.values() for d in leg) if not spawns else ():
            doors.setdefault((name, door), set()).add("↓" if down else "↑")
        new += [Marker("door", "".join(sorted(ways)) + " " + name[0].upper() + name[1:], at(door),
                       "The route goes under the ground here (blue line)") for (name, door), ways in doors.items()]
        new += [Marker("spawn", "", at(s), "Did you spawn here? Click it") for s in spawns]
        for m in new:
            if m.kind in ("spawn", "exit"):
                m.setCursor(Qt.PointingHandCursor)
            if m.kind == "exit" and have and m.text not in have and not m.text.startswith("Transit to "):
                m.closed = True
                m.setToolTip(m.toolTip().replace("<qt>", "<qt>Not on your list of extracts. "))
            if m.kind == "exit" and m.text.startswith("Transit to ") and not self.transits and not (
                    plan.end and plan.end[0] == m.text):
                m.closed = True
            if m.kind == "stop":
                m.done = all(t[3] in done for t in plan.stops[int(m.text) - 1].tasks)
                m.setCursor(Qt.PointingHandCursor)
        if start:
            new.append(Marker("start", "Start", self.drawing.pixel(*start), "", True))
        for m in new:
            self.scene().addItem(m)
        self.marks += new
        self.thin_out()

    def show_loot(self, rows):
        """Puts these on the map, under the route. rows: [(place, kind, text, how much it counts, floor)]"""
        self.loot, self.grouped = sorted(rows, key=lambda r: -r[3]), None
        self.group_loot()

    def group_loot(self):
        """Draws the loot of the floor you look at, what is close together at this zoom as one. The ground floor shows all."""
        now = self.transform().m11(), self.level
        if not self.drawing or now == self.grouped:
            return
        self.grouped = now
        for m in self.loot_marks:
            self.scene().removeItem(m)
        self.loot_marks, grid = [], {}
        near = CLOSE / now[0]                   # in pixels of the drawing
        for row in self.loot:
            if self.level and row[4] != self.level:
                continue
            at, kind = self.drawing.pixel(row[0][0], row[0][2]), row[1] if row[1] in loot.PLACES else ""
            x, y = int(at.x() // near), int(at.y() // near)
            group = next((g for a in (-1, 0, 1) for b in (-1, 0, 1) for g in grid.get((kind, x + a, y + b), ())
                          if math.hypot(g[0].x() - at.x(), g[0].y() - at.y()) < near), None)
            if group:
                group[1].append(row)
            else:
                grid.setdefault((kind, x, y), []).append((at, [row]))
        for at, rows in (g for some in grid.values() for g in some):
            self.loot_marks.append(LootMark(rows, at))
            self.scene().addItem(self.loot_marks[-1])

    def covers(self, x, z):
        """Whether this place is on the drawing. True as long as there is none."""
        if not self.base:
            return True
        r = self.base.boundingRect()
        return r.adjusted(-r.width() * .1, -r.height() * .1, r.width() * .1, r.height() * .1).contains(
            self.drawing.pixel(x, z))

    def go_to(self, spot):
        if self.drawing:
            self.fitted = False
            if self.transform().m11() < 0.8:
                self.resetTransform()
                self.scale(0.8, 0.8)
            self.thin_out()
            self.centerOn(self.drawing.pixel(spot[0], spot[2]))

    def thin_out(self):
        """Hides place names that would lie on top of something else at this zoom."""
        if not self.drawing:
            return
        self.group_loot()
        taken, edge = [], self.viewport().width()
        for m in sorted((i for i in self.scene().items() if isinstance(i, Marker)), key=lambda i: -i.zValue()):
            at = QPointF(self.mapFromScene(m.pos()))
            if m.kind in ("exit", "door", "start"):
                m.turn(at.x() < edge < at.x() + m.wide + 22 and at.x() > m.wide + 22)
            box = m.boundingRect().translated(at)
            free = not any(box.intersects(t) for t in taken)
            if m.kind == "label":
                m.setVisible(free)
            if m.kind != "label" or free:
                taken.append(box)

    # ---- mouse and size
    def fit(self):
        self.fitted = True
        if self.base:
            r = self.base.boundingRect()
            room = 0.02 * max(r.width(), r.height())        # for the signs at the edge
            self.fitInView(r.adjusted(-room, -room, room, room), Qt.KeepAspectRatio)
            self.thin_out()

    def wheelEvent(self, e):
        k = 1.2 if e.angleDelta().y() > 0 else 1 / 1.2
        if self.base and 0.08 <= self.transform().m11() * k <= 6:
            self.fitted = False
            self.scale(k, k)
            self.thin_out()

    def mousePressEvent(self, e):
        self.pressed = e.position() if e.button() == Qt.LeftButton else None
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if not self.drawing:
            return
        if e.button() == Qt.RightButton:
            self.start_picked.emit(None)
        elif self.pressed is not None and (e.position() - self.pressed).manhattanLength() < 5:
            at = e.position().toPoint()
            hit = next((i for i in self.items(at) if isinstance(i, LootMark) or isinstance(i, Marker) and i.kind not in ("label", "door")), None)
            if isinstance(hit, LootMark):
                if hit.count > 1 and self.transform().m11() < 5:        # closer, until they come apart
                    spot = hit.pos()
                    self.fitted = False
                    self.scale(2, 2)
                    self.centerOn(spot)
                    self.thin_out()
            elif hit is None:
                self.start_picked.emit(self.drawing.game(self.mapToScene(at)))
            elif hit.kind == "spawn":
                self.start_picked.emit(self.drawing.game(hit.pos()))
            elif hit.kind == "exit":
                self.exit_picked.emit(hit.text)
            elif hit.kind == "stop":
                self.stop_picked.emit(int(hit.text))
        self.pressed = None

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Left, Qt.Key_Right):
            self.key_moved.emit(-1 if e.key() == Qt.Key_Left else 1)
        elif e.key() == Qt.Key_Escape:
            self.key_closed.emit()
        else:
            super().keyPressEvent(e)

    def reveal(self, spot, covered):
        """Moves the map only if this place is outside the view or under the card."""
        if self.drawing:
            at = self.drawing.pixel(spot[0], spot[2])
            free = self.viewport().rect().adjusted(40, 40, -40, -40 - covered)
            if not free.contains(self.mapFromScene(at)):
                self.fitted = False
                r = self.sceneRect().united(QRectF(at.x() - 2000, at.y() - 2000, 4000, 4000))
                self.setSceneRect(r)            # room to move a place at the edge to the middle
                self.centerOn(at + QPointF(0, covered / 2 / self.transform().m22()))
                self.thin_out()

    def mouseDoubleClickEvent(self, e):
        e.accept()          # two quick clicks should not jump around

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fitted:
            self.fit()
        self.place_notes()
        self.resized.emit()

    def place_notes(self):
        self.note.setGeometry(0, 0, self.width(), self.height())
        self.floors.adjustSize()
        self.floors.move(8, 8)
        self.credit.adjustSize()
        self.credit.move(8, self.height() - self.credit.height() - 8)
