"""Pick a sight for a gun by looking through it, with the pictures of eftcompare.com."""
import threading
import time

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import eftcompare, guns
from .flips_page import GRAY
from .group_page import MAIN
from .notice import PICK
from .theme import icon


class View(QWidget):
    """The picture, as large as fits, or a text. A click zooms and the wheel goes to the next sight, like on the site."""
    clicked = Signal()
    turned = Signal(int)                    # 1: next, -1: the one before

    def __init__(self):
        super().__init__()
        self.image, self.text, self.click, self.wheel = None, "", "", 0
        self.setMinimumSize(480, 270)

    def sizeHint(self):
        return QSize(860, 484)

    def show_image(self, image, text=""):
        self.image, self.text = image, text
        self.update()

    def set_click(self, does):
        """What a click does, empty when it does nothing"""
        self.click = does
        self.setCursor(Qt.PointingHandCursor if does else Qt.ArrowCursor)
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.click:
            self.clicked.emit()

    mouseDoubleClickEvent = mousePressEvent         # clicking fast zooms every time

    def wheelEvent(self, e):
        self.wheel += e.angleDelta().y()
        while abs(self.wheel) >= 120:               # a touchpad sends many small ones
            step = 1 if self.wheel > 0 else -1
            self.wheel -= 120 * step
            self.turned.emit(-step)
        e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(17, 18, 17))
        if self.image:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            at = QRect((self.width() - size.width()) // 2, (self.height() - size.height()) // 2, size.width(), size.height())
            p.drawImage(at, self.image)
            hint = self.text or (f"Click: {self.click}\n" if self.click else "") + "Scroll: next sight"
            box = p.fontMetrics().boundingRect(QRect(0, 0, 400, 100), Qt.AlignLeft, hint).adjusted(0, 0, 20, 14)
            box.moveBottomLeft(at.bottomLeft() + QPoint(10, -10))
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(17, 18, 17, 205))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor(236, 234, 220))
            p.drawText(box.adjusted(10, 7, 0, 0), Qt.AlignLeft, hint)
        else:
            p.setPen(QColor(146, 144, 127))
            p.drawText(self.rect().adjusted(30, 0, -30, 0), Qt.AlignCenter | Qt.TextWordWrap, self.text)


