"""“Help”: what each page is for and how to use it, in a panel over that page."""
from PySide6.QtCore import QPoint, QEvent, Qt, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from .credits import Credits
from .motion import Button, Shy, slide_in, tool
from .theme import deck, font, look

SCAN = "In the game, open your stash and press <b>Win+Shift+S</b> to take a screenshot. Then press <b>Ctrl+V</b> here."
CHECK = "<b>Orange</b> means: look yourself. The item was not read for sure, or its value depends on what is on it."
RAID = ("Press <b>Enter raid</b> when you go in. In the raid, press O twice and then Print Screen, and press "
        "<b>Raid screenshot</b>. It takes your newest Tarkov screenshot of the last 5 minutes by itself "
        "(right-click to choose one). The route starts where you stand and ends at an extract you have.")
# view -> (title, what it is for, how to use it, good to know)
HELP = {
    "home": ("StashPilot", "It tells you what your loot is worth, plans your raids and helps you build your hideout and guns.", [
        "Set your <b>mode</b>, <b>level</b> and <b>edition</b> of the game with the button at the top right. PvP, PvE and Seasonal each keep their own prices and progress.",
        "Pick a section, or one of the tools listed on it.",
        "Paste a stash screenshot anywhere with <b>Ctrl+V</b>, and it opens in Stash.",
        "Press <b>Sync quests</b> to get your quests from the game, and again after you handed some in. Much of the app gets better with them."], [
        "StashPilot is free and open source. If you paid for this software you got scammed.",
        "Every page has this button, with its own explanation.",
        "When there is a new version you get asked once if you want it. After that, <b>Get</b> at the bottom still gets it.",
        "Alt+Home brings you back here."]),
    "trader": ("Sell to traders", "Shows which trader pays the most for each item in your stash.", [
        SCAN, "Every item gets a frame in the colour of its best trader, with the price. The list on the right adds it all up.",
        "<b>What to keep</b> has the settings: how much more the flea must earn before an item is left for it, and more.",
        "There you can also mark the items that your hideout or a quest still takes, so you do not sell them."], [
        CHECK, "On keys, <b>Quest done</b> means that you completed every quest it is for. <b>Quest open</b>: one still needs it.",
        "Click an item in the list to read more about it. Double-click it to always keep it, and again to undo that.",
        "The same items share a row, like ×5. The amounts are then for all of them together, only the flea price is for one.",
        "Prices are for full condition: worn armor, used meds and keys bring less."]),
    "flea": ("Sell on flea", "Shows which items earn more on the flea market than at a trader, with the fee taken off.", [
        SCAN, "Green items are worth the trouble. The number with a + is what you earn on top of the best trader.",
        "Raise the amount under <b>What to keep</b> to only see the bigger wins."], [
        "Prices are from the last check by tarkov.dev, not live. A ⚠ tells when one is old or there are few offers.",
        "On keys, <b>Quest done</b> means that you completed every quest it is for. <b>Quest open</b>: one still needs it.",
        "“Keep for flea” means that your level is too low to sell it there now.", CHECK]),
    "ammo": ("Ammo", "Shows which rounds are worth keeping and which you can sell.", [
        SCAN, "Set the least <b>flesh damage</b> and <b>penetration</b> you want. Everything that reaches it is marked to keep.",
        "<b>and / or</b>: whether ammo must reach both numbers or just one of them.",
        "<b>Keep best flesh ammo</b> also keeps the round that hurts the most in each calibre."], [
        "For buckshot, the damage of all pellets is counted together."]),
    "keys": ("Keys", "Shows what each of your keys opens, and whether it is still of use.", [
        "Take a screenshot of your keys and press <b>Ctrl+V</b>.",
        "Each key gets its map and its use: good loot, a quest, or both. The list tells what is behind the lock.",
        "“Quest done” means that you completed every quest it is for. Click a key to read everything about it below the list."], [
        "To know which quests you completed, the app needs them: press <b>Sync quests</b> at the top.",
        "Some keys look exactly the same. Then all that it could be are listed."]),
    "flips": ("Flea deals", "Lists items that cost less on the flea than a trader pays for them. Buy, sell, keep the difference.", [
        "Set the least profit you want, and how fresh the price must be.",
        "Double-click an item to copy its name, and paste that in the flea search.",
        "Check the offer in the game before you buy."], [
        "These prices are minutes to hours old. Good deals are often gone, but they tend to come back.",
        "Keys, armor and meds are left out: a cheap one is usually worn. You can switch them on."]),
    "hideout": ("Hideout", "Keeps track of everything that your hideout and your quests still need.", [
        "Choose your <b>edition</b> of the game at the top right. The stash that came with it is set for you.",
        "Click the level that each station has now. What it cannot be built without is set along with it.",
        "The list shows all items that are still needed: how many, for what, and whether they must be found in raid.",
        "Scan your stash after that: those items get “Needed for hideout” or “Needed for quest”, as many as you can use."], [
        "Quests count from the moment you synced them, also the ones that come later.",
        "What came with your edition needs no other stations, so you can have a level 4 stash and the rest at level 1.",
        "Untick a station that you do not want to build.",
        "A scan cannot see whether an item was found in raid. The note in the list tells when it has to be.",
        "Quests that take nearly anything, like any food, are in this list but do not mark every item in your stash."]),
    "maps": ("Maps", "Plans a route past the quests you have on a map, and follows the raid with you.", [
        "Press <b>Sync quests</b>, or tick the ones you have in the <b>Quest list</b>. Then open a map.",
        "<b>Route</b> tells what to bring and has the steps in the best order. Under <b>Quests</b> you untick the ones that you are not doing now, or press <b>Select recommended</b> for what you can really get done in one raid.",
        "Click your spawn, or an exit where you want to end. Right-click takes that back.", RAID,
        "Mark each step as done. With <b>Undo</b> or Ctrl+Z you take the last one back. <b>Skip</b> leaves a step out of this raid "
        "only, like kills you do not go for. You can bring it back at the end of the plan.",
        "Press <b>Leave raid</b> after it and choose whether you got out or died. Quests with all steps done are ticked, with handing over what "
        "you found and getting out alive. Add what you did not mark, like kills, and save."], [
        "In a raid with your group everyone gets the same map: the quests that only others have are blue. Everyone presses "
        "<b>Enter raid</b> on the same map, and one raid screenshot is enough for all of you.",
        "The route finishes one area before it goes to the next, even when that is a little longer.",
        "A blue line runs under the ground. The route only changes level at real entrances, and names them.",
        "Above the maps you can also choose a route past <b>loot</b> or <b>Battlepass documents</b>.",
        "<b>Route options</b> adds loot on the way, with a detour as big as you allow. It also plans two maps in one raid, or lets the route end at a transit.",
        "Of the quests that need their own weapon or armor, only one can be on at a time.",
        "The route goes around deep water, minefields and fences on the map. Rocks, hills and closed buildings are not taken into account, so look where you walk."]),
    "guide": ("Quest Guide", "Works out which raids and quests bring you the furthest.", [
        "Press <b>Sync quests</b>. It reads the log files of the game and shows what changed before it saves anything.",
        "Choose what matters to you. Under <b>Plan settings</b>: your pace, how many raids to plan and where to start.",
        "Open a raid from the list to see its route in Maps.",
        "<b>Items and keys</b> lists what to get for your quests."], [
        "It only reads files that the game writes itself. It does not touch the running game."]),
    "group": ("Group", "Shows which quests you and your friends have together. Up to five players.", [
        "One of you makes a group and sends the code to the others.",
        "The list shows who has which quest, how far everyone is and which map suits the group.",
        "One button opens a map with only the quests that you have together.",
        "<b>Kick</b> removes a player for everyone. With the code they can join again, so make a new group to keep somebody out.",
        "“Done for everyone” on a step marks it for your friends too.",
        "In a raid you all see the same steps in the same order, also those of quests that only one of you has. Doing "
        "such a step for a friend does not change your own quests."], [
        "Your name, quests, mode, and the map, spawn and extracts of your raid go through the public relay ntfy.sh, encrypted with the code. "
        "Only give the code to people you play with."]),
    "guns": ("Gun builder", "Finds the best build of a gun with the parts that you can buy now, and builds the guns that quests ask for.", [
        "Press <b>Your traders</b> and click the loyalty level you have at each of them. You do that once.",
        "<b>Best builds</b>: pick a gun, then what counts. <b>Meta</b> is what most experienced players build: low recoil first, "
        "ergonomics to about 50, and parts that are worth their price. Add a "
        "suppressor, a magazine size or a budget if you like.",
        "<b>Quest guns</b>: pick a quest and get the cheapest gun that meets everything it asks for.",
        "Buy the top line first. Below it stand the parts, each under the part it goes on, with who sells it."], [
        "Builds come without a sight. Tick <b>Sight</b> to look through the ones that fit, with the pictures of eftcompare.com, and pick one. "
        "Click the picture to zoom in or out, and scroll on it to see the next sight.",
        "Every gun gets at least a magazine of the normal size, and no parts that only add a point.",
        "Red parts you cannot buy yet. The text tells which trader level or quest is missing.",
        "Parts that a quest unlocks only count when you completed it, so sync your quests.",
        "Without a budget it takes the best, not the cheapest. A budget often gives nearly the same gun for much less.",
        "Ergonomics over 100 do nothing in the game, so it trades them for less recoil."]),
    "loot": ("Loot routes", "Plans a raid around loot instead of quests.", [
        "Choose what you want: the most valuable loot, what your hideout and quests need, one kind of container or one item.",
        "Set how much time the route may take.",
        "Each map shows what it gives in that time. Yellow is the best one. Open a map for the route.",
        "Click your spawn to start there.", RAID], [
        "Tick <b>Do my quests of this map too</b> to do both in one raid.",
        "What a place is worth is an estimate: it is known what can lie there, not how often it does.",
        "Some loot is behind a locked door. The route does not know which."]),
    "docs": ("Battlepass documents", "The quickest round past the places where Battlepass documents lie.", [
        "Untick the documents you do not need any more.",
        "Each map shows how many places you pass in your time. Yellow is the quickest map.",
        "Open a map, click your spawn and follow the steps.", RAID], [
        "The places are fixed, but there is not a document at every place in every raid.",
        "The exact places of season 2 are not published yet. The wiki names the same maps for both seasons, so the places of season 1 "
        "are used until they are. Icebreaker and End of the Line have documents too, but nobody published where.",
        "In Maps, <b>Route options</b> can add these places to the route of your quests."]),
}


