"""The home screen: one big card for each section of the app, with its tools listed on it."""
import threading
from dataclasses import dataclass
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..core import scan
from .theme import BONE, DIM, EDGE, GOLD, RED, font, icon


@dataclass
class Section:
    name: str
    about: str
    tools: dict         # view -> (name, what it does)


# A new tool goes here, with an icon named after its view in assets/icons, and its page in Window. The cards and the tabs follow from this.
SECTIONS = {
    "stash": Section("Stash", "Paste a screenshot and see what everything is worth", {
        "trader": ("Sell to traders", "Who pays the most"),
        "flea": ("Sell on flea", "What earns more on the market"),
        "ammo": ("Ammo", "Which rounds to keep"),
        "keys": ("Keys", "What each key opens"),
        "flips": ("Flea deals", "Buy on the flea, sell to a trader"),
        "hideout": ("Hideout", "What you still need")}),
    "quests": Section("Quests", "Plan your raids around the quests you have", {
        "maps": ("Maps", "Pick a map, get a route, follow the raid"),
        "guide": ("Quest Guide", "What to do next"),
        "group": ("Group", "The quests you and your friends share"),
        "guns": ("Gun builder", "Best builds, quest guns")}),
    "looting": Section("Looting", "Plan your raids around loot instead of quests", {
        "loot": ("Loot routes", "The best way past loot"),
        "docs": ("Battlepass documents", "Farm them")}),
}
VIEWS = {view: name for s in SECTIONS.values() for view, (name, _) in s.tools.items()}


def section_of(view):
    return next((key for key, s in SECTIONS.items() if view in s.tools), None)


# The stash on the card: tarkov.dev id, width and height in cells
LOOT = [("5aa7cfc0e5b5b00015693143", 2, 2), ("57347ca924597744596b4e71", 2, 1), ("5c0530ee86f774697952d952", 1, 1),
        ("5733279d245977289b77ec24", 3, 2), ("5d6fc78386f77449d825f9dc", 1, 2), ("59faff1d86f7746c51718c9c", 1, 1),
        ("5c1d0efb86f7744baf2e7b7b", 1, 1), ("5bc9bc53d4351e00367fbcee", 2, 2), ("5c12613b86f7743bbe2c3f76", 2, 1),
        ("5710c24ad2720bc3458b45a3", 1, 1), ("6038b4ca92ec1c3103795a0d", 3, 3), ("590de71386f774347051a052", 1, 2),
        ("5449016a4bdc2d6f028b456f", 1, 1), ("5734758f24597738025ee253", 1, 1), ("590c657e86f77412b013051d", 2, 2),
        ("5780cf7f2459777de4559322", 1, 1), ("590a3efd86f77437d351a25b", 1, 2), ("64897ffc3656831810043165", 5, 2),
        ("59faf7ca86f7740dbe19f6c2", 1, 1), ("59e3658a86f7741776641ac4", 1, 3), ("5aa7e276e5b5b000171d0647", 2, 2),
        ("5c1d0c5f86f7744bb2683cf0", 1, 1), ("57347c1124597737fb1379e3", 1, 1), ("59fafb5d86f774067a6f2084", 2, 2),
        ("5448ba0b4bdc2d02308b456c", 1, 1), ("55d4491a4bdc2d882f8b456e", 3, 1), ("5c12620d86f7743f8b198b72", 1, 2),
        ("5d0378d486f77420421a5ff4", 1, 1), ("590de7e986f7741b096e5f32", 2, 2), ("59e3639286f7741777737013", 3, 2)]
GAP = 16


def pack(cols, rows):
    """Fills a stash of this size. -> [(number in LOOT, column, row)]"""
    taken, out, queue = set(), [], list(range(len(LOOT)))
    for r in range(rows):
        for c in range(cols):
            if (c, r) in taken or (c * 7 + r * 5) % 23 == 0:     # some cells stay empty
                continue
            for n in queue:
                _, w, h = LOOT[n]
                spots = {(c + x, r + y) for x in range(w) for y in range(h)}
                if not spots & taken:
                    taken |= spots
                    out.append((n, c, r))
                    queue.remove(n)         # and to the back of the queue
                    queue.append(n)
                    break
    return out


