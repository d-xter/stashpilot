"""Colours, lettering, icons and the look of every control. Nothing else sets colours of its own.

It all comes from "StashPilot UI Asset Set.png" in the assets: blue is what you chose or can click, gold is what matters most.
"""
import re
from functools import cache

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QLinearGradient, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QFrame, QLabel

from ..paths import ASSETS

GAP = 6                         # between an icon and its text
ICONS, ART = ASSETS / "icons", ASSETS / "art"       # cut from the asset set. Most icons are white: they get their colour here
NAMES = {"back": "#0b0d0f", "panel": "#14181c", "surface": "#1e2429", "raised": "#2a3238", "edge": "#3a464e", "edge2": "#53626c",
         "text": "#ebe8e6", "soft": "#a8b2bb", "dim": "#6e7c86", "blue": "#5eb3ff", "gold": "#f5c542", "green": "#70d67a",
         "red": "#e45c5c", "field": "#0f1317", "tint": "#12293a"}       # tint: blue, very dark
BACK, PANEL, SURFACE, RAISED, EDGE, EDGE2, TEXT, SOFT, DIM, BLUE, GOLD, GREEN, RED, FIELD, TINT = map(QColor, NAMES.values())
OWN = {"logo", "priority"}      # icons that keep their own colours


def css(text):
    """Fills in the colours: $blue, $edge …"""
    return re.sub(r"\$(\w+)", lambda m: NAMES[m[1]], text)


