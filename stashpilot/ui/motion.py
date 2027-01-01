"""How everything reacts: hover, press, choosing, scrolling and going to another page. The colours come from theme.py.

Everything glides in a fraction of a second, and stands still when Windows has its animations switched off.
"""
import ctypes
import sys

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QAbstractScrollArea, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLayout, QMenu,
                               QSizePolicy, QWidgetAction, QGraphicsView, QListView, QPushButton,
                               QTreeWidget, QWidget)
from shiboken6 import isValid

from .theme import (BACK, BLUE, DIM, EDGE, EDGE2, FIELD, GAP, GOLD, GREEN, RAISED, RED, SOFT, SURFACE, TEXT, TINT, icon,
                    deck, font, look, spaced)

IN, OUT, SLIDE = 110, 220, 210      # ms: the mouse comes, the mouse leaves, something moves


def moves():
    """Whether Windows wants animations"""
    on = ctypes.c_int(1)
    if sys.platform == "win32":
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)
    return bool(on.value)


MOVES = moves()


def mix(a, b, t):
    """The colour at t between a (0) and b (1)"""
    return QColor(*(round(x + (y - x) * t) for x, y in zip(a.getRgb(), b.getRgb())))


def clear(color, alpha=0):
    return QColor(color.red(), color.green(), color.blue(), alpha)


class Alive:
    """For a widget or map marker: values that glide to where they should be, and a new picture for each step"""

    def at(self, name):
        return self.__dict__.setdefault("_at", {}).get(name, 0.0)

    def put(self, name, value):
        self.__dict__.setdefault("_at", {})[name] = float(value)
        self.update()

    def glide(self, name, to, ms=IN):
        runs = self.__dict__.setdefault("_runs", {})
        run = runs.get(name)
        if not MOVES or not self.isVisible():
            if run:
                run.stop()
            self.put(name, to)
            return
        if run and run.state() == QVariantAnimation.Running and run.endValue() == to:
            return
        if not run:
            run = runs[name] = QVariantAnimation(easingCurve=QEasingCurve.OutCubic)
            run.valueChanged.connect(lambda v: self.put(name, v) if isValid(self) else run.stop())
        run.stop()
        run.setStartValue(self.at(name))
        run.setEndValue(float(to))
        run.setDuration(ms)
        run.start()


class Hover(Alive):
    """"hover" and "down" for something you can click"""

    def enterEvent(self, e):
        super().enterEvent(e)
        self.glide("hover", 1)

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.glide("hover", 0, OUT)

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        if e.button() == Qt.LeftButton:
            self.glide("down", 1, 60)

    def mouseReleaseEvent(self, e):
        self.glide("down", 0, OUT)
        super().mouseReleaseEvent(e)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.put("hover", 0)
        self.put("down", 0)


# look: fill, fill under the mouse, fill when chosen, text, text under the mouse, text when chosen, edge, edge when chosen
WHITE = QColor(255, 255, 255)
LOOKS = {
    None: (SURFACE, QColor("#303a42"), TINT, TEXT, WHITE, WHITE, clear(EDGE), clear(BLUE, 130)),
    "main": (GOLD, QColor("#ffd869"), GOLD, BACK, BACK, BACK, clear(GOLD), clear(GOLD)),
    "go": (QColor("#1d3d27"), QColor("#28573a"), GREEN, QColor("#c9f5cd"), WHITE, BACK, clear(GREEN, 90), GREEN),
    "danger": (QColor("#3d1d21"), QColor("#5a282d"), RED, QColor("#ffc4c0"), WHITE, BACK, clear(RED, 110), RED),
    "choice": (SURFACE, QColor("#303a42"), TINT, SOFT, WHITE, WHITE, clear(EDGE), clear(BLUE, 200)),
    "part": (clear(RAISED), clear(RAISED, 200), BLUE, SOFT, TEXT, BACK, clear(EDGE), clear(BLUE)),
    "level": (FIELD, RAISED, BLUE, DIM, TEXT, BACK, clear(EDGE), clear(BLUE)),
    "tab": (clear(WHITE), clear(WHITE, 16), TINT, SOFT, TEXT, WHITE, clear(EDGE), clear(BLUE, 130)),
    "tool": (clear(RAISED), RAISED, TINT, SOFT, TEXT, BLUE, clear(EDGE), clear(BLUE)),
    "new": (clear(GOLD, 26), clear(GOLD, 60), GOLD, GOLD, GOLD, BACK, clear(GOLD, 120), GOLD),
}
LOOKS["menu"] = LOOKS[None]


