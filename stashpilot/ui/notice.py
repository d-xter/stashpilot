"""What you see once, the first time you open StashPilot: that it is free."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .theme import font, picture
from .tour import MAIN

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
