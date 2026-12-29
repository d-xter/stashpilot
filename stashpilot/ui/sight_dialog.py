"""Pick a sight for a gun by looking through it, with the pictures of eftcompare.com."""
import threading

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (QButtonGroup, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core import eftcompare, guns
from .flips_page import GRAY
from .group_page import MAIN
from .theme import icon

PICK = ("QPushButton {font-weight: bold; padding: 6px 14px; background: #232421; color: #b5b3a4; border: 1px solid #45463f}"
        " QPushButton:hover {border-color: #f2b91e} QPushButton:checked {background: #2b2716; color: #ffcf45; border-color: #f2b91e}")


class View(QWidget):
    """The picture, as large as fits, or a text."""

    def __init__(self):
        super().__init__()
        self.image, self.text = None, ""
        self.setMinimumSize(480, 270)

    def sizeHint(self):
        return QSize(860, 484)

    def show_image(self, image, text=""):
        self.image, self.text = image, text
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(17, 18, 17))
        if self.image:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
            p.drawImage(QRect((self.width() - size.width()) // 2, (self.height() - size.height()) // 2, size.width(), size.height()), self.image)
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
        self.credit = QLabel(f"Pictures: <a style='color:#8fb4d8' href='{eftcompare.SITE}'>eftcompare.com</a>, made by a player. "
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
        self.path = whats[self.which]
        if self.path in self.kept:
            self.view.show_image(self.kept[self.path])
            return
        self.view.show_image(None, "Loading the view through it…")

        def work(path=self.path):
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
        self.which = self.what if self.what in whats else next(iter(whats), "")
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
