"""The tutorial: walks through the real pages and lights up one part of the window at a time."""
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRegion
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .theme import GOLD, font

ROOM, AWAY = 6, 16              # around what is lit up | between that and the card
PLAIN = ("QPushButton {font-weight: bold; padding: 7px 16px; background: #333; color: #ccc; border: 1px solid #555;"
         " border-radius: 5px} QPushButton:hover {background: #444}")
MAIN = ("QPushButton {font-weight: bold; padding: 8px 20px; background: #f2b91e; color: black; border: 0;"
        " border-radius: 5px} QPushButton:hover {background: #ffcf45}")


@dataclass
class Step:
    view: str                   # page to show
    title: str
    text: str
    parts: Callable = lambda: []        # -> the widgets to light up
    live: bool = False          # whether they can be used meanwhile


class Tour(QWidget):
    """Lies over the whole window. Nothing below it can be clicked, except in a live step."""
    shown = Signal(str)         # view that the step is about
    ended = Signal()

    def __init__(self, window, steps):
        super().__init__(window)
        self.steps, self.at, self.hole = steps, 0, QRect()
        self.setFocusPolicy(Qt.StrongFocus)
        self.card = QFrame(self, objectName="tour")
        self.card.setCursor(Qt.ArrowCursor)
        self.card.setStyleSheet("#tour {background: #1a1b19; border: 1px solid #f2b91e} QLabel {color: #d6d3c4}")
        self.card.setFixedWidth(430)
        self.title, self.text, self.count = QLabel(wordWrap=True), QLabel(wordWrap=True), QLabel()
        self.title.setFont(font(22, QFont.DemiBold, 0.8))
        self.text.setStyleSheet("font-size: 14px")
        self.count.setStyleSheet("color: #92907f")
        self.skip, self.back, self.next = QPushButton("Skip"), QPushButton("Back"), QPushButton()
        for b, style, does in ((self.skip, PLAIN, self.stop), (self.back, PLAIN, lambda: self.show_step(self.at - 1)),
                               (self.next, MAIN, self.go_on)):
            b.setStyleSheet(style)
            b.setFocusPolicy(Qt.NoFocus)        # the keys below do the same
            b.clicked.connect(does)
        self.skip.setToolTip("Esc")
        self.back.setToolTip("←")
        self.next.setToolTip("→ or Enter")
        row = QHBoxLayout()
        row.addWidget(self.count)
        row.addStretch()
        for b in (self.skip, self.back, self.next):
            row.addWidget(b)
        box = QVBoxLayout(self.card)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(12)
        for part in (self.title, self.text):
            box.addWidget(part)
        box.addLayout(row)
        self.watch = QTimer(self, interval=100)     # pages still load or change size
        self.watch.timeout.connect(self.place)
        self.hide()

    def start(self):
        self.show()
        self.watch.start()
        self.show_step(0)

    def stop(self):
        if self.watch.isActive():
            self.watch.stop()
            self.hide()
            self.ended.emit()

    def go_on(self):
        if self.at + 1 < len(self.steps):
            self.show_step(self.at + 1)
        else:
            self.stop()

    def show_step(self, n):
        self.at = max(0, n)
        step = self.steps[self.at]
        self.shown.emit(step.view)
        self.title.setText(step.title)
        self.text.setText(step.text)
        self.count.setText(f"{self.at + 1} of {len(self.steps)}")
        last = self.at + 1 == len(self.steps)
        self.skip.setVisible(not last)
        self.back.setVisible(self.at > 0)
        self.next.setText("Done" if last else "Next" if self.at else "Show me")
        inside = self.card.width() - 46             # else Qt makes room for too few lines
        for label in (self.title, self.text):
            label.setFixedHeight(label.heightForWidth(inside))
        self.card.layout().activate()               # forget the height of the step before
        self.card.adjustSize()
        self.hole = None
        self.place()
        self.raise_()
        self.setFocus()

    def place(self):
        """Puts the light on the parts of this step and the card beside them."""
        window, step = self.parentWidget(), self.steps[self.at]
        hole = QRect()
        for part in step.parts():
            if part.isVisible():
                hole |= QRect(part.mapTo(window, QPoint(0, 0)), part.size())
        if not hole.isEmpty():
            hole = hole.adjusted(-ROOM, -ROOM, ROOM, ROOM) & window.rect().adjusted(3, 3, -3, -3)
        if self.size() == window.size() and hole == self.hole:
            return
        self.hole = hole
        self.setGeometry(window.rect())
        self.setMask(QRegion(self.rect()) - QRegion(hole)) if step.live and not hole.isEmpty() else self.clearMask()
        self.card.move(self.beside(hole))
        self.update()

    def beside(self, hole):
        w, h = self.card.width(), self.card.height()
        area = self.rect().adjusted(AWAY, AWAY, -AWAY, -AWAY)
        x = max(area.left(), min(hole.center().x() - w // 2, area.right() - w))
        y = max(area.top(), min(hole.center().y() - h // 2, area.bottom() - h))
        if hole.isEmpty():
            return QPoint(area.center().x() - w // 2, area.center().y() - h // 2)
        for spot in (QPoint(x, hole.bottom() + AWAY), QPoint(x, hole.top() - AWAY - h),
                     QPoint(hole.right() + AWAY, y), QPoint(hole.left() - AWAY - w, y)):
            if area.contains(QRect(spot, self.card.size())):
                return spot
        return QPoint(x, min(hole.bottom() - 2 * AWAY, area.bottom()) - h)      # too big: on top of it, at the bottom

    def paintEvent(self, _):
        p = QPainter(self)
        p.setClipRegion(QRegion(self.rect()) - QRegion(self.hole or QRect()))
        p.fillRect(self.rect(), QColor(0, 0, 0, 175))
        if self.hole:
            p.setClipping(False)
            p.setPen(QPen(GOLD, 2))
            p.drawRect(self.hole.adjusted(-1, -1, 1, 1))

    # ---- nothing gets through to the page below
    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.stop()
        elif e.key() in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.go_on()
        elif e.key() == Qt.Key_Left:
            self.show_step(self.at - 1)

    def focusNextPrevChild(self, _):
        return True

    def mousePressEvent(self, e):
        e.accept()

    mouseReleaseEvent = mouseDoubleClickEvent = wheelEvent = contextMenuEvent = mousePressEvent
