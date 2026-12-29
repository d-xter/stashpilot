"""“Sync quests”: compares your list with the game's own log files and changes only what you agree to."""
import html
import threading
from datetime import datetime

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from ..core import gamelog, prices
from ..core.keys import API_TTL, _values
from .theme import deck

TITLE = "Sync quests"


def day(when):
    return f"{datetime.strptime(when[:10], '%Y-%m-%d'):%d %B %Y}".lstrip("0")


def compare(progress, active, done, synced):
    """What the logs would change. synced: time of the newest event at the last sync, or "".
    -> [(key, title, explanation, quest ids, ticked at first)]"""
    new_character = bool(synced and progress.reset > synced)
    return [(key, title, tip, ids, on) for key, title, tip, ids, on in (
        ("add", "New on your list", "Started in the game, not on your list yet", progress.active - active - done, True),
        ("done", "Completed", "Leave your list, and count as finished", progress.done - done, True),
        ("failed", "Failed", "Leave your list", progress.failed & active, True),
        ("again", "Finished in the app, active in the game", "Come back on your list. Leave this off if you only still have "
         "to hand them in", (progress.active & done) - active, new_character),
        ("old", "Only from before your reset", "Leave your list and your finished quests",
         progress.before & (active | done), new_character)) if ids]


class SyncDialog(QDialog):
    def __init__(self, parent, book, progress, changes):
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.resize(620, 680)
        by_id = {q.id: q for q in book.quests}
        text = f"<b>Your quests from {day(progress.first)} to {day(progress.last)}</b>"
        if progress.reset:
            text += (f"<br>The game started over around {day(progress.reset)}: quests you had completed began again. "
                     "Everything from before that is left out.")
        text += "<br>Nothing changes until you press Apply. Untick what you do not want."
        label = QLabel(text, wordWrap=True)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Quest", "Trader"])
        self.tree.setColumnWidth(0, 420)
        self.tree.header().setStretchLastSection(True)
        for key, title, tip, ids, on in changes:
            group = QTreeWidgetItem(self.tree, [f"{title} ({len(ids)}): {tip[0].lower() + tip[1:]}"])
            group.setFirstColumnSpanned(True)
            group.setFlags(group.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
            group.setForeground(0, QColor(232, 184, 70))
            group.setToolTip(0, tip)
            for q in sorted((by_id[i] for i in ids), key=lambda q: (q.trader, q.name)):
                item = QTreeWidgetItem(group, [q.name, q.trader])
                item.setData(0, Qt.UserRole, (key, q.id))
                item.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
            group.setExpanded(len(ids) <= 25)
        note = QLabel("Steps and kills inside a quest are not in the logs, and quests that only the wiki knows cannot be "
                      "matched. Those stay as you ticked them.", wordWrap=True)
        note.setStyleSheet("color: #999")
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box = QVBoxLayout(self)
        for w in (label, self.tree, note, buttons):
            box.addWidget(w)

    def chosen(self):
        """-> {key: [quest ids]}"""
        out = {}
        for n in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(n)
            for k in range(group.childCount()):
                data = group.child(k).data(0, Qt.UserRole)
                if group.child(k).checkState(0) == Qt.Checked:
                    out.setdefault(data[0], []).append(data[1])
        return out


class SyncButton(QPushButton):
    """The same button for every page that gets better with your quests. panel: the QuestPanel"""

    def __init__(self, panel, text=TITLE):
        super().__init__(text)
        deck(self, "sync")
        self.setToolTip("Gets started and completed quests from the game's own log files.\n"
                        "You see what changes before anything is saved.")
        self.clicked.connect(lambda: panel.syncer.start(self.window()))


class QuestSync(QObject):
    """panel: the QuestPanel whose list is kept up to date"""
    read = Signal(object, object, str)      # QuestBook, Progress, error

    def __init__(self, panel):
        super().__init__(panel)
        self.panel, self.busy, self.parent_widget, self.waiting = panel, False, None, None
        self.read.connect(self.on_read)

    def loaded(self):
        if self.panel.book and self.waiting:
            self.panel.changed.disconnect(self.loaded)
            parent, self.waiting = self.waiting, None
            self.start(parent)

    def start(self, parent):
        cfg, book = self.panel.cfg, self.panel.book
        if self.busy:
            return
        if not book:                    # this page did not need the quests yet: first load them
            if not self.waiting:
                self.waiting = parent
                self.panel.changed.connect(self.loaded)
            self.panel.load(prices.MODES[cfg["mode"]])
            return
        if gamelog.game_running() and QMessageBox.question(
                parent, TITLE, "Tarkov is running.\n\nThis only reads text files that the game already wrote. To be extra "
                "careful you can close the game first.\n\nSync now anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)       # it may have to look on every drive
        try:
            folder = gamelog.logs_folder(cfg["logs_folder"])
        finally:
            QApplication.restoreOverrideCursor()
        if folder is None:
            QMessageBox.information(
                parent, TITLE, "StashPilot could not find Escape from Tarkov by itself.\n\nIn the next window, choose the "
                "folder where the game is installed.\n\nSteam: right-click the game, then Manage > Browse local files.\n"
                "Battlestate launcher: usually C:\\Battlestate Games\\Escape from Tarkov.")
            chosen = QFileDialog.getExistingDirectory(parent, "Choose the folder of Escape from Tarkov")
            if not chosen:
                return
            folder = gamelog.logs_in(chosen)
            if folder is None:
                QMessageBox.information(parent, TITLE, "There are no Tarkov logs in that folder.")
                return
            cfg["logs_folder"] = str(folder)
            self.panel.save()
        self.busy, self.parent_widget = True, parent

        def work():
            try:
                tasks = _values(prices._load(f"{book.mode}/tasks", ttl=API_TTL)["tasks"])
                again = {t["id"] for t in tasks if t.get("restartable")}
                self.read.emit(book, gamelog.progress(gamelog.read(folder, book.mode), {q.id for q in book.quests}, again), "")
            except Exception as e:
                self.read.emit(book, None, str(e) or repr(e))
        threading.Thread(target=work, daemon=True).start()

    def on_read(self, book, progress, error):
        self.busy = False
        panel, parent = self.panel, self.parent_widget
        if book is not panel.book:              # another game mode was chosen meanwhile
            return
        if error:
            QMessageBox.warning(parent, TITLE, "Could not read the logs: " + html.escape(error))
            return
        mode = next((k for k, v in prices.MODES.items() if v == book.mode), book.mode)
        if not progress.last:
            QMessageBox.information(parent, TITLE, f"The logs have no quests for {mode}.")
            return
        synced = panel.cfg["quests_synced"].get(book.mode, "")
        changes = compare(progress, panel.active(), set(panel.saved("quests_done")), synced)
        if not changes:
            panel.cfg["quests_synced"][book.mode] = progress.last
            panel.save()
            QMessageBox.information(parent, TITLE, f"Your {mode} list is up to date.")
            return
        dialog = SyncDialog(parent, book, progress, changes)
        if dialog.exec() == QDialog.Accepted:
            pick = dialog.chosen()
            panel.forget([*pick.get("old", ()), *pick.get("again", ())])
            panel.store(pick.get("done", []), [*pick.get("add", ()), *pick.get("again", ())], pick.get("failed", []))
            panel.cfg["quests_synced"][book.mode] = progress.last
            panel.save()
            panel.fill()
            panel.changed.emit()
        dialog.deleteLater()
