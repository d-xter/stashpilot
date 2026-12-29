"""The home screen: one big card for each section of the app, with its tools listed on it."""
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .theme import BLUE, DIM, EDGE, PANEL, RAISED, RED, SOFT, TEXT, art, font, icon


@dataclass
class Section:
    name: str
    about: str
    tools: dict         # view -> (name, what it does)


# A new tool goes here, with an icon named after its view in assets/icons, and its page in Window. The cards and the tabs follow from this.
# The picture of a section is assets/art/<key>.jpg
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


GAP = 14


class ToolRow(QPushButton):
    """One tool on a card."""

    def __init__(self, view, name, about):
        super().__init__(name)
        self.about, self.view = about, view
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setAccessibleDescription(about)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        box, on = QRectF(self.rect()), self.underMouse() or self.hasFocus()
        if on:
            p.setPen(QPen(BLUE, 1))
            p.setBrush(QColor(94, 179, 255, 56 if self.isDown() else 34))
            p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        icon(self.view, (BLUE if on else TEXT).name()).paint(p, 14, round(box.height() / 2) - 13, 26, 26)
        name = font(17, QFont.DemiBold, 0.3)
        p.setFont(name)
        p.setPen(TEXT)
        p.drawText(box.adjusted(54, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        left = 54 + QFontMetricsF(name).horizontalAdvance(self.text()) + 20
        small = font(13)
        p.setFont(small)
        p.setPen(SOFT)
        area = box.adjusted(left, 0, -32, 0)
        p.drawText(area, Qt.AlignVCenter | Qt.AlignRight,
                   QFontMetricsF(small).elidedText(self.about, Qt.ElideRight, area.width()))
        p.setPen(QPen(BLUE if on else DIM, 1.6))
        x, y = box.width() - 18, box.height() / 2
        p.drawPolyline([QPointF(x, y - 5), QPointF(x + 5, y), QPointF(x, y + 5)])


class SectionCard(QWidget):
    """Click the picture to go on where you were, or a tool to go straight there."""
    clicked = Signal()
    picked = Signal(str)                # view

    def __init__(self, key, section):
        super().__init__()
        self.key, self.section, self.note, self.alert = key, section, "", False
        self.back = None                # the picture, kept until the size changes
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setMinimumSize(390, 460)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 0, 12, 12)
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

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.back = None

    def drawn(self):
        """The picture of this section, going over into the panel with its tools"""
        ratio, high = self.devicePixelRatioF(), self.tools.y() - 10
        out = QPixmap(self.size() * ratio)
        out.setDevicePixelRatio(ratio)
        out.fill(PANEL)
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        image = art(self.key + ".jpg")
        if not image.isNull():
            wide = self.width() / image.width()
            k = min(max(wide, (high + 40) / image.height()), wide * 1.5)    # its lower edge is empty
            high = min(high, round(image.height() * k * 0.93))
            w, h = self.width() / k, high / k
            p.drawPixmap(QRectF(0, 0, self.width(), high), image, QRectF((image.width() - w) / 2, 0, w, h))
        shade = QLinearGradient(0, high - 210, 0, high)
        for at, alpha in ((0, 0), (0.5, 185), (1, 255)):
            shade.setColorAt(at, QColor(PANEL.red(), PANEL.green(), PANEL.blue(), alpha))
        p.fillRect(QRectF(0, high - 210, self.width(), 211), shade)
        p.end()
        return out

    def paintEvent(self, _):
        box, hover = QRectF(self.rect()), self.underMouse()
        if self.back is None or self.back.devicePixelRatio() != self.devicePixelRatioF():
            self.back = self.drawn()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(box.adjusted(1, 1, -1, -1), 10, 10)
        p.setClipPath(shape)
        p.drawPixmap(0, 0, self.back)

        base = self.tools.y() - 62                  # the title stands on this line
        title = font(46, QFont.Bold, 1.5)
        p.setFont(title)
        p.setPen(TEXT)
        p.drawText(QPointF(24, base), self.section.name)
        small = font(15)
        p.setFont(small)
        p.setPen(SOFT)
        p.drawText(QPointF(25, base + 26), QFontMetricsF(small).elidedText(
            self.section.about, Qt.ElideRight, box.width() - 50))
        line = QRectF(25, base + 40, box.width() - 50, 3)
        p.fillRect(line, RAISED)
        p.fillRect(QRectF(line.left(), line.top(), line.width() if hover else 70, 3), BLUE)

        if self.note:
            tag = font(13, QFont.DemiBold, 0.3)
            text = QFontMetricsF(tag).elidedText(self.note, Qt.ElideRight, box.width() - 80)
            badge = QRectF(18, 18, QFontMetricsF(tag).horizontalAdvance(text) + 42, 30)
            p.setPen(QPen(RED if self.alert else EDGE, 1))
            p.setBrush(QColor(53, 25, 28, 240) if self.alert else QColor(11, 13, 15, 220))
            p.drawRoundedRect(badge, 6, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(RED if self.alert else BLUE)
            p.drawEllipse(QPointF(badge.left() + 16, badge.center().y()), 4, 4)
            p.setFont(tag)
            p.setPen(TEXT)
            p.drawText(badge.adjusted(28, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, text)

        p.setClipping(False)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(BLUE, 2) if hover else QPen(EDGE, 1))
        p.drawPath(shape)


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
            card = self.cards[key] = SectionCard(key, section)
            card.clicked.connect(lambda k=key: self.opened.emit(k))
            card.picked.connect(self.picked)
            row.addWidget(card, 1)

    def show_state(self, mode, items, quests, raid):
        """items: how many are in the last screenshot, None without one. quests: how many you have.
        raid: the raid you are in, or None"""
        self.cards["stash"].set_note("Ctrl+V to scan a screenshot" if items is None
                                     else f"{items} item{'s' * (items != 1)} in the last screenshot")
        looting = raid and raid.get("aim", "quests") != "quests"
        self.cards["looting"].set_note(f"In raid: {raid['place']}" if looting else "", alert=bool(looting))
        raid = None if looting else raid
        card = self.cards["quests"]
        if raid:
            card.set_note(f"In raid: {raid['place']}", alert=True)
        else:
            card.set_note(f"{quests} active quest{'s' * (quests != 1)} in {mode}" if quests
                          else f"No quests ticked in {mode} yet")
