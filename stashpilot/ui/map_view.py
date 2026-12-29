"""One opened map: the drawing with your stops, exits and route on it."""
import math
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView, QLabel

from ..core import planner
from ..core import prices
from .theme import icon

GOLD, GREEN, BLUE = QColor(232, 184, 70), QColor(95, 200, 110), QColor(90, 170, 255)
LONG_SIDE = 3200        # pixels of the drawing; enough to zoom in on a building


class Drawing:
    """A map picture and how to get from game coordinates to its pixels."""

    def __init__(self, slug):
        c = planner.map_configs().get(slug)
        if not c:
            raise LookupError("There is no drawing of this map yet")
        self.turn = math.radians(c.get("coordinateRotation") or 0)
        self.labels = c.get("labels") or []
        self.credit = f"Map: {c.get('author', 'tarkov.dev')} / tarkov.dev"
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
        text = planner.cached(slug + ".svg", c["svgPath"]).decode("utf8")
        for layer in c.get("layers") or []:         # keep the ground floor only
            if layer.get("svgLayer"):
                text = re.sub(rf'(<g\b[^>]*\bid="{re.escape(layer["svgLayer"])}")', r'\1 display="none"', text)
        svg = QSvgRenderer(QByteArray(text.encode("utf8")))
        if not svg.isValid():
            raise ValueError("The map drawing could not be read")
        w, h = self.frame(c.get("svgBounds") or c["bounds"])
        k = LONG_SIDE / max(w, h)
        self.image = QImage(round(w * k), round(h * k), QImage.Format_ARGB32_Premultiplied)
        self.image.fill(Qt.transparent)
        self.sx, self.sy = self.image.width() / w, self.image.height() / h
        p = QPainter(self.image)
        p.setRenderHint(QPainter.Antialiasing)
        svg.render(p, QRectF(self.image.rect()))
        p.end()

    def from_tiles(self, slug, c):
        w, h = self.frame(c["bounds"])
        ax, bx, ay, by = c["transform"]
        size = c.get("tileSize") or 256
        for zoom in range(min(5, c["maxZoom"]), c["minZoom"] - 1, -1):      # as sharp as is reasonable
            k = 2 ** zoom
            x0, y0 = (self.left * ax + bx) * k, (self.top * ay + by) * k
            cols = range(math.floor(x0 / size), math.floor((x0 + w * ax * k) / size) + 1)
            rows = range(math.floor(y0 / size), math.floor((y0 + h * ay * k) / size) + 1)
            if len(cols) * len(rows) <= 90:
                break
        self.sx, self.sy = ax * k, ay * k
        file = prices.CACHE / "maps" / f"{slug}.png"
        self.image = QImage(str(file))
        if not self.image.isNull():
            return
        errors = []

        def tile(at):
            url = c["tilePath"].format(z=zoom, x=at[0], y=at[1])
            try:
                return at, QImage.fromData(prices.fetch(url))
            except Exception as e:
                if getattr(e, "code", None) not in (403, 404):      # those are just empty corners
                    errors.append(e)
                return at, QImage()
        with ThreadPoolExecutor(8) as pool:
            tiles = list(pool.map(tile, [(x, y) for x in cols for y in rows]))
        if all(t.isNull() for _, t in tiles):
            raise errors[0] if errors else ValueError("The map drawing could not be downloaded")
        self.image = QImage(round(w * self.sx), round(h * self.sy), QImage.Format_ARGB32_Premultiplied)
        self.image.fill(Qt.transparent)
        p = QPainter(self.image)
        for (x, y), t in tiles:
            if not t.isNull():
                p.drawImage(QRectF(x * size - x0, y * size - y0, size, size), t)
        p.end()
        if not errors:
            self.image.save(str(file))


class Marker(QGraphicsItem):
    """A numbered stop, an exit or the start. Keeps its size when zooming."""

    def __init__(self, kind, text, at, tip="", strong=False):
        super().__init__()
        self.kind, self.text, self.strong = kind, text, strong
        self.done = False       # a stop where everything is finished
        self.closed = False     # an exit that is not on your list
        self.setPos(at)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self.setZValue({"label": 1, "exit": 3, "spawn": 4, "stop": 5, "start": 6}[kind] + strong)
        self.setToolTip(tip)
        self.font = QFont("Bahnschrift")
        self.font.setPixelSize({"stop": 14, "start": 13, "exit": 12, "label": 12, "spawn": 13}[kind])
        self.font.setBold(kind != "label")
        m = QFontMetricsF(self.font)
        self.wide = m.horizontalAdvance(text)

    def boundingRect(self):
        if self.kind in ("stop", "spawn"):
            return QRectF(-20, -20, 40, 40) if self.kind == "stop" else QRectF(-11, -11, 22, 22)
        if self.kind == "label":
            return QRectF(-self.wide / 2 - 4, -10, self.wide + 8, 20)
        return QRectF(-10, -11, self.wide + 28, 22)

    def paint(self, p, *_):
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(self.font)
        if self.kind == "label":
            path = QPainterPath()
            path.addText(-self.wide / 2, 5, self.font, self.text)
            p.strokePath(path, QPen(QColor(0, 0, 0, 190), 3))
            p.fillPath(path, QColor(235, 235, 230))
        elif self.kind == "spawn":
            p.setPen(QPen(Qt.black, 1.5))
            p.setBrush(BLUE)
            p.drawEllipse(QPointF(0, 0), 9, 9)
            p.drawText(QRectF(-10, -10, 20, 20), Qt.AlignCenter, "?")
        elif self.kind == "stop":
            p.setPen(QPen(Qt.black, 2))
            p.setBrush(QColor(120, 125, 120) if self.done else GOLD)
            if self.strong:             # the one on the card
                p.setPen(QPen(Qt.white, 3))
                p.drawEllipse(QPointF(0, 0), 17, 17)
                p.setPen(QPen(Qt.black, 2))
            else:
                p.drawEllipse(QPointF(0, 0), 13, 13)
            p.drawText(QRectF(-14, -14, 28, 28), Qt.AlignCenter, "✓" if self.done else self.text)
        else:
            color = BLUE if self.kind == "start" else QColor(120, 125, 120) if self.closed else GREEN
            p.setPen(QPen(Qt.black, 1.5))
            p.setBrush(color)
            if self.kind == "exit":
                p.setOpacity(0.45 if self.closed else 1)
                icon("to_map" if self.text.startswith("Transit to ") else "exit").paint(p, -10, -10, 19, 19)
                p.setOpacity(1)
            else:
                p.drawEllipse(QPointF(0, 0), 6, 6)
            back = QRectF(9, -9, self.wide + 8, 18)
            p.setPen(Qt.NoPen)
            p.setBrush(color if self.strong else QColor(15, 20, 15, 190))
            p.drawRoundedRect(back, 4, 4)
            p.setPen(Qt.black if self.strong else color)
            p.drawText(back, Qt.AlignCenter, self.text)