class ToolRow(QPushButton):
    """One tool on a card."""

    def __init__(self, view, name, about):
        super().__init__(name)
        self.about, self.icon = about, icon(view)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setAccessibleDescription(about)

    def paintEvent(self, _):
        p = QPainter(self)
        box, on = QRectF(self.rect()), self.underMouse() or self.hasFocus()
        p.fillRect(box, QColor(242, 185, 30, 60 if self.isDown() else 38) if on else QColor(10, 11, 10, 165))
        p.fillRect(QRectF(0, 0, 3, box.height()), GOLD if on else EDGE)
        self.icon.paint(p, 15, round(box.height() / 2) - 12, 24, 24)
        name = font(17, QFont.DemiBold, 0.8)
        p.setFont(name)
        p.setPen(QColor(255, 255, 255) if on else BONE)
        p.drawText(box.adjusted(52, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text().upper())
        left = 52 + QFontMetricsF(name).horizontalAdvance(self.text().upper()) + 20
        small = font(14)
        p.setFont(small)
        p.setPen(BONE if on else DIM)
        area = box.adjusted(left, 0, -34, 0)
        p.drawText(area, Qt.AlignVCenter | Qt.AlignRight,
                   QFontMetricsF(small).elidedText(self.about, Qt.ElideRight, area.width()))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(GOLD if on else DIM, 1.6))
        x, y = box.width() - 19, box.height() / 2
        p.drawPolyline([QPointF(x, y - 5), QPointF(x + 5, y), QPointF(x, y + 5)])


