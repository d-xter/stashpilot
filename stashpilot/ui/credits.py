"""Whose work StashPilot shows, and under which license. The same list is in README.md: change both."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

from .motion import Button
from .theme import font, look

CC = "https://creativecommons.org/licenses/by-nc-sa/4.0/"
DRAWINGS = "https://github.com/the-hideout/tarkov-dev-svg-maps"


def link(url, text):
    return f"<a style='color:#5eb3ff' href='{url}'>{text}</a>"


SOURCES = [
    ("Map drawings", f"By Shebuka and others for {link(DRAWINGS, 'tarkov.dev')}, licensed under {link(CC, 'CC BY-NC-SA 4.0')}: "
                     "name the makers, do not earn money with them, share changes under the same license. "
                     "StashPilot shows one floor at a time and draws its own names, markers and routes on top. The drawings of The Lab, "
                     "The Labyrinth and Icebreaker are by tarkov.dev too, which names no license for them."),
    ("Prices, quests, items and places", f"From {link('https://tarkov.dev', 'tarkov.dev')}, a free project of the community."),
    ("Key info and quests that tarkov.dev does not have", f"Text of the {link('https://escapefromtarkov.fandom.com', 'Escape from Tarkov Wiki')} by its "
                     f"writers, licensed under {link('https://www.fandom.com/licensing', 'CC BY-NC-SA')}, shortened by StashPilot."),
    ("Photos of the maps and pictures of items", "From the game, © Battlestate Games. They are loaded from the wiki and tarkov.dev."),
    ("Views through sights", f"{link('https://eftcompare.com', 'eftcompare.com')} by "
                     f"{link('https://www.reddit.com/user/Drumsmasher17/', '/user/Drumsmasher17/')} on Reddit."),
    ("StashPilot itself", f"{link('https://github.com/d-xter/stashpilot', 'Its code')} is under the "
                     f"{link('https://www.gnu.org/licenses/gpl-3.0.html', 'GNU General Public License v3.0')}. "
                     "That license does not cover the work of others above."),
]
GAME = ("StashPilot is made by a fan and is not affiliated with or endorsed by Battlestate Games. Escape from Tarkov and everything "
        "from the game are trademarks and copyrights of Battlestate Games and its licensors.")


class Credits(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Sources and licenses")
        self.setFixedWidth(620)
        title = QLabel("Sources and licenses")
        title.setFont(font(24, QFont.Bold, 0.5))
        text = QLabel("".join(f"<p style='margin:0 0 11px 0'><b>{name}</b><br>{about}</p>" for name, about in SOURCES)
                      + f"<p style='margin:0; color:#a8b2bb'>{GAME}</p>", wordWrap=True, openExternalLinks=True, textFormat=Qt.RichText)
        text.setStyleSheet("font-size: 14px")
        ok = look(Button("Close", default=True), "main")
        ok.setCursor(Qt.PointingHandCursor)
        ok.clicked.connect(self.accept)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(14)
        box.addWidget(title)
        box.addWidget(text)
        box.addWidget(ok, 0, Qt.AlignRight)