class MapView(QGraphicsView):
    drawn = Signal(str, object, str)        # slug, Drawing, error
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
        self.setBackgroundBrush(QBrush(QColor(20, 22, 24)))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setMinimumSize(500, 400)
        self.slug, self.drawing, self.fitted, self.pressed = None, None, True, None
        self.base, self.marks, self.todo = None, [], None
        self.transits = True        # whether a route may end at a transit
        self.note = QLabel(self)
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setStyleSheet("color: #ddd; font-size: 16px; background: transparent")
        self.credit = QLabel(self)
        self.credit.setStyleSheet("color: #aaa; background: rgba(0,0,0,120); padding: 2px 6px")
        self.drawn.connect(self.on_drawn)

    def open(self, slug):
        if slug == self.slug and self.drawing:
            self.fit()
            return
        self.slug, self.drawing, self.base, self.marks, self.todo = slug, None, None, [], None
        self.scene().clear()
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
        self.place_notes()
        self.fit()
        if self.todo:
            self.show_plan(*self.todo)

    def show_plan(self, plan, exits, start, chosen=0, done=(), have=None, spawns=()):
        """start: (x, z) or None. chosen: number of the stop on the card. done: finished goals
        have: names of the exits that are open to you, or None if not known
        spawns: places to choose your start from; there is no route line until you did"""
        self.todo = plan, exits, start, chosen, done, have, spawns
        if not self.drawing:
            return
        for m in self.marks:
            self.scene().removeItem(m)
        self.marks = []
        at = lambda spot: self.drawing.pixel(spot[0], spot[2])
        line = ([self.drawing.pixel(*start)] if start else []) + [at(s.spot) for s in plan.stops]
        if plan.end and line:
            line.append(at(plan.end[1]))
        if len(line) > 1 and not spawns:
            path = QPainterPath(line[0])
            for p in line[1:]:
                path.lineTo(p)
            for color, width, style in ((QColor(0, 0, 0, 170), 6, Qt.SolidLine), (GOLD, 3, Qt.DashLine)):
                pen = QPen(color, width, style, Qt.RoundCap, Qt.RoundJoin)
                pen.setCosmetic(True)               # same width at every zoom
                item = self.scene().addPath(path, pen)
                item.setZValue(2)
                self.marks.append(item)
        new = [Marker("exit", name, at(spot), f"Click to go on to {name[11:]} in the same raid"
                      if name.startswith("Transit to ") else "Click to end the route here", bool(plan.end and plan.end[0] == name and not spawns))
               for name, spot in exits]
        new += [Marker("stop", str(n), at(s.spot), "\n".join(f"{q}: {t}" + (f" [{f}]" if f else "")
                                                             for q, t, f, _ in s.tasks), n == chosen)
                for n, s in enumerate(plan.stops, 1)]
        new += [Marker("spawn", "", at(s), "Did you spawn here? Click it") for s in spawns]
        for m in new:
            if m.kind == "spawn":
                m.setCursor(Qt.PointingHandCursor)
            if m.kind == "exit" and have and m.text not in have and not m.text.startswith("Transit to "):
                m.closed = True
                m.setToolTip("Not on your list of extracts")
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
        taken = []
        for m in sorted((i for i in self.scene().items() if isinstance(i, Marker)), key=lambda i: -i.zValue()):
            box = m.boundingRect().translated(QPointF(self.mapFromScene(m.pos())))
            free = not any(box.intersects(t) for t in taken)
            if m.kind == "label":
                m.setVisible(free)
            if m.kind != "label" or free:
                taken.append(box)

    # ---- mouse and size
    def fit(self):
        self.fitted = True
        if self.base:
            self.fitInView(self.base, Qt.KeepAspectRatio)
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
            hit = next((i for i in self.items(at) if isinstance(i, Marker) and i.kind != "label"), None)
            if hit is None:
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
        self.credit.adjustSize()
        self.credit.move(8, self.height() - self.credit.height() - 8)