class SectionCard(QWidget):
    """Click the picture to go on where you were, or a tool to go straight there."""
    clicked = Signal()
    picked = Signal(str)                # view

    def __init__(self, section):
        super().__init__()
        self.section, self.note, self.alert = section, "", False
        self.art = None                 # the picture, kept until the size changes
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setMinimumSize(390, 460)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 0, 22, 22)
        box.addStretch()
        self.tools = QWidget()          # as high on every card, so that the titles line up
        self.tools.setFixedHeight(255)
        rows = QVBoxLayout(self.tools)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(3)
        for view, (name, about) in section.tools.items():
            row = ToolRow(view, name, about)
            row.setMinimumHeight(40)
            row.setMaximumHeight(62)
            row.clicked.connect(lambda _=False, v=view: self.picked.emit(v))
            rows.addWidget(row, 1)
        rows.addStretch()
        box.addWidget(self.tools)

    def set_note(self, note, alert=False):
        self.note, self.alert = note, alert
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def draw_art(self, p, box):
        """What this section is about, behind the text."""

    def redraw(self):
        self.art = None
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.art = None

    def paintEvent(self, _):
        box, hover = QRectF(self.rect()), self.underMouse()
        ratio = self.devicePixelRatioF()
        if self.art is None or self.art.devicePixelRatio() != ratio:
            self.art = QPixmap(self.size() * ratio)
            self.art.setDevicePixelRatio(ratio)
            self.art.fill(QColor(20, 21, 20))
            q = QPainter(self.art)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            self.draw_art(q, box)
            q.end()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.drawPixmap(0, 0, self.art)
        base = self.tools.y() - 58                  # the title stands on this line
        shade = QLinearGradient(0, 0, 0, box.height())
        middle = max(0.05, min(0.95, (base - 60) / box.height()))
        shade.setColorAt(0, QColor(10, 11, 10, 0 if hover else 45))
        shade.setColorAt(max(0.02, middle - 0.3), QColor(10, 11, 10, 25 if hover else 70))
        shade.setColorAt(middle, QColor(10, 11, 10, 222))
        shade.setColorAt(1, QColor(10, 11, 10, 246))
        p.fillRect(box, shade)

        title = font(54, QFont.Bold, 4)
        p.fillRect(QRectF(24, base - QFontMetricsF(title).capHeight() - 20, 110 if hover else 52, 4), GOLD)
        p.setFont(title)
        p.setPen(Qt.white)
        p.drawText(QPointF(22, base), self.section.name.upper())
        small = font(16, spacing=0.3)
        p.setFont(small)
        p.setPen(BONE)
        p.drawText(QPointF(24, base + 30), QFontMetricsF(small).elidedText(
            self.section.about, Qt.ElideRight, box.width() - 48))

        if self.note:
            tag = font(14, QFont.DemiBold, 0.6)
            text = QFontMetricsF(tag).elidedText(self.note.upper(), Qt.ElideRight, box.width() - 70)
            badge = QRectF(22, 22, QFontMetricsF(tag).horizontalAdvance(text) + 24, 30)
            p.fillRect(badge, RED if self.alert else QColor(10, 11, 10, 215))
            p.fillRect(QRectF(badge.left(), badge.top(), 3, badge.height()), Qt.white if self.alert else GOLD)
            p.setFont(tag)
            p.setPen(Qt.white if self.alert else BONE)
            p.drawText(badge.adjusted(3, 0, 0, 0), Qt.AlignCenter, text)

        p.setRenderHint(QPainter.Antialiasing, False)
        p.setBrush(Qt.NoBrush)
        p.setPen(EDGE)
        p.drawRect(box.adjusted(0, 0, -1, -1))
        if hover:                                   # brackets in the corners
            w, h, k = box.width(), box.height(), 26
            for x, y, dx, dy in ((0, 0, 1, 1), (w, 0, -1, 1), (0, h, 1, -1), (w, h, -1, -1)):
                p.fillRect(QRectF(x, y, dx * k, dy * 3).normalized(), GOLD)
                p.fillRect(QRectF(x, y, dx * 3, dy * k).normalized(), GOLD)


class StashCard(SectionCard):
    got = Signal(int, QImage)

    def __init__(self, section):
        super().__init__(section)
        self.icons = {}
        self.got.connect(self.on_icon)
        threading.Thread(target=self.load, daemon=True).start()

    def load(self):
        for n, (i, _, _) in enumerate(LOOT):
            file = scan.ICONS / f"{i}.webp"
            try:
                if not file.exists():               # downloads it
                    scan.load_icon(SimpleNamespace(id=i, icon=f"https://assets.tarkov.dev/{i}-grid-image.webp"))
                image = QImage(str(file))
                if not image.isNull():
                    self.got.emit(n, image)
            except (OSError, RuntimeError):         # no picture, or the window is closed
                continue

    def on_icon(self, n, image):
        self.icons[n] = image
        self.redraw()

    def draw_art(self, p, box):
        cols = max(7, round(box.width() / 78))      # whole cells, from edge to edge
        size = box.width() / cols
        rows = int(box.height() / size) + 1
        p.setPen(QPen(QColor(52, 54, 51), 1))
        for c in range(cols + 1):
            p.drawLine(QPointF(c * size, 0), QPointF(c * size, box.height()))
        for r in range(rows + 1):
            p.drawLine(QPointF(0, r * size), QPointF(box.width(), r * size))
        for n, c, r in pack(cols, rows):
            _, w, h = LOOT[n]
            area = QRectF(c * size, r * size, w * size, h * size)
            if n in self.icons:
                p.drawImage(area, self.icons[n])
            else:
                p.fillRect(area.adjusted(1, 1, -1, -1), QColor(38, 41, 40))


