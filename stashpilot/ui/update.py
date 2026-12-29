"""Tells when there is a newer release on GitHub, and gets it when you want it."""
import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from .. import VERSION
from ..core import update
from .theme import deck, font, picture
from .tour import MAIN


class UpdateDialog(QDialog):
    """What is new, and whether you want it. Accepted: it is in place, and StashPilot has to start again."""
    at = Signal(int)                # bytes so far
    done = Signal(str)              # error

    def __init__(self, parent, release):
        super().__init__(parent)
        self.release, self.stop, self.busy, self.by_hand = release, False, False, update.by_hand()
        self.setWindowTitle("New version")
        self.setMinimumWidth(560)
        title = QLabel(f"StashPilot {release.version} is out")
        title.setFont(font(24, QFont.Bold, 0.5))
        title.setStyleSheet("color: #ffcf45")
        have = QLabel(f"You have {VERSION}. " + (
            "This folder is a git copy, so StashPilot does not change it: get the new version with git." if self.by_hand else
            "Do you want to download the new one? StashPilot puts it in place and starts again. "
            "Your settings, quests and group stay."), wordWrap=True)
        have.setStyleSheet("font-size: 14px")
        notes = QTextBrowser(openExternalLinks=True)
        notes.setMarkdown(release.notes or "No description.")
        notes.setMinimumHeight(240)
        self.say = QLabel(wordWrap=True, openExternalLinks=True)
        self.say.hide()
        self.no = QPushButton("Not now", autoDefault=False)
        self.no.clicked.connect(self.reject)
        self.yes = QPushButton("Open the download page" if self.by_hand else "Download and restart", default=True)
        self.yes.setStyleSheet(MAIN + " QPushButton:disabled {background: #6b5a24}")
        self.yes.clicked.connect(self.start)
        for b in (self.no, self.yes):
            b.setCursor(Qt.PointingHandCursor)
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(picture("logo", 48))
        head.addWidget(title, 1)
        foot = QHBoxLayout()
        foot.addWidget(self.say, 1)
        foot.addStretch()
        foot.addWidget(self.no)
        foot.addWidget(self.yes)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(14)
        box.addLayout(head)
        box.addWidget(have)
        box.addWidget(notes, 1)
        box.addLayout(foot)
        self.at.connect(lambda n: self.busy and self.tell(f"Downloading… {n / 1e6:.1f} MB"))
        self.done.connect(self.on_done)

    def tell(self, text):
        self.say.setText(text)
        self.say.show()

    def start(self):
        if self.by_hand:
            QDesktopServices.openUrl(QUrl(self.release.page))
            self.reject()
            return
        self.stop, self.busy = False, True
        self.yes.setEnabled(False)
        self.no.setText("Cancel")
        self.tell("Downloading…")

        def step(n):
            if self.stop:
                raise InterruptedError
            self.at.emit(n)

        def work():
            error = ""
            try:
                files = update.download(self.release, step)
                step(0)                     # the last moment to cancel
                update.install(files)
            except (InterruptedError, RuntimeError):        # cancelled, or the window is gone
                return
            except Exception as e:
                error = str(e) or repr(e)
            try:
                self.done.emit(error)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def on_done(self, error):
        self.busy = False
        if not error:
            self.accept()
            return
        self.yes.setEnabled(True)
        self.yes.setText("Try again")
        self.no.setText("Not now")
        self.tell(f"That did not work, and nothing was changed. You can also <a style='color:#ffcf45' "
                  f"href='{self.release.page}'>download it yourself</a>.")
        self.say.setToolTip(error)

    def reject(self):
        self.stop = True
        super().reject()


class Updates(QObject):
    """Looks once for each start. A new version is asked about once, after that only the button is there."""
    found = Signal(object)

    def __init__(self, window, cfg, save, restart):
        super().__init__(window)
        self.window, self.cfg, self.save, self.restart, self.release = window, cfg, save, restart, None
        self.button = deck(QPushButton(), "sync")
        self.button.setStyleSheet("QPushButton {color: #ffcf45; font-weight: bold}")
        self.button.clicked.connect(self.ask)
        self.button.hide()
        self.found.connect(self.on_found)

    def look(self):
        def work():
            try:
                release = update.newer()
                if release:
                    self.found.emit(release)
            except Exception:               # no internet, or GitHub is busy: the next start tries again
                pass
        threading.Thread(target=work, daemon=True).start()

    def on_found(self, release):
        self.release = release
        self.button.setText(f"Get {release.version}")
        self.button.setToolTip(f"StashPilot {release.version} is out. Click to see what is new.")
        self.button.show()
        if self.cfg["update_asked"] != release.tag and not self.window.tour.isVisible() and not QApplication.activeModalWidget():
            self.ask()

    def ask(self):
        self.cfg["update_asked"] = self.release.tag
        self.save()
        dialog = UpdateDialog(self.window, self.release)
        if dialog.exec() == UpdateDialog.Accepted:
            self.restart()
        dialog.deleteLater()