class Button(Hover, QPushButton):
    """The only kind of button in the app. theme.look() gives it one of the looks above; the sizes come from the style sheet."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.setCursor(Qt.PointingHandCursor)
        self.slid = False               # a Slide behind it shows that it is chosen
        self.ring = False               # you came here with the keyboard
        self.put("on", self.isChecked())
        self.toggled.connect(lambda on: self.glide("on", on, 160))

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.EnabledChange:
            self.setCursor(Qt.PointingHandCursor if self.isEnabled() else Qt.ArrowCursor)
            self.glide("off", not self.isEnabled(), 160)

    def focusInEvent(self, e):
        self.ring = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self.ring = False
        super().focusOutEvent(e)

    def paintEvent(self, _):
        hover, down, on = self.at("hover") * self.isEnabled(), self.at("down"), self.at("on")
        fill, fill2, chosen, text, text2, text3, edge, edge3 = LOOKS.get(self.property("look"), LOOKS[None])
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setOpacity(1 - 0.6 * self.at("off"))
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if down:                        # gives way a little
            k, c = 1 - 0.035 * down, box.center()
            p.translate(c)
            p.scale(k, k)
            p.translate(-c)
        back = mix(fill, fill2, hover)
        if not self.slid:
            back = mix(back, mix(chosen, WHITE, 0.07 * hover), on)
        elif on:
            back = clear(back, round(back.alpha() * (1 - on)))
        line = clear(BLUE, 255) if self.ring else mix(edge, edge3, 0 if self.slid else on)
        p.setPen(QPen(line, 1.5 if self.ring else 1) if line.alpha() else Qt.NoPen)
        p.setBrush(back)
        p.drawRoundedRect(box, 6, 6)

        words, size = self.text(), self.iconSize() if not self.icon().isNull() else QSize(0, 0)
        p.setFont(self.font())
        wide = self.fontMetrics().size(Qt.TextShowMnemonic, words).width() if words else 0
        room = box.adjusted(0, 0, -18 if self.menu() else 0, 0)
        x = room.center().x() - (size.width() + wide) / 2 + (GAP / 2 if size.width() > size.height() and not words else 0)
        if size.width():
            spot = QRect(round(x), round(box.center().y() - size.height() / 2), size.width(), size.height())
            much = p.opacity()
            for state, part in ((QIcon.Off, 1 - on), (QIcon.On, on)):
                if part > 0.01:
                    p.setOpacity(much * part * (1 if on or self.property("look") not in ("tab", "tool") else 0.75 + 0.25 * hover))
                    self.icon().paint(p, spot, Qt.AlignCenter, QIcon.Normal, state)
            p.setOpacity(much)
        if words:
            p.setPen(mix(mix(text, text2, hover), text3, on))
            p.drawText(QRectF(x + size.width(), box.top(), wide + 2, box.height()), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextShowMnemonic, words)
        if self.menu():
            y = box.center().y() - 1 + 2 * hover
            p.setPen(QPen(mix(SOFT, WHITE, hover), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            x = box.right() - 16
            p.drawPolyline([QPointF(x - 4, y - 1.5), QPointF(x, y + 2.5), QPointF(x + 4, y - 1.5)])


def tool(name, tip=""):
    """A small button with only an icon"""
    button = look(Button(autoDefault=False), "tool")
    button.setIcon(icon(name))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    return button


class Shy(Button):
    """Keeps only its icon when the window is too narrow for the text."""

    def __init__(self, text, sign, **kw):
        super().__init__(text, **kw)
        self.full = text
        deck(self, sign)
        self.setFont(font(15, QFont.DemiBold))
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def wide(self):
        return self.fontMetrics().horizontalAdvance(self.full) + self.iconSize().width() + 30

    def sizeHint(self):
        return QSize(self.wide(), super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(self.iconSize().width() + 20, super().minimumSizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.setText(self.full if self.width() >= self.wide() - 6 else "")


class Flow(QLayout):
    """One widget after the other, on as many lines as that takes."""

    def __init__(self, parent=None, gap=6):
        super().__init__(parent)
        self.gap, self.parts = gap, []
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.parts.append(item)

    def count(self):
        return len(self.parts)

    def itemAt(self, n):
        return self.parts[n] if 0 <= n < len(self.parts) else None

    def takeAt(self, n):
        return self.parts.pop(n) if 0 <= n < len(self.parts) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.lay(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.lay(rect, True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        sizes = [i.sizeHint() for i in self.parts]
        return QSize(max((s.width() for s in sizes), default=0), max((s.height() for s in sizes), default=0))

    def lay(self, rect, move):
        """-> the height that it takes"""
        x = y = line = 0
        for i in self.parts:
            size = i.sizeHint()
            if x and x + size.width() > rect.width():
                x, y, line = 0, y + line + self.gap, 0
            if move:
                i.setGeometry(QRect(rect.x() + x, rect.y() + y, size.width(), size.height()))
            x, line = x + size.width() + self.gap, max(line, size.height())
        return y + line


class Parts(QFrame):
    """A row of buttons to choose which part of something you see. parts: {key: name}"""
    picked = Signal(str)

    def __init__(self, parts):
        super().__init__()
        look(self, "trough")
        self.group, self.buttons = QButtonGroup(self), {}
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(3)
        marker = Slide(self.group, self, solid=True)
        for key, name in parts.items():
            b = self.buttons[key] = look(Button(name, checkable=True, checked=not self.buttons), "part")
            self.group.addButton(b)
            row.addWidget(b, 1)
            marker.watch(b)
            b.clicked.connect(lambda _=False, key=key: self.picked.emit(key))

    def now(self):
        return next(key for key, b in self.buttons.items() if b.isChecked())

    def choose(self, key):
        """Without a signal"""
        self.buttons[key].setChecked(True)


def popover(button, inside):
    """Makes this button open a small panel with settings."""
    look(button, "menu")
    menu = QMenu(button)
    action = QWidgetAction(menu)
    action.setDefaultWidget(inside)
    menu.addAction(action)
    button.setMenu(menu)


def confirm(button, text="Copied"):
    """Tells on the button itself that it worked, and then turns back."""
    if button.property("was"):
        return
    was, sign, size = button.text(), button.icon(), button.iconSize()
    button.setProperty("was", was)
    button.setMinimumWidth(button.width())
    button.setText(text)
    button.setIcon(spaced("done", 19))

    def back():
        button.setProperty("was", None)
        button.setText(was)
        button.setIcon(sign)
        button.setIconSize(size)
        button.setMinimumWidth(0)
    QTimer.singleShot(1400, button, back)


class Check(Hover, QCheckBox):
    """A box to tick: things in a list, and what is done"""
    WIDE, ROOM = 17, 7

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.setCursor(Qt.PointingHandCursor)
        self.put("on", self.isChecked())
        self.toggled.connect(lambda on: self.glide("on", on, 170))

    def sizeHint(self):
        words = self.fontMetrics().size(Qt.TextShowMnemonic, self.text())
        return QSize(self.WIDE + (self.ROOM + words.width() + 3 if self.text() else 0), max(words.height(), 22))

    minimumSizeHint = sizeHint

    def hitButton(self, spot):
        return self.rect().contains(spot)

    def draw_mark(self, p, box, hover, on):
        p.setPen(QPen(mix(mix(EDGE2, TEXT, hover), GOLD, on), 1.6))
        p.setBrush(mix(mix(FIELD, RAISED, hover), GOLD, on))
        p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 4, 4)
        if on > 0.05:
            a, b, c = (box.topLeft() + QPointF(x, y) for x, y in ((4.6, 8.8), (7.4, 11.6), (12.6, 5.8)))
            first, rest = min(1, on / 0.4), max(0, (on - 0.4) / 0.6)
            p.setPen(QPen(BACK, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([a, a + (b - a) * first] + ([b + (c - b) * rest] if rest else []))

    def paintEvent(self, _):
        hover, on = self.at("hover") * self.isEnabled(), self.at("on")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        high = 17
        self.draw_mark(p, QRectF(0, (self.height() - high) // 2, self.WIDE, high), hover, on)
        if self.hasFocus() and self.focus_ring:
            p.setPen(QPen(BLUE, 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        p.setFont(self.font())
        p.setPen(mix(self.palette().windowText().color(), WHITE, hover))
        p.drawText(self.rect().adjusted(self.WIDE + self.ROOM, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft | Qt.TextShowMnemonic, self.text())

    focus_ring = False

    def focusInEvent(self, e):
        self.focus_ring = e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason)
        super().focusInEvent(e)


class Switch(Check):
    """An option that is on or off"""
    WIDE, ROOM = 30, 8

    def draw_mark(self, p, box, hover, on):
        p.setPen(Qt.NoPen)
        p.setBrush(mix(mix(EDGE, EDGE2, hover), mix(BLUE, WHITE, 0.18 * hover), on))
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        size = box.height() - 5
        x = box.left() + 2.5 + (box.width() - box.height()) * on
        p.setBrush(mix(QColor("#c9d1d7"), WHITE, max(on, hover)))
        p.drawEllipse(QRectF(x, box.top() + 2.5, size, size))


class Slide(QWidget):
    """Lies behind a row of buttons and slides to the one you choose."""

    def __init__(self, group, parent, solid=False):
        super().__init__(parent)
        self.group, self.solid, self.to = group, solid, None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.run = QVariantAnimation(self, easingCurve=QEasingCurve.OutCubic, duration=SLIDE)
        self.run.valueChanged.connect(self.setGeometry)
        group.buttonToggled.connect(lambda b, on: on and self.go(b))
        for b in group.buttons():
            self.watch(b)
        self.hide()

    def watch(self, button):
        button.slid = True
        button.installEventFilter(self)
        if button.isChecked():
            self.to = button
            QTimer.singleShot(0, self, self.settle)

    def go(self, button):
        old, self.to = self.to, button
        if MOVES and self.isVisible() and old and old is not button and old.isVisible() and button.isVisible():
            self.run.stop()
            self.run.setStartValue(self.geometry())
            self.run.setEndValue(button.geometry())
            self.run.start()
        else:
            self.settle()

    def settle(self):
        """Right behind the chosen button, without sliding"""
        self.run.stop()
        if self.to is not None and self.to.parentWidget() is not self.parentWidget():
            self.setParent(self.to.parentWidget())
        there = self.to is not None and self.to.isVisibleTo(self.parentWidget())
        if there:
            self.setGeometry(self.to.geometry())
            self.lower()
        self.setVisible(there)

    def eventFilter(self, button, e):
        if button is self.to and e.type() in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            if self.run.state() == QVariantAnimation.Running and button.isVisible():
                self.run.setEndValue(button.geometry())
            else:
                self.settle()
        return False

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(BLUE if self.solid else TINT)
        p.drawRoundedRect(box, 6, 6)
        if not self.solid:
            p.setBrush(BLUE)
            p.drawRoundedRect(QRectF(box.left() + 12, box.bottom() - 2, box.width() - 24, 2), 1, 1)


class Veil(Alive, QWidget):
    """A picture of the page you leave. It fades away over the new one."""

    def __init__(self, over):
        for old in over.findChildren(Veil, options=Qt.FindDirectChildrenOnly):
            old.setParent(None)
            old.deleteLater()
        self.picture = over.grab()
        super().__init__(over)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(over.rect())
        self.put("on", 1)
        self.show()
        self.raise_()

    def lift(self):
        """Call when the new page is in place."""
        self.raise_()
        QTimer.singleShot(0, self, self.leave)

    def leave(self):
        self.glide("on", 0, 170)
        QTimer.singleShot(200, self, self.deleteLater)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setOpacity(self.at("on"))
        p.drawPixmap(0, 0, self.picture)


def veil(over):
    """-> a Veil to lift after the page is changed, or None when there is nothing to see"""
    return Veil(over) if MOVES and over.isVisible() and not over.window().isMinimized() else None


def slide_in(widget, way):
    """Moves a panel to where it stands now. way: where it comes from, seen from there"""
    end = widget.pos()
    if not MOVES or not widget.isVisible():
        return
    run = QVariantAnimation(widget, easingCurve=QEasingCurve.OutCubic, duration=SLIDE)
    run.setStartValue(end + way)
    run.setEndValue(end)
    run.valueChanged.connect(widget.move)
    widget.move(end + way)
    run.start(QVariantAnimation.DeleteWhenStopped)


class Rows(Alive, QWidget):
    """For a list: a soft light on the row under the mouse, smooth scrolling, and rows that open or tick wherever you click them."""

    def __init__(self, view):
        super().__init__(view.viewport())
        self.view, self.bar, self.row, self.pressed, self.twice = view, view.verticalScrollBar(), None, None, False
        self.items = isinstance(view, QAbstractItemView)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.run = QVariantAnimation(self, easingCurve=QEasingCurve.OutCubic, duration=170)
        self.run.valueChanged.connect(lambda v: self.bar.setValue(round(v)))
        self.bar.sliderPressed.connect(self.run.stop)
        if self.items:
            view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
            view.viewport().setMouseTracking(True)
            self.bar.valueChanged.connect(lambda _: self.follow())
            view.model().modelReset.connect(self.leave)
            view.model().rowsRemoved.connect(self.leave)
        if self.clicks():
            view.setExpandsOnDoubleClick(False)
        view.viewport().installEventFilter(self)

    def clicks(self):
        """Whether a click on a row opens or ticks it: not where it selects something"""
        return isinstance(self.view, QTreeWidget) and not self.view.property("selects")

    def leave(self, *_):
        self.row = None
        self.glide("on", 0, OUT)

    def follow(self, spot=None):
        """The light goes to the row under the mouse."""
        port = self.view.viewport()
        if spot is None:
            if not port.underMouse():
                return
            spot = port.mapFromGlobal(QCursor.pos())
        index = self.view.indexAt(spot)
        if not index.isValid():
            self.leave()
            return
        r = self.view.visualRect(index)
        row = QRect(0, r.top(), port.width(), r.height())
        if self.row is None:
            self.put("on", 0)
        self.row = row
        self.setGeometry(row)
        self.show()
        self.raise_()
        self.glide("on", 1)

    def act(self, item, spot):
        """A click beside the arrow and the box"""
        view = self.view
        ticks = bool(item.flags() & Qt.ItemIsUserCheckable) and item.data(0, Qt.CheckStateRole) is not None
        if spot.x() < view.visualItemRect(item).left() + (26 if ticks else 0):
            return
        if item.childCount() or item.childIndicatorPolicy() == item.ChildIndicatorPolicy.ShowIndicator:
            item.setExpanded(not item.isExpanded())
        elif ticks and item.flags() & Qt.ItemIsEnabled and not view.property("doubles"):
            item.setCheckState(0, Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked)

    def scroll(self, e):
        down = e.angleDelta().y()
        if not down or e.pixelDelta().y() or e.modifiers() or not self.bar.maximum() or not MOVES:
            return False
        going = self.run.state() == QVariantAnimation.Running
        now = self.run.endValue() if going else self.bar.value()
        to = max(self.bar.minimum(), min(self.bar.maximum(), now - down * 0.8))
        if to == now:
            return going                # at the end: whatever is around it may scroll
        self.run.stop()
        self.run.setStartValue(float(self.bar.value()))
        self.run.setEndValue(float(to))
        self.run.start()
        return True

    def eventFilter(self, port, e):
        kind = e.type()
        if kind == QEvent.Wheel:
            return self.scroll(e)
        if not self.items:
            return False
        if kind == QEvent.MouseMove:
            self.follow(e.position().toPoint())
        elif kind == QEvent.Leave:
            self.leave()
        elif self.clicks():
            if kind == QEvent.MouseButtonPress and e.button() == Qt.LeftButton:
                self.pressed, self.twice = self.view.itemAt(e.position().toPoint()), False
            elif kind == QEvent.MouseButtonDblClick:
                self.twice = True
            elif kind == QEvent.MouseButtonRelease and e.button() == Qt.LeftButton and not self.twice:
                spot = e.position().toPoint()
                item, was = self.view.itemAt(spot), self.pressed
                self.pressed = None
                if item is not None and item is was:
                    QTimer.singleShot(0, self, lambda: self.later(spot))     # after the view did its own part
        return False

    def later(self, spot):
        item = self.view.itemAt(spot)
        if item is not None:
            self.act(item, spot)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(140, 195, 240, round(24 * self.at("on"))))


def enliven(window):
    """Call once when a window or dialog is made: its lists and fields react like the rest."""
    for view in window.findChildren(QAbstractScrollArea):
        if not isinstance(view, (QGraphicsView, QListView)):
            Rows(view)
    for box in window.findChildren(QComboBox):
        if not box.isEditable():
            box.setCursor(Qt.PointingHandCursor)