CONTROLS = css("""
QMainWindow, QDialog {background: $back}
QAbstractItemView, QHeaderView, QMenu, QStatusBar, QToolTip, QMessageBox QLabel {font-family: Bahnschrift; font-size: 13px}     /* Windows gives these its own */
QToolTip {background: $surface; color: $text; border: 1px solid $edge2; padding: 4px 6px}
QStatusBar {background: $back; color: $soft; border-top: 1px solid $surface}
QStatusBar::item {border: 0}
QStatusBar QLabel {color: $soft}
QSplitter::handle {background: transparent}
QScrollArea {background: transparent; border: 0}

/* most buttons draw themselves (motion.Button) and only take their size from here; the ones of message boxes look like this */
QPushButton {background: $surface; color: $text; border: 1px solid $surface; border-radius: 6px; padding: 5px 11px; min-height: 18px}
QPushButton:hover {background: #303a42; border-color: #303a42}
QPushButton:pressed {background: $panel}
QPushButton:default, QPushButton:focus {border-color: $blue}
QPushButton[look="menu"] {padding-right: 27px}
QPushButton[look="main"] {font-weight: bold; padding: 7px 18px}
QPushButton[look="go"], QPushButton[look="danger"], QPushButton[look="tab"], QPushButton[look="new"] {font-weight: bold}
QPushButton[look="choice"] {font-weight: bold; padding: 8px 15px}
QPushButton[look="part"] {padding: 4px 11px}
QPushButton[look="level"] {padding: 3px 0; min-width: 27px}
QPushButton[look="tool"] {padding: 5px 8px}

QCheckBox {spacing: 7px; background: transparent}
QCheckBox:disabled {color: $dim}
QAbstractItemView::indicator {width: 17px; height: 17px}
QAbstractItemView::indicator:unchecked {image: url("@/check_off.png")}
QCheckBox::indicator:unchecked:hover, QCheckBox::indicator:unchecked:focus,
QAbstractItemView::indicator:unchecked:hover {image: url("@/check_focus.png")}
QAbstractItemView::indicator:checked {image: url("@/check_on.png")}
QAbstractItemView::indicator:indeterminate {image: url("@/check_part.png")}

QComboBox, QSpinBox, QLineEdit {background: $field; color: $text; border: 1px solid $edge; border-radius: 5px;
                                min-height: 26px; padding: 0 4px 0 9px; selection-background-color: $blue; selection-color: $back}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover {border-color: $edge2; background: $panel}
QComboBox {combobox-popup: 0}
QComboBox QAbstractItemView {padding: 4px}
QComboBox QAbstractItemView::item {min-height: 28px; padding: 0 8px; border-radius: 4px}
QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected {background: #235a83; color: $text}
QComboBox:focus, QSpinBox:focus, QLineEdit:focus {border-color: $blue}
QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {color: $edge2; border-color: $surface}
QComboBox QLineEdit {border: 0; padding: 0; min-height: 20px; background: transparent}
QComboBox::drop-down {border: 0; width: 24px}
QComboBox::down-arrow, QSpinBox::down-arrow {image: url("@/down.png"); width: 11px; height: 11px}
QSpinBox::up-arrow {image: url("@/up.png"); width: 11px; height: 11px}
QSpinBox::up-button, QSpinBox::down-button {border: 0; background: transparent; width: 20px}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {background: $raised}
QComboBox QAbstractItemView, QMenu {background: $panel; color: $text; border: 1px solid $edge2; outline: 0;
                                    selection-background-color: #235a83; selection-color: $text}
QMenu {padding: 4px}
QMenu::item {padding: 6px 22px 6px 14px; border-radius: 4px}
QMenu::item:selected {background: #235a83}
QMenu::item:disabled {color: $dim}
QMenu::separator {height: 1px; background: $edge; margin: 4px 8px}

QTreeView, QTableView, QListView, QTextBrowser {background: $field; border: 1px solid $raised; border-radius: 6px; outline: 0;
                                                selection-background-color: #173d59; selection-color: $text}
QTreeView::item, QTableView::item {min-height: 23px}
QTableView {gridline-color: $surface}
QTableView::item {padding: 0 4px}
QTreeView::item:hover {background: $panel}
QTreeView::item:selected, QTableView::item:selected {background: #173d59; color: $text}
QHeaderView {background: $panel; border: 0}
QHeaderView::section {background: $panel; color: $soft; border: 0; border-bottom: 1px solid $edge; padding: 6px 8px}
QHeaderView::section:hover {color: $text}
QHeaderView::up-arrow {image: url("@/up.png"); width: 9px; height: 9px}
QHeaderView::down-arrow {image: url("@/down.png"); width: 9px; height: 9px}
QTableCornerButton::section {background: $panel; border: 0}

QScrollBar:vertical {background: transparent; width: 11px; margin: 0}
QScrollBar:horizontal {background: transparent; height: 11px; margin: 0}
QScrollBar::handle {background: $edge; border-radius: 3px; margin: 2px}
QScrollBar::handle:vertical {min-height: 34px}
QScrollBar::handle:horizontal {min-width: 34px}
QScrollBar::handle:hover {background: $blue}
QScrollBar::add-line, QScrollBar::sub-line {width: 0; height: 0}
QScrollBar::add-page, QScrollBar::sub-page {background: transparent}

QSlider {min-height: 20px}
QSlider::groove:horizontal {height: 5px; border-radius: 2px; background: $raised}
QSlider::sub-page:horizontal {border-radius: 2px; background: $blue}
QSlider::handle:horizontal {width: 15px; height: 15px; margin: -5px 0; border-radius: 7px; background: $text; border: 0}
QSlider::handle:horizontal:hover {background: #ffffff}
QProgressBar {background: $raised; border: 0; border-radius: 4px}
QProgressBar::chunk {background: $blue; border-radius: 4px}

QFrame[look="card"] {background: $panel; border: 1px solid $raised; border-radius: 8px}
QFrame[look="chosen"] {background: $tint; border: 1px solid $blue; border-radius: 8px}
QFrame[look="alert"] {background: #22171a; border: 1px solid $red; border-radius: 8px}
QFrame[look="me"] {background: #1c1b16; border: 1px solid $gold; border-radius: 8px}
QFrame[look="float"] {background: rgba(16, 20, 24, 250); border: 1px solid $blue; border-radius: 10px}
QFrame[look="trough"] {background: $field; border: 1px solid $surface; border-radius: 9px}
QFrame[look="empty"] {background: transparent; border: 1px dashed $edge; border-radius: 8px}
QLabel[look="title"] {color: $text}
QLabel[look="soft"] {color: $soft}
QLabel[look="warn"] {color: $gold}

#header {border: 0}
#header QLabel {color: $soft; background: transparent}
#header QLabel#name {color: $text}
#header QPushButton {padding: 7px 8px}
#header QPushButton[look="menu"] {padding-right: 27px}
""").replace("@", ICONS.as_posix())


def look(widget, kind):
    """Gives a widget one of the looks above. -> the same widget"""
    if widget.property("look") != kind:
        widget.setProperty("look", kind)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
    return widget


@cache
def drawn(name, color=TEXT.name(), room=0):
    """An icon in this colour, with some room on its right"""
    image = QImage(str(ICONS / f"{name}.png")).convertToFormat(QImage.Format_ARGB32_Premultiplied)
    out = QPixmap(image.width() + room, image.height())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.drawImage(0, 0, image)
    if name not in OWN:
        p.setCompositionMode(QPainter.CompositionMode_SourceIn)
        p.fillRect(out.rect(), QColor(color))
    p.end()
    return out


