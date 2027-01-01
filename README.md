# StashPilot

> **If you paid for this software you got scammed.** StashPilot is free and 100% open source.
> The real one is only at [github.com/d-xter/stashpilot](https://github.com/d-xter/stashpilot).

A Windows desktop helper for Escape from Tarkov. It works from screenshots you paste, public data
and, when you press “Sync quests”, the log files that the game writes. It does not touch the running game.

## What it does

A short tutorial plays the first time. “Help” at the top of every page explains that page, and on
the home screen it can play the tutorial again.

The home screen has three sections: Stash, Map and Build. Paste a stash screenshot anywhere and it opens in Stash.

**Stash**

- **Sell to traders / Sell on flea**: paste a stash screenshot and see what to sell where
- **Ammo** and **Keys**: which rounds to keep, what each key opens, the keys for one map only, and which keys you no longer
  need because their quests are completed
- **Flea deals**: items that cost less on the flea than a trader pays

**Map**

- **Maps**: tick your quests, get a route with things to bring, and follow a raid step by step.
  The route goes around deep water, minefields and fences. Rocks, hills and closed buildings are not taken into account.
  In a raid, press O twice and Print Screen, then click Raid screenshot. It takes your newest Tarkov screenshot
  of the last 5 minutes by itself, or lets you choose one. The route starts where you stand and ends at an extract you have.
  Exits that ask something (no backpack, an ice pick, a key, a flare) are hollow on the map and say what. The route only
  ends at one when you choose it or nothing easier is left, and then what you need is on the list of things to bring.
  Click a transit, or choose one under Route options, to plan two maps in one raid, with one quest list and one list of things to bring.
  Marked a step as done by mistake? Press Undo above the map, or Ctrl+Z. Skip leaves a step out of one raid,
  like kills you do not go for. The route finishes one area before it goes to the next.
  When you leave the raid, quests with all steps done are ready to hand in: handing over what you found and
  getting out alive are ticked for you. Say that you died, and the quest items you found are open again
- **Quest Guide**: plans your next raids, ranks your quests and lists the items and keys to get
- **Group**: up to five players see which quests they have together, how far everyone is and which maps suit
  the group. Boost one or more of them to see only their quests. One makes a group and sends the code to the others. There is no account and no server to run:
  your name, quests, game mode and the map, spawn and extracts of your raid go through the public relay [ntfy.sh](https://ntfy.sh), encrypted
  with the group code. Anyone with the code can read them, so only give it to people you play with.
  “Done for everyone” on a step of the map also marks it for the friends who have that quest.
  Choose a map there and one button opens it in Maps with only the quests you have together.
  In a raid together everyone gets the same map with the same steps, also for quests that only one of you has.
  Mark who died, and they are left out until their next raid. Kick removes a player for everyone; someone who
  still has the code can join again
- **Sync quests** (a button at the top of every page): gets started, completed and failed quests from the game's logs,
  leaves out everything from before a reset, and shows the changes before saving them

**Loot on the map**

- **Switch on what you want to see**: filing cabinets, safes, PC blocks, supply crates, weapon boxes and every other
  kind of container, valuable finds, what your hideout and quests need, Battlepass documents, keys, or one item you
  search. Also locked doors (with the key they take), bosses, minefields, snipers, mounted guns, switches and BTR stops. Your choice is
  the same on every map
- Loot that is close together is one mark with a number. Zoom in, or click it, and it comes apart
- **Route past this loot** takes it into the route of your quests, in the time you give it. **Leave out my quests**
  makes a raid that is only about loot
- **Loot** above the maps shows which map gives the most of what you switched on

Where loot can lie comes from tarkov.dev, which does not know how often it does.

**Build**

- **Gun builder**: click your trader levels once and pick a gun. It finds the meta build (low recoil first,
  ergonomics to about 50, parts worth their price), the lowest recoil, the best ergonomics or a balance, with the parts you can buy now, including what your completed quests
  unlocked. “Quest guns” makes the cheapest gun that meets everything a Gunsmith quest asks for, and marks the
  parts that you cannot buy yet. Tick Sight to look through the sights that fit, with the pictures of
  [eftcompare.com](https://eftcompare.com), and pick one
- **Hideout**: choose your edition of the game with the button at the top right, which sets the stash you started with. Click the
  level of each other station once, and see everything that the rest of your hideout and the
  quests you did not complete still take. A stash scan then marks those items as “Needed for hideout” or
  “Needed for quest”, only as many as you can use

PvP, PvE and Seasonal each have their own prices and quest progress.

## Start

You need 64-bit Windows 10 or 11. Download the zip, unpack it and double-click `Start StashPilot.bat`.
You do not have to install Python: the first start downloads its own copy and everything else into the
folder `.python`, which takes a few minutes. To remove the app, delete its folder.

When StashPilot starts, and every hour while it is open, it asks GitHub whether there is a newer release. If so, you see what is new and choose whether to
download it. It then puts the new files in place and starts again; your settings, quests and group stay. With your own
Python, also run the `pip install` line below after an update. A git copy is never changed: use `git pull`.

With your own Python 3.13:

```
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m stashpilot
```

A screenshot can also be scanned without the window:
`.venv\Scripts\python -m stashpilot.core.scan shot.png --mode PvE`

## Layout

```
stashpilot/
  core/     prices, screenshot scanning, keys, quests, game logs, routes and the raid planner
  ui/       the window (window.py), the home screen with its list of sections (home_page.py) and the pages
  assets/   the sheet with the look of the app, and cut from it: icons/ (white, they get their colour in ui/theme.py) and art/
  paths.py  where settings and downloads are kept
```

Not in git: `settings.json` (settings and quest progress), `cache/` (downloads, safe to delete) and
`local/` (your own screenshots).

## Sources and licenses

StashPilot downloads all of this when it needs it. None of it is in this repository. The app has the same list under
Help on the home screen, and names the maker on every map.

| What | From | License |
| --- | --- | --- |
| Map drawings | Shebuka and others, [tarkov-dev-svg-maps](https://github.com/the-hideout/tarkov-dev-svg-maps) | [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). StashPilot shows one floor at a time and draws names, markers and routes on top |
| Drawings of The Lab, The Labyrinth and Icebreaker | [tarkov.dev](https://tarkov.dev) | none named |
| Prices, quests, items and places | [tarkov.dev](https://tarkov.dev) | none named for the data |
| Key info, and quests that tarkov.dev does not have | text of the [Escape from Tarkov Wiki](https://escapefromtarkov.fandom.com) by its writers | [CC BY-NC-SA](https://www.fandom.com/licensing), shortened |
| Photos of the maps, pictures of items | the game, loaded from the wiki and tarkov.dev | © Battlestate Games |
| Views through sights | [eftcompare.com](https://eftcompare.com) by [/user/Drumsmasher17/](https://www.reddit.com/user/Drumsmasher17/) on Reddit | none named |

Some stairs and entrances were looked up on the maps of [re3mr](https://reemr.se).

CC BY-NC-SA means: name the makers, do not earn money with it, and share changes under the same license.

StashPilot is made by a fan and is not affiliated with or endorsed by Battlestate Games. Escape from Tarkov and everything
from the game are trademarks and copyrights of Battlestate Games and its licensors.

## License

[GNU General Public License v3.0](LICENSE). You may use, change and share StashPilot. Whoever passes it on, changed or
not, must include the source code under this same license. It comes without any warranty. This license is for StashPilot
itself. It does not cover the work of others listed above, which keeps its own license.