class SightDialog(QDialog):
    got = Signal(str, object)               # path, QImage or None

    def __init__(self, parent, arsenal, gun, shop, picked=""):
        super().__init__(parent)
        self.setWindowTitle(f"Pick a sight for the {gun.name}")
        self.resize(1240, 700)
        self.arsenal, self.path, self.kept, self.place, self.what = arsenal, "", {}, "", ""
        self.search = QLineEdit(placeholderText="Search a sight…", clearButtonEnabled=True)
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.list = QTreeWidget(columnCount=3)
        self.list.setHeaderLabels(["Sight", "Zoom", "Price"])
        head = self.list.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        self.list.setColumnWidth(1, 60)
        self.list.setColumnWidth(2, 80)
        self.list.setIndentation(12)
        self.name = QLabel(wordWrap=True)
        self.view = View()
        self.places, self.whats = QButtonGroup(self), QButtonGroup(self)
        self.row = QHBoxLayout()
        self.credit = QLabel(f"Pictures: <a style='color:#8fb4d8' href='{eftcompare.SITE}'>eftcompare.com</a>, made by "
                             f"<a style='color:#8fb4d8' href='{eftcompare.MAKER}'>/user/Drumsmasher17/</a> on Reddit. "
                             "They are loaded from there when you look at a sight.", openExternalLinks=True, wordWrap=True)
        self.use = QPushButton("Put it on the gun")
        self.use.setStyleSheet(MAIN)
        close = QPushButton("Cancel")
        self.use.setDefault(True)
        self.use.clicked.connect(self.accept)
        close.clicked.connect(self.reject)
        left = QVBoxLayout()
        left.addWidget(self.search)
        left.addWidget(self.list, 1)
        right = QVBoxLayout()
        right.addWidget(self.name)
        right.addWidget(self.view, 1)
        right.addLayout(self.row)
        foot = QHBoxLayout()
        foot.addWidget(self.credit, 1)
        foot.addWidget(close)
        foot.addWidget(self.use)
        right.addLayout(foot)
        box = QHBoxLayout(self)
        box.addLayout(left, 2)
        box.addLayout(right, 5)
        self.fill(gun, shop, picked)
        self.list.currentItemChanged.connect(self.show_sight)
        self.list.itemDoubleClicked.connect(lambda i, _: self.use.isEnabled() and i.data(0, Qt.UserRole) and self.accept())
        self.search.textChanged.connect(self.filter)
        self.places.buttonClicked.connect(lambda b: self.choose(place=b.text()))
        self.whats.buttonClicked.connect(lambda b: self.choose(what=b.text()))
        self.view.clicked.connect(self.zoom)
        self.view.turned.connect(self.turn)
        self.got.connect(self.on_got)
        self.show_sight(self.list.currentItem())

    def fill(self, gun, shop, picked):
        a, groups = self.arsenal, {}
        for i in a.optics(gun):
            kinds = a.parts[i].kinds
            groups.setdefault("Red dots and holographic" if kinds & guns.RED_DOT else "Scopes" if kinds & guns.SCOPE
                              else "Night and thermal", []).append(i)
        current = None
        for title in ("Red dots and holographic", "Scopes", "Night and thermal"):
            if title not in groups:
                continue
            top = QTreeWidgetItem(self.list, [title])
            top.setFlags(Qt.ItemIsEnabled)
            top.setExpanded(True)
            for i in sorted(groups[title], key=lambda i: (not a.cheapest(i, shop), not eftcompare.views(a.name(i)), a.name(i))):
                offer = a.cheapest(i, shop)
                row = QTreeWidgetItem(top, [a.name(i), f"{a.zoom(i):g}×" if a.zoom(i) > 1 else "", f"{offer.price:,}" if offer else "–"])
                row.setData(0, Qt.UserRole, i)
                row.setData(1, Qt.UserRole, offer.text() if offer else "")
                row.setToolTip(0, a.name(i))
                row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
                if not offer:
                    for n in range(3):
                        row.setForeground(n, GRAY)
                if i == picked or current is None and offer:
                    current = row
        if current:
            self.list.setCurrentItem(current)
            self.list.scrollToItem(current)

    def filter(self):
        words = self.search.text().lower().split()
        for n in range(self.list.topLevelItemCount()):
            top = self.list.topLevelItem(n)
            for k in range(top.childCount()):
                top.child(k).setHidden(not all(w in top.child(k).text(0).lower() for w in words))
            top.setHidden(all(top.child(k).isHidden() for k in range(top.childCount())))

    def picked(self):
        row = self.list.currentItem()
        return row.data(0, Qt.UserRole) if row else None

    def show_sight(self, row, _=None):
        i = row.data(0, Qt.UserRole) if row else None
        self.use.setEnabled(bool(i and row.data(1, Qt.UserRole)))
        if not i:
            self.name.setText("" if self.list.topLevelItemCount() else "<b>No separate sight fits on this gun.</b>")
            self.buttons({})
            self.path = ""
            self.view.show_image(None)
            return
        where = row.data(1, Qt.UserRole)
        self.name.setText(f"<span style='font-size: 17px'><b>{row.text(0)}</b></span><br><span style='color:#92907f'>"
                          + (f"{where}, {row.text(2)} ₽" if where else "You cannot buy it yet with your traders and settings") + "</span>")
        self.choose()

    def zoom(self):
        """A click on the picture: in or out, or the next reticle"""
        self.choose(what=self.whole[(self.whole.index(self.which) + 1) % len(self.whole)])

    def turn(self, step):
        """The wheel on the picture: the next sight in the list, or the one before"""
        row = self.list.currentItem()
        move = self.list.itemBelow if step > 0 else self.list.itemAbove
        while row := move(row):
            if row.data(0, Qt.UserRole):
                self.list.setCurrentItem(row)
                return

    def choose(self, place=None, what=None):
        """Shows the picture. The place and the zoom stay the same from sight to sight, to compare them."""
        self.place, self.what = place or self.place, what or self.what
        some = eftcompare.views(self.arsenal.name(self.picked())) if self.picked() else {}
        self.buttons(some)
        if not some:
            self.path = ""
            self.view.show_image(None, "eftcompare.com has no picture of this sight.")
            return
        whats = some[self.at]
        before, self.path = self.path, whats[self.which]
        if self.path in self.kept:
            self.view.show_image(self.kept[self.path])
            return
        # zooming keeps the picture until the other one is there
        self.view.show_image(self.view.image if before in whats.values() else None, "Loading the view through it…")

        def work(path=self.path):
            time.sleep(.15)
            if path != self.path:           # scrolled on: do not ask the site for it
                return
            try:
                image = QImage.fromData(eftcompare.picture(path))
                image = None if image.isNull() else image.scaledToWidth(1920, Qt.SmoothTransformation)
            except Exception:
                image = None
            try:
                self.got.emit(path, image)
            except RuntimeError:            # the dialog is closed
                pass
        threading.Thread(target=work, daemon=True).start()

    def buttons(self, some):
        """One for each place, and for each zoom or reticle"""
        while self.row.count():
            if w := self.row.takeAt(0).widget():
                w.hide()
                w.deleteLater()
        self.at = self.place if self.place in some else "80 m" if "80 m" in some else next(iter(some), "")
        whats = some.get(self.at, {})
        self.whole = list(whats)
        self.which = self.what if self.what in whats else next(iter(whats), "")
        self.view.set_click("" if len(whats) < 2 else "next reticle" if self.which.startswith("Reticle")
                            else "zoom in" if self.which == "Zoomed out" else "zoom out")
        for group, texts, on in ((self.places, some, self.at), (self.whats, whats, self.which)):
            for text in texts:
                if not text:
                    continue
                b = QPushButton(text, checkable=True, autoDefault=False)
                b.setStyleSheet(PICK)
                b.setChecked(text == on)
                group.addButton(b)
                self.row.addWidget(b)
            self.row.addSpacing(18)
        self.row.addStretch()

    def on_got(self, path, image):
        if image:
            self.kept[path] = image
            if len(self.kept) > 12:             # 8 MB each
                self.kept.pop(next(iter(self.kept)))
        if path == self.path:
            self.view.show_image(image, "" if image else "Could not load the picture from eftcompare.com. You can still pick this sight.")