def icon(name, color=TEXT.name()):
    return QIcon(drawn(name, color))


@cache
def spaced(name, size, dark=False):
    """The icon with some room on its right, as Qt puts the text right against it. Blue when its button is chosen."""
    room = round(96 * GAP / size)
    out = QIcon()
    for mode, state, color in ((QIcon.Normal, QIcon.Off, BACK if dark else TEXT), (QIcon.Normal, QIcon.On, BACK if dark else BLUE),
                               (QIcon.Disabled, QIcon.Off, DIM if dark else EDGE2), (QIcon.Disabled, QIcon.On, EDGE2)):
        out.addPixmap(drawn(name, color.name(), room), mode, state)
    return out


def deck(button, name, size=19, dark=False):
    """Puts an icon on a button or checkbox. dark: for a gold button. -> the same button"""
    button.setIcon(spaced(name, size, dark))
    button.setIconSize(QSize(size + GAP, size))
    return button


def picture(name, size=20, tip="", color=SOFT):
    """An icon by itself, beside the control it belongs to."""
    label = QLabel()
    label.setPixmap(icon(name, color.name()).pixmap(QSize(size * 2, size)))
    label.setToolTip(tip)
    return label


@cache
def art(name):
    """One of the larger pictures, empty when there is none of this name"""
    return QPixmap(str(ART / name))


@cache
def emblem(place, width, height, ratio=1.0):
    """The drawing of a map, as large as fits in this. Empty for a map that the set does not have."""
    sign = art(f"map_{place.lower().replace(' ', '-')}.png")
    if not sign.isNull():
        sign = sign.scaled(round(width * ratio), round(height * ratio), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        sign.setDevicePixelRatio(ratio)
    return sign


def font(size, weight=QFont.Normal, spacing=0.0):
    f = QFont("Bahnschrift")
    f.setPixelSize(max(9, round(size)))
    f.setWeight(weight)
    f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def paint_cell(item, color, col=None):
    """Colours a cell of a table, or of this column of a tree row: a soft tint, with the text in the colour itself"""
    back = QColor(*color[:3], 38)
    if col is None:
        item.setBackground(back)
        item.setForeground(QColor(*color))
    else:
        item.setBackground(col, back)
        item.setForeground(col, QColor(*color))


class Header(QFrame):
    """The bar on top. On the home screen it is higher, and shows the skyline."""
    HIGH, LOW = 104, 54

    def __init__(self):
        super().__init__(objectName="header")
        self.home = None

    def set_home(self, home):
        if home != self.home:
            self.home = home
            self.setFixedHeight(self.HIGH if home else self.LOW)
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), BACK)
        if self.home:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            sky = art("skyline.jpg")
            left, wide = 330, max(w - 330, round(sky.width() * h / sky.height()))
            high = round(sky.height() * wide / sky.width())
            p.drawPixmap(QRect(left, (h - high) * 2 // 3, wide, high), sky)
            for a, b, x, much in ((255, 0, left, 150), (0, 235, w - 560, 330)):     # into the dark at both ends
                shade = QLinearGradient(x, 0, x + much, 0)
                for at, alpha in ((0, a), (1, b)):
                    shade.setColorAt(at, QColor(11, 13, 15, alpha))
                p.fillRect(QRect(x, 0, w - x, h), shade)
        p.fillRect(0, h - 1, w, 1, EDGE)


def apply(app):
    """Always dark, also when Windows itself is light."""
    app.setStyle("Fusion")                      # the same on every Windows
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setFont(font(13))
    p = app.palette()
    for role, color in ((QPalette.Window, BACK), (QPalette.Base, FIELD), (QPalette.AlternateBase, PANEL), (QPalette.WindowText, TEXT),
                        (QPalette.Text, TEXT), (QPalette.Button, PANEL), (QPalette.ButtonText, TEXT), (QPalette.Accent, BLUE),
                        (QPalette.Link, BLUE), (QPalette.LinkVisited, BLUE), (QPalette.PlaceholderText, DIM),
                        (QPalette.Highlight, QColor("#173d59")), (QPalette.HighlightedText, TEXT), (QPalette.Mid, EDGE), (QPalette.Dark, BACK)):
        for group in (QPalette.Active, QPalette.Inactive):
            p.setColor(group, role, color)
    app.setPalette(p)
    app.setStyleSheet(CONTROLS)
    app.setWindowIcon(icon("logo"))
