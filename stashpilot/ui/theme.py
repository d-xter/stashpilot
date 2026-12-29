"""Colours, lettering and icons that the whole window shares."""
from functools import cache

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QLabel

from ..paths import ASSETS

GAP = 6                         # between an icon and its text
ICONS = ASSETS / "icons"        # cut from the two icon sheets beside it

GOLD, BONE, DIM = QColor(242, 185, 30), QColor(214, 211, 196), QColor(146, 144, 132)
BACK, EDGE = QColor(18, 19, 18), QColor(62, 63, 58)
RED = QColor(163, 58, 44)

HEADER = """
#header {background: #0c0d0c; border-bottom: 1px solid #3e3f3a}
#header QLabel {color: #92907f}
#header QLabel#name {color: #d6d3c4}
#header QPushButton {background: transparent; color: #92907f; border: 0; border-bottom: 3px solid transparent;
                     border-top: 3px solid transparent; padding: 7px 13px}
#header QPushButton:hover {color: #f0ede0; background: #1d1e1c}
#header QPushButton:focus {color: #f0ede0}
#header QPushButton:checked {color: #ffcf45; border-bottom-color: #f2b91e; background: #1a1a17}
"""


CONTROLS = """
QCheckBox {spacing: 7px}
QCheckBox::indicator, QAbstractItemView::indicator {width: 17px; height: 17px}
QCheckBox::indicator:unchecked, QAbstractItemView::indicator:unchecked {image: url("@/check_off.png")}
QCheckBox::indicator:unchecked:hover, QCheckBox::indicator:unchecked:focus,
QAbstractItemView::indicator:unchecked:hover {image: url("@/check_focus.png")}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {image: url("@/check_on.png")}
QCheckBox::indicator:indeterminate, QAbstractItemView::indicator:indeterminate {image: url("@/check_part.png")}
QComboBox, QSpinBox {background: #161716; color: #e4e1d4; border: 1px solid #55564f; border-radius: 5px;
                     min-height: 24px; padding: 0 4px 0 9px}
QSpinBox {min-height: 16px; padding: 0 0 0 2px}
QComboBox:hover, QSpinBox:hover {border-color: #85867b}
QComboBox:focus, QSpinBox:focus {border-color: #f2b91e}
QComboBox:disabled, QSpinBox:disabled {color: #666}
QComboBox::drop-down {border: 0; width: 24px}
QComboBox::down-arrow, QSpinBox::down-arrow {image: url("@/down.png"); width: 11px; height: 11px}
QSpinBox::up-arrow {image: url("@/up.png"); width: 11px; height: 11px}
QSpinBox::up-button, QSpinBox::down-button {border: 0; background: transparent; width: 20px}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {background: #30312d}
QComboBox QAbstractItemView {background: #1c1d1b; color: #e4e1d4; border: 1px solid #55564f; outline: 0;
                             selection-background-color: #f2b91e; selection-color: black}
""".replace("@", ICONS.as_posix())


@cache
def icon(name):
    return QIcon(str(ICONS / f"{name}.png"))


@cache
def spaced(name, size):
    """The icon with some room on its right, as Qt puts the text right against it."""
    sharp = 3                   # also on screens that enlarge everything
    room = QPixmap((size + GAP) * sharp, size * sharp)
    room.fill(Qt.transparent)
    p = QPainter(room)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawPixmap(0, 0, size * sharp, size * sharp, QPixmap(str(ICONS / f"{name}.png")))     # small ones grow
    p.end()
    return QIcon(room)


def deck(button, name, size=20):
    """Puts an icon on a button or checkbox. -> the same button"""
    button.setIcon(spaced(name, size))
    button.setIconSize(QSize(size + GAP, size))
    return button


def picture(name, size=20, tip=""):
    """An icon by itself, beside the control it belongs to."""
    label = QLabel()
    label.setPixmap(icon(name).pixmap(QSize(size * 2, size)))
    label.setToolTip(tip)
    return label


def font(size, weight=QFont.Normal, spacing=0.0):
    f = QFont("Bahnschrift")
    f.setPixelSize(max(9, round(size)))
    f.setWeight(weight)
    f.setLetterSpacing(QFont.AbsoluteSpacing, spacing)
    return f


def apply(app):
    """Always dark, also when Windows itself is light."""
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    p = app.palette()
    for role, color in ((QPalette.Window, BACK), (QPalette.Base, QColor(26, 27, 25)), (QPalette.WindowText, BONE),
                        (QPalette.Text, BONE), (QPalette.ButtonText, BONE), (QPalette.Accent, GOLD),
                        (QPalette.Highlight, GOLD), (QPalette.HighlightedText, QColor(0, 0, 0))):
        for group in (QPalette.Active, QPalette.Inactive):
            p.setColor(group, role, color)
    app.setPalette(p)
    app.setStyleSheet(CONTROLS)
    app.setWindowIcon(icon("logo"))
