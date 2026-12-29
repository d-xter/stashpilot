"""What you see once, the first time you open StashPilot: that it is free, and the questions about your character."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QButtonGroup, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout)

from ..core.needs import EDITIONS
from ..core.prices import MODES
from .theme import font, picture
from .tour import MAIN

PICK = ("QPushButton {font-weight: bold; padding: 8px 14px; background: #232421; color: #b5b3a4; border: 1px solid #45463f}"
        " QPushButton:hover {border-color: #f2b91e} QPushButton:checked {background: #2b2716; color: #ffcf45; border-color: #f2b91e}")
SOURCE = "https://github.com/d-xter/stashpilot"


class Notice(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("StashPilot is free")
        self.setFixedWidth(520)
        title = QLabel("If you paid for this software you got scammed.", wordWrap=True)
        title.setFont(font(24, QFont.Bold, 0.5))
        title.setStyleSheet("color: #ffcf45")
        text = QLabel("StashPilot is free, and this project is 100% open source: anyone can read, change and share its code."
                      f"<br><br>The real one is only here:<br><a style='color:#ffcf45' href='{SOURCE}'>{SOURCE.removeprefix('https://')}</a>"
                      "<br><br>Did you get it somewhere else? Then download it again from there, so you know that nobody changed it. "
                      "Did you pay for it? Ask for your money back.", wordWrap=True, openExternalLinks=True)
        text.setStyleSheet("font-size: 14px")
        ok = QPushButton("I understand", default=True)
        ok.setStyleSheet(MAIN)
        ok.setCursor(Qt.PointingHandCursor)
        ok.clicked.connect(self.accept)
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(picture("logo", 48), 0, Qt.AlignTop)
        head.addWidget(title, 1)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(16)
        box.addLayout(head)
        box.addWidget(text)
        box.addWidget(ok, 0, Qt.AlignRight)


class Profile(QDialog):
    """Asks once for your mode, level and edition: prices, quests, traders and the hideout all depend on them."""

    def __init__(self, parent, mode, level, edition):
        super().__init__(parent)
        self.setWindowTitle("Your character")
        self.setFixedWidth(560)
        title = QLabel("Tell StashPilot about your character")
        title.setFont(font(24, QFont.Bold, 0.5))
        title.setStyleSheet("color: #ffcf45")
        text = QLabel("Prices, quests, traders and your hideout depend on this. You can always change it at the top right.", wordWrap=True)
        text.setStyleSheet("font-size: 14px")
        self.level = QSpinBox(minimum=1, maximum=79, value=level)
        self.level.setMinimumWidth(90)
        rows = QGridLayout()
        rows.setHorizontalSpacing(14)
        rows.setVerticalSpacing(12)
        self.modes, self.editions = QButtonGroup(self), QButtonGroup(self)
        for n, (name, group, some, on) in enumerate((
                ("Mode", self.modes, {m: m for m in MODES}, mode),
                ("Edition", self.editions, {full: short for short, (full, _) in EDITIONS.items()}, edition))):
            line = QHBoxLayout() if n == 0 else QVBoxLayout()
            line.setSpacing(6)
            for text_, key in some.items():
                b = QPushButton(text_, checkable=True, checked=key == on, autoDefault=False)
                b.setProperty("key", key)
                b.setStyleSheet(PICK)
                b.setCursor(Qt.PointingHandCursor)
                group.addButton(b)
                line.addWidget(b)
            rows.addWidget(QLabel(f"<b>{name}</b>"), n * 2, 0, Qt.AlignTop)
            rows.addLayout(line, n * 2, 1)
        rows.addWidget(QLabel("<b>Level</b>"), 1, 0)
        rows.addWidget(self.level, 1, 1, Qt.AlignLeft)
        rows.setColumnStretch(1, 1)
        ok = QPushButton("Save", default=True)
        ok.setStyleSheet(MAIN)
        ok.setCursor(Qt.PointingHandCursor)
        ok.clicked.connect(self.accept)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(16)
        box.addWidget(title)
        box.addWidget(text)
        box.addLayout(rows)
        box.addWidget(ok, 0, Qt.AlignRight)

    def chosen(self):
        """-> mode, level, edition"""
        return self.modes.checkedButton().property("key"), self.level.value(), self.editions.checkedButton().property("key")