class HelpButton(Shy):
    def __init__(self):
        super().__init__("Help", "help", checkable=True)
        self.setObjectName("how")
        self.setToolTip("What this page is for and how to use it (F1)")


class HelpPanel(QFrame):
    """Lies over the right side of the page. Stays until you close it, so that you can try things meanwhile."""
    closed = Signal()
    tour = Signal()

    def __init__(self, parent, top):
        """top: the bar that it hangs under"""
        super().__init__(parent)
        self.top, self.view = top, ""
        look(self, "float")
        self.setStyleSheet("#text {font-size: 14px} #inside {background: transparent}")
        self.title = QLabel(objectName="title")
        self.title.setFont(font(21, QFont.Bold, 1))
        close = tool("close", "Close (Esc)")
        close.clicked.connect(self.closed)
        head = QHBoxLayout()
        head.addWidget(self.title, 1)
        head.addWidget(close)
        self.text = QLabel(objectName="text", wordWrap=True, textFormat=Qt.RichText, alignment=Qt.AlignTop)
        inside = QWidget(objectName="inside")
        box = QVBoxLayout(inside)
        box.setContentsMargins(0, 0, 8, 0)
        box.addWidget(self.text)
        self.area = QScrollArea(widgetResizable=True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setWidget(inside)
        self.play = deck(Button("Play the tutorial"), "start")
        self.play.clicked.connect(self.tour)
        self.sources = deck(Button("Sources and licenses"), "link")
        self.sources.clicked.connect(lambda: Credits(self.window()).exec())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 14, 16)
        lay.addLayout(head)
        lay.addWidget(self.area, 1)
        foot = QHBoxLayout()
        foot.addWidget(self.play)
        foot.addWidget(self.sources)
        foot.addStretch()
        lay.addLayout(foot)
        self.setFixedWidth(470)
        QShortcut(QKeySequence("Esc"), self, self.closed.emit, context=Qt.WidgetWithChildrenShortcut)
        parent.installEventFilter(self)
        self.hide()

    def explain(self, view):
        self.view = view
        title, about, steps, tips = HELP[view]
        self.title.setText(title)
        row = "<tr><td valign=top style='color:#5eb3ff; padding-right: 9px'><b>{}</b></td><td style='padding-bottom: 7px'>{}</td></tr>".format
        self.text.setText(
            f"<p style='font-size:15px; margin-top:0'>{about}</p><p style='color:#5eb3ff'><b>How to use it</b></p><table>"
            + "".join(row(n, s) for n, s in enumerate(steps, 1)) + "</table><p style='color:#5eb3ff'><b>Good to know</b></p><table>"
            + "".join(row("•", t) for t in tips) + "</table>")
        self.play.setVisible(view == "home")
        self.sources.setVisible(view == "home")
        self.area.verticalScrollBar().setValue(0)
        new = self.isHidden()
        self.show()
        self.place()
        self.raise_()
        self.setFocus()
        if new:
            slide_in(self, QPoint(self.width() + 14, 0))

    def place(self):
        room = self.parentWidget().size()
        y = self.top.height() + 8
        need = self.text.heightForWidth(self.width() - 58) + 92 + (40 if self.view == "home" else 0)
        self.setFixedHeight(max(160, min(need, room.height() - y - 14)))
        self.move(room.width() - self.width() - 14, y)

    def eventFilter(self, _, e):
        if e.type() == QEvent.Resize and self.isVisible():
            self.place()
        return False