class QuestsCard(SectionCard):
    def __init__(self, section):
        super().__init__(section)
        self.pictures, self.place = {}, "Customs"

    def set_picture(self, name, image):
        self.pictures[name] = image
        if name == self.place:
            self.redraw()

    def set_place(self, name):
        if name != self.place:
            self.place = name
            self.redraw()

    def draw_art(self, p, box):
        image = self.pictures.get(self.place)
        if image:
            top = QRectF(0, 0, box.width(), box.height() * 0.72)    # the text covers the rest
            k = max(top.width() / image.width(), top.height() / image.height())
            w, h = top.width() / k, top.height() / k
            p.drawImage(top, image, QRectF((image.width() - w) / 2, (image.height() - h) / 2, w, h))
        else:
            p.setPen(QPen(QColor(44, 47, 44), 1))
            for n in range(1, 16):                  # height lines
                p.drawEllipse(QPointF(box.width() * 0.62, box.height() * 0.3), n * 46, n * 31)
        # a route with its stops, as on the maps
        spots = [QPointF(box.width() * x, box.height() * y)
                 for x, y in ((0.12, 0.36), (0.31, 0.27), (0.5, 0.33), (0.68, 0.2), (0.88, 0.25))]
        p.setPen(QPen(QColor(0, 0, 0, 150), 6, Qt.SolidLine, Qt.RoundCap))
        p.drawPolyline(spots)
        p.setPen(QPen(GOLD.lighter(115), 2.5, Qt.DashLine))
        p.drawPolyline(spots)
        p.setFont(font(16, QFont.Bold))
        for n, at in enumerate(spots, 1):
            self.draw_stop(p, at, n)

    def draw_stop(self, p, at, n):
        p.setPen(QPen(QColor(12, 12, 12), 2))
        p.setBrush(GOLD)
        p.drawEllipse(at, 15, 15)
        p.drawText(QRectF(at.x() - 15, at.y() - 15, 30, 30), Qt.AlignCenter, str(n))


class LootingCard(QuestsCard):
    """Another map, with the same kind of route past bags instead of numbers"""

    def __init__(self, section):
        super().__init__(section)
        self.place = "Interchange"

    def draw_stop(self, p, at, n):
        p.setPen(QPen(QColor(12, 12, 12), 2))
        p.setBrush(QColor(24, 25, 23))
        p.drawEllipse(at, 19, 19)
        icon("loot").paint(p, round(at.x()) - 12, round(at.y()) - 12, 24, 24)


CARDS = {"stash": StashCard, "quests": QuestsCard, "looting": LootingCard}      # sections with a picture of their own


class HomePage(QWidget):
    opened = Signal(str)                # section
    picked = Signal(str)                # view

    def __init__(self):
        super().__init__()
        self.cards = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(GAP, GAP, GAP, 6)
        row.setSpacing(GAP)
        for key, section in SECTIONS.items():
            card = self.cards[key] = CARDS.get(key, SectionCard)(section)
            card.clicked.connect(lambda k=key: self.opened.emit(k))
            card.picked.connect(self.picked)
            row.addWidget(card, 1)

    def show_state(self, mode, items, quests, raid):
        """items: how many are in the last screenshot, None without one. quests: how many you have.
        raid: the raid you are in, or None"""
        self.cards["stash"].set_note("Ctrl+V to scan a screenshot" if items is None
                                     else f"{items} item{'s' * (items != 1)} in the last screenshot")
        looting = raid and raid.get("aim", "quests") != "quests"
        self.cards["looting"].set_place(raid["place"] if looting else "Interchange")
        self.cards["looting"].set_note(f"In raid: {raid['place']}" if looting else "", alert=bool(looting))
        raid = None if looting else raid
        card = self.cards["quests"]
        card.set_place(raid["place"] if raid else "Customs")
        if raid:
            card.set_note(f"In raid: {raid['place']}", alert=True)
        else:
            card.set_note(f"{quests} active quest{'s' * (quests != 1)} in {mode}" if quests
                          else f"No quests ticked in {mode} yet")
