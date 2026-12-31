"""Turns the quests you have into a raid plan: stops, things to bring and a short route.

Quests, places and exits come from json.tarkov.dev, map coordinates from the tarkov.dev site.
"""
import itertools
import json
import math
import random
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

import numpy as np

from . import extracts
from . import prices
from . import terrain
from . import wikiquests
from .keys import API_TTL, SAME_MAP, _values

CONFIG = "https://raw.githubusercontent.com/the-hideout/tarkov-dev/main/src/data/maps.json"
WEEK = 7 * 24 * 3600
WAY = re.compile(r"use the transit from (.+?) to (.+?)(?: \(|$)", re.I)
EQUIPPED = re.compile(r"\bwhile (using|wearing)\b", re.I)       # for quests of which only the text tells it
SAME_SPAWN = 12         # metres: the members of a group start this close together
ANYWHERE = 5            # a quest that allows more maps than this is not about any one of them
SAME_STOP = 12          # metres: things this close together are one stop
SAME_SPOT = 30          # possible places of one item this close together are searched as one
IN_RAID = ("shoot", "findItem", "extract", "useItem", "visit", "mark", "plantItem",
           "plantQuestItem", "findQuestItem")
BELOW = re.compile(r"under|bunker|garage|tunnel|basement|technical|\(-", re.I)     # floors under the ground floor
REACH, AGAIN = 0.8, 0.8    # what counts as nearby, as a part of the size of the route | metres for a metre walked before coming back
LONGER = 1.25               # how much longer a route may get to finish one area before the next
RETRY = 300             # seconds before a drawing that could not be read is tried again
CROSS = 40              # metres that going under the ground costs where the ways in are not known
# The only ways in and out under the ground, (x, y, z) at the surface. A route changes level nowhere else.
# Reserve: surface accesses on re3mr's map of the tunnels; the storage bunker is read off the tarkov.dev picture.
# Factory, Customs, Shoreline, Streets: the stairs and ladders in the tarkov.dev drawings. Ground Zero: the entrances on
# re3mr's map. The Lab, Icebreaker: stairs that are at the same place in the pictures of both floors.
WAYS = {"Reserve": {
    "command bunker": [
        ("White Bishop, west stairs", (-60.6, -6, -38.3)), ("White Bishop, east stairs", (-73.6, -6, -35.1)),
        ("Black Bishop, west stairs", (-128.1, -6, -31.5)), ("Black Bishop, east side", (-172.8, -6, -18.4)),
        ("White King stairs", (-57.6, -6, 27.7)),
        ("Black Pawn, north stairs", (-170.0, -6, 38.9)), ("Black Pawn, south stairs", (-162.5, -6, 68.6)),
        ("White Pawn, west stairs", (-92.8, -6, 88.0)), ("White Pawn, east stairs", (-122.1, -6, 95.3)),
        ("tunnel at the Dome", (-24, 18, 182))],
    "storage bunker": [
        ("ramp at White Knight", (75, -6, -40)), ("stairs near the train station", (121, -6, -88)),
        ("stairs at the K buildings", (38, -6, -69.5))]},
    "Factory": {"Tunnels": [(name, (x, 0, z)) for name, x, z in (
        ("stairs in the Wood Room", -45.1, 42.0), ("stairs next to the Wood Room", -39.8, 40.3),
        ("stairs at the Servers", -24.8, 26.4), ("stairs west of the Med Tent", -20.6, -13.0),
        ("stairs at the Blue Containers", -19.9, 34.4), ("stairs at the Platform", -0.4, 38.1),
        ("stairs behind the Platform", 3.1, 66.6), ("stairs at the Underground Stash", 8.9, -21.9),
        ("South Stairs", 9.0, 40.0), ("Silos pit, west side", 11.2, 20.5), ("Silos pit, east side", 14.0, 11.9),
        ("small stairs east of the Heli Crash", 30.7, -27.2), ("wide stairs at the Heli Crash", 31.9, -22.0),
        ("North Stairs", 35.3, 40.0), ("stairs at the East Halls", 38.2, -33.5),
        ("stairs at the Pumping Station", 38.3, -9.9), ("stairs south of the Boilers", 47.3, 12.3),
        ("stairs at the Forklifts", 66.6, -33.3), ("stairs north of the Boilers", 69.9, 11.8))]},
    "Customs": {
        "zb-1011": [("ZB-1011 bunker entrance", (633.4, 1, -133.6))],
        "zb-1012": [("ZB-1012 bunker entrance", (470.6, 1, -118.3))],
        "zb-013": [("ZB-013 stairs, north side", (197.1, 1, -140.0)), ("ZB-013 stairs, west side", (212.9, 1, -149.8))],
        "old gas": [("stairs at the Old Gas Station", (312.8, 1, -181.8))],
        "switch basement": [("basement stairs, north side", (335.5, 1, -82.7)),
                            ("basement stairs, south side", (342.5, 1, -46.3))]},
    "Shoreline": {
        "admin": [("Admin, east outside stairs", (-266.3, -4, -155.9)), ("Admin, east stairs", (-259.7, -4, -144.2)),
                  ("Admin, main stairs (east)", (-254.1, -4, -137.1)), ("Admin, main stairs (west)", (-250.2, -4, -137.1)),
                  ("Admin, west stairs", (-244.5, -4, -144.2)), ("Admin, west outside stairs", (-238.0, -4, -155.9))],
        "west wing": [("West Wing, stairs in the north part", (-207.3, -4, -99.6)),
                      ("West Wing, east stairs", (-202.6, -4, -84.5)), ("West Wing, west stairs", (-145.6, -4, -87.9))]},
    "Streets of Tarkov": {
        "center parking": [("underpass, southeast stairs", (-13.8, 2, 29.8)), ("underpass, northeast stairs", (-11.4, 2, -5.2)),
                           ("underpass, northwest stairs", (29.3, 2, -16.3)), ("underpass, southwest stairs", (32.0, 2, 26.2))],
        "concordia": [("Concordia parking, far east stairs", (150.5, 3, 366.5)),
                      ("Concordia parking, southeast stairs", (200.4, 3, 396.2)),
                      ("Concordia parking, north stairs", (210.1, 3, 343.0)),
                      ("Concordia parking, southwest stairs", (259.3, 3, 396.2)),
                      ("Concordia parking, west stairs", (262.1, 3, 371.4))]},
    "Ground Zero": {"garage": [
        ("ramp at Emercom", (98, 24, -60)), ("stairs in Skyside", (115, 24, 14.5)), ("ramp at Mira Ave", (153, 24, 65)),
        ("stairs in Empire", (45.5, 24, 154)), ("stairs in Fusion", (111, 24, 174))]},
    "The Lab": {"Technical": [
        ("stairs by the Vestibules", (-267, 0, -390)), ("stairs at the Gym", (-249, 0, -305)),
        ("Main Working Area, stairs on the parking side", (-169.5, 0, -357)),
        ("Main Working Area, stairs on the warehouse side", (-169.5, 0, -329)),
        ("stairs at the Infirmary", (-110, 0, -417)), ("stairs at the Test Room", (-124, 0, -336))]},
    "Icebreaker": {"below deck": [
        ("outside stairs at the stern deckhouse, west", (10.2, 18.2, -54)),
        ("outside stairs at the stern deckhouse, east", (-9.9, 18.2, -54)),
        ("stairs in the stern deckhouse", (0.2, 18.2, -58.6)),
        ("outside stairs amidships, west", (14.7, 18.2, -18.6)), ("outside stairs amidships, east", (-14.4, 18.2, -18.6)),
        ("stairs behind the engine hall", (0, 18.2, -21)), ("stairs in front of the engine hall", (3.3, 18.2, 7.1)),
        ("stairs at the compressor room", (-8.1, 18.2, 16)), ("wide stairs at the Laboratory", (1.3, 18.2, 39.5))]},
}
# parts of a map that are one whole under the ground: you can walk between them down there. "" is not under the ground
TOGETHER = {
    "Reserve": {"command bunkers": "command bunker", "D2": "command bunker", "dome tunnels": "command bunker",
                "storage bunker": "storage bunker", "bunker hermetic door bunkers": "storage bunker",
                "E1 bunkers": "", "bunkers": ""},
    "Ground Zero": {"underpass": "garage"},
    "Icebreaker": {"Storage/Security (-1)": "below deck", "Fuel Pumps (-2)": "below deck", "Engine Room (-3)": "below deck"},
}


def cached(file, url, ttl=WEEK):
    """Bytes of a download that is kept in cache/maps; an old copy is used when offline."""
    f = prices.CACHE / "maps" / file
    if f.exists() and time.time() - f.stat().st_mtime < ttl:
        return f.read_bytes()
    try:
        raw = prices.fetch(url)
    except Exception:
        if f.exists():
            return f.read_bytes()
        raise
    prices.save_atomic(f, raw)
    return raw


def map_configs():
    """-> {map name in lower case with dashes: how tarkov.dev draws it}"""
    return {g["normalizedName"]: m for g in json.loads(cached("maps.json", CONFIG))
            for m in g["maps"] if m.get("projection") == "interactive"}


@dataclass
class Goal:
    id: str
    text: str
    raw: dict


@dataclass
class Quest:
    id: str
    name: str
    trader: str
    level: int
    maps: list          # empty: can be done anywhere
    goals: list
    keys: list          # [(map ids, key ids)]
    link: str = ""      # its page on the wiki
    wiki: bool = False  # not on tarkov.dev: places are mostly unknown
    needs: list = field(default_factory=list)       # [(quest ids of which one is enough, states that count)]
    notes: list = field(default_factory=list)       # other things it needs, as text
    vague: bool = False                             # needs something the app cannot know
    ends: set = field(default_factory=set)          # quests that make this one fail when completed
    faction: str = ""


@dataclass
class Place:
    name: str
    slug: str
    ids: set            # day and night versions are one place
    exits: list = field(default_factory=list)       # [(name, (x, y, z))]
    asks: dict = field(default_factory=dict)        # name of an exit -> Asks
    codes: dict = field(default_factory=dict)       # the game's own exit name -> name
    entry: list = field(default_factory=list)       # keys of which you need one to get in
    same: dict = field(default_factory=dict)        # other name of an exit -> the name in exits
    spawns: list = field(default_factory=list)      # [(x, y, z)] where a PMC can start, one per spot
    layers: list = field(default_factory=list)      # floors, to tell which one a stop is on
    minutes: int = 0                                # length of a raid
    areas: dict = field(default_factory=dict)       # what area() found before
    config: dict = field(default_factory=dict)      # how tarkov.dev draws it
    things: list = field(default_factory=list)      # [(x, z)] where loot lies: a player can get there
    lock: object = field(default_factory=threading.Lock, repr=False)
    ground: object = field(default=None, repr=False)    # Terrain, once it is needed
    tried: float = 0                                # when that failed last

    def terrain(self):
        """What is in the way on this map, or None when that is not known. Slow the first time ever: do not call it from the window"""
        path = self.config.get("svgPath")
        if not path or self.slug in terrain.SKIP:
            return None
        with self.lock:
            if self.ground is None and time.time() - self.tried > RETRY:
                try:
                    self.ground = terrain.Terrain(self.config, cached(self.slug + ".svg", path).decode("utf8"),
                                                  [(x, z) for x, _, z in self.spawns] + self.things)
                except Exception:               # the route goes in straight lines then, as good as it gets
                    self.tried = time.time()
            return self.ground

    def walk(self, a, b):
        """Above the ground. -> metres from a to b, [corners (x, z) that you go around]"""
        ground = self.terrain()
        if not ground:
            return distance(a, b), []
        metres, corners = ground.way((a[0], a[2]), (b[0], b[2]))
        return metres + 2 * abs(a[1] - b[1]), corners

    def floor(self, spot):
        return self.level(spot)[0]

    def area(self, spot):
        """The bunker or floor under the ground that this is in, "" at the surface"""
        if spot not in self.areas:
            floor, box = self.level(spot)
            under = BELOW.search(floor) and spot[1]         # 0: the height is not known
            self.areas[spot] = TOGETHER.get(self.name, {}).get(box or floor, box or floor) if under else ""
        return self.areas[spot]

    def way(self, a, b):
        """-> metres from a to b, the ways in and out you take: [(name, spot, whether you go down)],
        and what you go around: [[(x, z)] between each two of a, those ways and b]"""
        here, there = self.area(a), self.area(b)
        if here == there:
            metres, corners = (distance(a, b), []) if here else self.walk(a, b)
            return metres, [], [corners]
        known, extra, options = WAYS.get(self.name, {}), 0, []
        for area, down in ((here, False), (there, True)):
            if area:
                options.append([(name, spot, down) for name, spot in known.get(area, ())])
                if not options[-1]:
                    options.pop()
                    extra += CROSS
        best = None
        for doors in itertools.product(*options):
            line = [a, *(d[1] for d in doors), b]
            under, m, around = bool(here) and bool(known.get(here)), 0, []
            for n, (p, q) in enumerate(zip(line, line[1:])):
                if n:
                    under = doors[n - 1][2]
                metres, corners = (distance(p, q), []) if under else self.walk(p, q)
                m += metres
                around.append(corners)
            if best is None or m < best[0]:
                best = m, list(doors), around
        return best[0] + extra, best[1], best[2]

    def metres(self, a, b):
        return self.way(a, b)[0]

    def level(self, spot):
        """-> name of the floor, name of the part of it"""
        x, y, z = spot
        outside = any(math.dist((x, z), (at[0], at[2])) < SAME_STOP for _, at in self.exits)
        for layer in self.layers:
            for e in layer.get("extents") or []:
                low, high = e["height"]
                boxes = e.get("bounds")
                if outside and not boxes:       # only a height: that is a hill here, not a floor
                    continue
                if not low <= y < high:
                    continue
                if not boxes:
                    return layer["name"], ""
                for b in boxes:
                    if min(b[0][0], b[1][0]) <= x <= max(b[0][0], b[1][0]) \
                            and min(b[0][1], b[1][1]) <= z <= max(b[0][1], b[1][1]):
                        return layer["name"], b[2] if len(b) > 2 else ""
        return "", ""


@dataclass
class Asks:
    """What an exit asks of you, see extracts.py"""
    rule: extracts.Rule
    bring: list         # [(text, ids of which one is enough)]
    leave: str = ""     # what you may not wear
    kind: int = 0       # one of extracts.FREE and so on
    tag: str = ""       # in short, behind its name on the map

    def text(self):
        """In one sentence or two, "" when you can just walk out"""
        out = []
        if self.bring:
            out.append("Bring " + " and ".join(t for t, _ in self.bring) + ".")
        if self.leave:
            out.append(f"Do not wear {'an' if self.leave[0] in 'aeiou' else 'a'} {self.leave}.")
        return " ".join(out + [self.rule.text] * bool(self.rule.text))


@dataclass
class Stop:
    spot: tuple
    tasks: list         # [(quest, text, floor, goal id)]


@dataclass
class Plan:
    stops: list = field(default_factory=list)
    bring: list = field(default_factory=list)       # [(text, ids of which one is enough, quests)]
    anywhere: list = field(default_factory=list)    # [(quest, text, goal id)]
    hand_in: list = field(default_factory=list)     # [(quest, text)]
    end: tuple | None = None                        # (name, spot)
    wants: list = field(default_factory=list)       # [(quest, map)] that ask for the transit to that map
    needs: dict = field(default_factory=dict)       # what bring is made of
    later: object = None                            # Plan for the map after the transit
    todo: list = field(default_factory=list)        # names of the quests with something to do here
    length: float = 0
    legs: dict = field(default_factory=dict)        # number of a stop -> ways in and out before it. The exit is one more
    around: dict = field(default_factory=dict)      # number of a stop -> what you go around before it, see Place.way
    below: bool = False                             # whether the route begins under the ground
    links: dict = field(default_factory=dict)       # quest name -> wiki page
    asks: Asks | None = None                        # what the exit at the end asks
    loot: tuple | None = None                       # (stops, what they are worth, minutes for the route), see loot.py


def _point(p):
    return p["x"], p["y"], p["z"]


def distance(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2]) + 2 * abs(a[1] - b[1])     # stairs take longer


class QuestBook:
    """All quests and places of one game mode."""

    def __init__(self, mode):
        failed = []
        data, self.text, maps, map_text, traders, trader_text, self.items = (
            prices._load(f"{mode}/{p}", failed=failed, ttl=API_TTL)
            for p in ("tasks", "tasks_en", "maps", "maps_en", "traders", "traders_en", "items_en"))
        self.mode, self.failed = mode, bool(failed)
        try:
            configs = map_configs()
        except Exception:           # only floor names are missing without it
            configs = {}
        self.places, names = {}, {}
        ids = {name: key[:-5] for key, name in reversed(self.items.items()) if key.endswith(" Name")}
        # the night version of a map does not say for whom an exit is: then the day version tells
        whose, called = {}, lambda m: SAME_MAP.get(n := map_text.get(m["name"], m["normalizedName"]), n)
        for m in _values(maps["maps"]):
            for e in m.get("extracts") or []:
                whose.setdefault((called(m), e["name"]), set()).add(e.get("faction"))
        for m in _values(maps["maps"]):
            name = map_text.get(m["name"], m["normalizedName"])
            names[m["id"]] = name = SAME_MAP.get(name, name)
            slug = name.lower().replace(" ", "-")
            place = self.places.setdefault(name, Place(name, slug, set(), layers=(
                configs.get(slug, {}).get("layers") or []), config=configs.get(slug, {})))
            place.things += [(l["position"]["x"], l["position"]["z"]) for kind in ("lootLoose", "lootContainers")
                             for l in m.get(kind) or [] if l.get("position")]
            place.ids.add(m["id"])
            place.minutes = min(place.minutes or 999, m.get("raidDuration") or 999)
            known = {n for n, _ in place.exits}
            # shortest name first: the "UN ..." doubles of an exit are left out
            for e in sorted(m.get("extracts") or [], key=lambda e: len(map_text.get(e["name"], e["name"]))):
                title = map_text.get(e["name"], e["name"])
                if e.get("faction") == "scav" or not e.get("faction") and whose[name, e["name"]] == {"scav", None}:
                    continue
                place.codes[e["name"]] = title
                if e.get("position"):
                    double = next((n for n, s in place.exits if title == n or distance(_point(e["position"]), s) < 5), None)
                    if double is None:
                        place.exits.append((title, _point(e["position"])))
                        place.asks[title] = self.asks(name, title, ids, e.get("transferItem"))
                    elif double != title:
                        place.same[title] = double
            place.entry = place.entry or [k if isinstance(k, str) else k["id"] for k in m.get("accessKeys") or []]
            for s in m.get("spawns") or []:
                if "player" in (s.get("categories") or []) and {"pmc", "all"} & set(s.get("sides") or []):
                    spot = _point(s["position"])
                    if not any(math.dist(spot, o) < SAME_SPAWN for o in place.spawns):
                        place.spawns.append(spot)
            for t in m.get("transits") or []:
                to = next((map_text.get(o["name"]) for o in _values(maps["maps"]) if o["id"] == t.get("map")), None)
                title = f"Transit to {SAME_MAP.get(to, to)}"
                if to and t.get("position") and title not in known:
                    place.exits.append((title, _point(t["position"])))

        for name, place in self.places.items():         # a transit asks what the map behind it takes to get in
            for title in (n for n, _ in place.exits if n.startswith("Transit to ")):
                ask = place.asks[title] = self.asks(name, title, ids)
                entry = self.places[title[11:]].entry if title[11:] in self.places else []
                if entry:
                    ask.bring.insert(0, (self.any_of(entry), entry))
                    ask.tag = ask.tag or "pass needed"

        order = [t["id"] for t in _values(traders)]
        people = {t["id"]: trader_text.get(t["name"], t["normalizedName"].title()) for t in _values(traders)}
        self.quests = []
        for t in _values(data["tasks"]):
            name = re.sub(r"\s*\[PVE ZONE\]", "", self.text.get(t["name"], t["normalizedName"]))
            if t.get("factionName") in ("BEAR", "USEC"):
                name += f" ({t['factionName']})"
            goals = [Goal(o["id"], self.describe(o), o) for o in t.get("objectives") or []]
            at = list(dict.fromkeys(names[m] for m in [t.get("map"), *[
                m for g in goals for m in g.raw.get("maps") or []]] if m in names))
            self.quests.append(Quest(
                t["id"], name, people.get(t["trader"], "?"), t.get("minPlayerLevel") or 0,
                at if len(at) <= ANYWHERE else [], goals,
                [(k.get("map"), k.get("keys") or []) for k in t.get("neededKeys") or []],
                t.get("wikiLink") or "", needs=[([r["task"]], r.get("status") or ["complete"])
                                                for r in t.get("taskRequirements") or []],
                notes=[f"{people.get(r['trader'], '?')} " + (
                    f"loyalty {r['value']}" if r["requirementType"] == "level" else f"reputation {r['value']}")
                    for r in t.get("traderRequirements") or []]
                + ([f"opens after {t['availableDelaySecondsMin'] / 3600:g} h"] if t.get("availableDelaySecondsMin") else []),
                vague=any(r["type"] == "globalVariable" for r in t.get("otherRequirements") or []),
                ends={o["task"] for o in t.get("failConditions") or []
                      if o["type"] == "taskStatus" and "complete" in (o.get("status") or [])},
                faction=t["factionName"] if t.get("factionName") in ("BEAR", "USEC") else ""))
        self.wiki_failed = ""
        try:
            self.add_missing(names)
        except Exception as e:      # the rest of the list is still fine
            self.wiki_failed = str(e) or repr(e)
        rank = {people[i]: n for n, i in enumerate(order)}
        self.quests.sort(key=lambda q: (rank.get(q.trader, 99), q.level, q.name))

    def add_missing(self, names):
        """Current quests that only the wiki knows."""
        known = {wikiquests.norm(q.name) for q in self.quests}
        for mode in set(prices.MODES.values()) - {self.mode}:       # a quest of another mode is not missing
            try:
                known |= {wikiquests.norm(re.sub(r"\s*\[PVE ZONE\]", "", v))
                          for k, v in prices._load(f"{mode}/tasks_en", ttl=API_TTL).items() if k.endswith(" name")}
            except Exception:
                pass
        chains = []
        items = {v.lower(): k[:-5] for k, v in self.items.items() if k.endswith(" Name")}
        for trader, name, area, goals, before, after in wikiquests.missing(
                known, {n: sorted(p.ids) for n, p in self.places.items()},
                {n: p.exits for n, p in self.places.items()}, items):
            at = list(dict.fromkeys([*area, *(names[m] for _, o in goals for m in o["maps"])]))
            self.quests.append(Quest(
                "wiki:" + name, name, trader, 0, at if len(at) <= ANYWHERE else [],
                [Goal(f"wiki:{name}:{text}", text, o) for text, o in goals], [],
                "https://escapefromtarkov.fandom.com/wiki/" + urllib.parse.quote(name.replace(" ", "_")), True))
            chains.append((self.quests[-1], before, after))
        ids = {}
        for q in self.quests:
            ids.setdefault(wikiquests.norm(q.name), []).append(q.id)
        by_id = {q.id: q for q in self.quests}
        for q, before, after in chains:
            for group, accepted in before:
                some = [i for n in group for i in ids.get(wikiquests.norm(n), [])]
                if some:
                    q.needs.append((some, ["active", "complete"] if accepted else ["complete"]))
                else:
                    q.vague = True
            for n in after:
                for i in ids.get(wikiquests.norm(n), []):
                    if not by_id[i].needs:      # tarkov.dev does not know what comes before it
                        by_id[i].needs.append(([q.id], ["complete"]))

    def describe(self, o):
        line = " ".join(self.text.get(o.get("description"), "").split()) or o["type"]
        if (o.get("count") or 1) > 1:
            line += f" (×{o['count']})"
        if (o.get("timeFromHour") or 0) != (o.get("timeUntilHour") or 0) and ":" not in line:
            line += f" ({o['timeFromHour'] or 0}:00–{o['timeUntilHour'] or 0}:00)"
        return line + (" (optional)" if o.get("optional") else "")

    def item(self, key):
        return self.items.get(f"{key} Name") or self.text.get(f"{key} Name") or "unknown item"

    def any_of(self, ids):
        names = list(dict.fromkeys(self.item(i) for i in ids))
        return " or ".join(names[:3]) + (f" (or {len(names) - 3} others)" if len(names) > 3 else "")

    def gear(self, quest, place, finished=()):
        """The weapon or clothes that a quest makes you take along on this map for what is left of it, "" without any"""
        here = self.places[place].ids if place in self.places else set()
        for g in quest.goals:
            o = g.raw
            if g.id in finished or o.get("optional") or o.get("maps") and not here & set(o["maps"]):
                continue
            if o.get("usingWeapon") or o.get("usingWeaponMods"):
                names = list(dict.fromkeys(map(self.item, o.get("usingWeapon") or ())))
                return " or ".join(names) if 0 < len(names) < 3 else "a certain kind of weapon"
            if o.get("wearing"):
                return "wear " + " + ".join(x["name"] for x in o["wearing"][0]) + " or the like" * (len(o["wearing"]) > 1)
            if o.get("type") in ("shoot", "extract") and EQUIPPED.search(g.text):
                return "a certain kind of gear"
        return ""

    def finished_before(self, active, done):
        """Quests that must be finished, because you have one that comes after them."""
        by_id = {q.id: q for q in self.quests}
        past, todo = set(done), [i for i in {*active, *done} if i in by_id]
        while todo:
            for ids, states in by_id[todo.pop()].needs:
                if len(ids) == 1 and "complete" in states and ids[0] in by_id \
                        and ids[0] not in past and ids[0] not in active:
                    past.add(ids[0])
                    todo.append(ids[0])
        return past

    def prepare(self):
        """Reads the ground of all maps, so that no route has to wait for it later. Slow the first time"""
        for place in self.places.values():
            place.terrain()

    # ---- after a raid
    def unlocked(self, completed, active, done, level):
        """What completing these quests does. active: the quests you have, done: known finished ones.
        -> [(quest, sure, note)] that open up, [quests of yours that fail]"""
        by_id = {q.id: q for q in self.quests}
        completed = set(completed)
        have, past = set(active) - completed, set(done) | completed
        todo = [i for i in {*active, *past} if i in by_id]
        while todo:                             # what came before a quest you have must be finished
            for ids, states in by_id[todo.pop()].needs:
                if len(ids) == 1 and "complete" in states and ids[0] in by_id and ids[0] not in past | have:
                    past.add(ids[0])
                    todo.append(ids[0])
        failed = [by_id[i] for i in have if i in by_id and by_id[i].ends & completed]
        have -= {q.id for q in failed}
        sides = {by_id[i].faction for i in have | past if i in by_id} - {""}
        out, fresh = [], set(completed)
        while fresh:
            new = set()
            for q in self.quests:
                if q.id in have | past or q.id in {o[0].id for o in out} or q.ends & past or q in failed:
                    continue
                if not any(fresh & set(ids) for ids, _ in q.needs):
                    continue
                if q.faction and len(sides) == 1 and q.faction not in sides:
                    continue
                open_ = [ids for ids, states in q.needs if not any(
                    i in past and "complete" in states or i in have and "active" in states for i in ids)]
                if any(fresh & set(ids) for ids in open_) and not any(
                        fresh & set(ids) for ids, _ in q.needs if ids not in open_):
                    continue                    # what just happened is not what it waits for
                notes, sure = list(q.notes), True
                if open_:
                    names = list(dict.fromkeys(" or ".join(by_id[i].name for i in ids if i in by_id) for ids in open_))
                    notes.insert(0, "also needs " + ", ".join(names))
                    sure = False
                if q.level > level:
                    notes.insert(0, f"from level {q.level}")
                    sure = False
                if q.faction and len(sides) != 1:
                    notes.insert(0, f"{q.faction} only")
                    sure = False
                if q.vague:
                    notes.append("may need more finished quests first")
                    sure = False
                out.append((q, sure, "; ".join(notes)))
                if sure:
                    new.add(q.id)
            have |= new
            fresh = new                         # some quests open as soon as another is accepted
        return sorted(out, key=lambda o: not o[1]), failed

    # ---- raids over two maps
    def transits(self, place):
        """Maps you can go on to from here without leaving the raid"""
        return list(dict.fromkeys(n[11:] for n, _ in self.places[place].exits
                                  if n.startswith("Transit to ") and n[11:] in self.places))

    def ways(self, place, active, finished=()):
        """Quests that ask for a transit from this map. -> [(quest, map it leads to, goal id)]"""
        return [(q, m[2], g.id) for q in self.quests if q.id in active for g in q.goals
                if g.id not in finished and (m := WAY.search(g.text)) and m[1] == place and m[2] in self.places]

    def add_later(self, plan, later, to):
        """Puts what the map after the transit needs on the same bring list."""
        entry = self.places[to].entry
        if entry and not any(set(entry) & set(ids) for _, ids, _, _ in plan.needs.values()):
            plan.bring.append((self.any_of(entry), entry, [f"getting into {to}"]))
        for key, (text, ids, quests, counts) in later.needs.items():
            old = plan.needs.get(key)
            n = sum(v for g, v in counts.items() if not old or g not in old[3])
            if not old or n:
                plan.bring.append((text + (f" ×{n}" if n > 1 else "") + f" (for {to})", ids, quests))

    def asks(self, place, exit_, ids, pay=None):
        """What an exit asks. ids: {name of an item: id}, pay: what tarkov.dev says that you hand over"""
        r = extracts.rule(place, exit_)
        some = [(i,) if isinstance(i, str) else i for i in r.items]
        bring = [(" or ".join(names), [ids[n] for n in names if n in ids]) for names in some]
        kind, tag = r.kind, r.tag
        if pay:
            n, thing = pay.get("count") or 1, self.item(pay["item"])
            money = thing in ("Roubles", "Euros", "Dollars")
            bring.append((f"about {n:,} {thing.lower() if thing == 'Roubles' else thing}" if money else thing, [] if money else [pay["item"]]))
            kind = max(kind, extracts.BRING)
            tag = tag or ("" if money else "map" if "map" in thing.lower() else "note" if thing.startswith("Note") else "key" if "key" in thing.lower() else thing)
        return Asks(r, bring, r.leave, kind, tag)

    # ---- the plan
    def plan(self, place, active, finished=(), start=None, end=None, have=None, transits=True, route=True):
        """active: ids of the quests you have. finished: ids of goals already done.
        start: (x, y, z) or None. end: name of an exit, or None for the best one.
        have: {name: sure} of the exits that are open to you, or None if not known
        transits: whether the route may end at one. An exit you name yourself always counts.
        route: False when only the things to bring and the quests matter"""
        here, out = self.places[place], Plan()
        nodes, bring, forced = [], {}, []

        def need(kind, ids, quest, text=None, count=0):
            b = bring.setdefault((kind, frozenset(ids), text), [text or self.any_of(ids), ids, [], {}])
            if quest.name not in b[2]:
                b[2].append(quest.name)
            b[3][g.id] = b[3].get(g.id, 0) + count       # g: the goal being looked at

        named = re.compile(rf" (?:on|at|in) (?:the )?{re.escape(place.removeprefix('The '))}(?= \(|$)")
        brief = lambda text: named.sub("", text)        # you know which map you are on

        for q in self.quests:
            if q.id not in active:
                continue
            out.links[q.name] = q.link
            found, open_here = {}, False        # quest item -> nodes where it may lie
            # one raid over several maps: the things for the later maps must come along too
            chain = any("use the transit" in g.text.lower() and "in one raid" in g.text.lower()
                        and g.id not in finished for g in q.goals)
            for g in q.goals:
                o, kind = g.raw, g.raw["type"]
                if g.id in finished:
                    continue
                if chain and o.get("maps") and not here.ids & set(o["maps"]):
                    if kind == "plantItem" and "in one raid" in g.text.lower():
                        need("item", o["items"], q, count=o.get("count") or 1)
                    continue
                if kind == "giveItem":
                    out.hand_in.append((q.name, g.text))
                if q.wiki and not o.get("maps") and q.maps and place not in q.maps:
                    continue                    # belongs to the maps of its quest
                if kind not in IN_RAID and not (kind == "other" and place in q.maps) or o.get("maps") and not here.ids & set(o["maps"]):
                    continue
                if kind == "findItem" and o.get("items") and any(p.raw["type"] == "giveItem" and p.raw.get("items") == o.get("items")
                                              for p in q.goals):
                    continue                    # listed as something to hand in
                open_here = open_here or bool(o.get("maps"))
                for ids in o.get("requiredKeys") or []:
                    need("key", ids if isinstance(ids, list) else [ids], q)
                if kind == "mark" and o.get("markerItem"):
                    need("item", [o["markerItem"]], q, count=o.get("count") or 1)
                if kind == "plantItem":
                    need("item", o["items"], q, count=o.get("count") or 1)
                if kind == "useItem" and o.get("useAny"):
                    need("item", o["useAny"], q, count=o.get("count") or 1)
                if kind == "plantQuestItem" and not any(
                        p.raw.get("questItem") == o["questItem"] and p.raw["type"] == "findQuestItem"
                        and p.id not in finished for p in q.goals):
                    need("quest", [o["questItem"]], q)
                if o.get("usingWeapon"):
                    ids = o["usingWeapon"]
                    need("gear", [], q, self.any_of(ids) if len(set(map(self.item, ids))) <= 3
                         else f"The right weapon for “{g.text}”")
                if o.get("usingWeaponMods"):
                    need("gear", [], q, f"The right attachments for “{g.text}”")
                if o.get("wearing"):
                    sets = [" + ".join(x["name"] for x in s) for s in o["wearing"]]
                    need("gear", [], q, "Wear: " + " or ".join(sets[:3]) + (
                        f" (or {len(sets) - 3} others)" if len(sets) > 3 else ""))

                spots = [_point(z["position"]) for z in o.get("zones") or []
                         if z.get("map") in here.ids and z.get("position")]
                spots = list({tuple(round(v / 3) for v in s): s for s in spots}.values())
                places = [_point(p) for l in o.get("possibleLocations") or []
                          if l["map"] in here.ids for p in l["positions"]]
                way = WAY.search(g.text)
                if way and way[1] == place:
                    out.wants.append((q.name, way[2]))
                    if transits:
                        forced += [e for e in here.exits if e[0] == "Transit to " + way[2]][:1]
                elif kind == "extract" and o.get("exitName"):
                    match = [e for e in here.exits if e[0] == here.codes.get(o["exitName"])] or [
                        e for e in here.exits if e[0] in g.text] or [
                        e for e in here.exits if e[0].startswith("Transit to ")
                        and re.search(r"\bto " + re.escape(e[0][11:]), g.text)]
                    if match and (transits or not match[0][0].startswith("Transit to ")):
                        forced += match[:1]
                if o.get("optional") and (kind == "findItem" or (spots or places) and any(
                        p.id not in finished and not p.raw.get("optional") and (
                            p.raw.get("zones") or p.raw.get("possibleLocations"))
                        and here.ids & set(p.raw.get("maps") or []) for p in q.goals)):
                    continue                    # a hint for another goal: no detour for it
                if places:
                    groups = _clusters(places, here.metres)
                    for n, c in enumerate(groups):
                        found.setdefault(o.get("questItem"), []).append(len(nodes))
                        nodes.append(dict(q=q.name, id=g.id, spots=[c], after=[], text=brief(g.text) + (
                            f" (possible spot {n + 1} of {len(groups)})" if len(groups) > 1 else "")))
                elif spots:
                    nodes.append(dict(q=q.name, id=g.id, text=brief(g.text), spots=spots, after=list(
                        found.get(o.get("questItem"), [])) if kind == "plantQuestItem" else []))
                else:
                    unknown = kind not in ("shoot", "findItem", "extract", "other")
                    out.anywhere.append((q.name, brief(g.text) + (" – exact place not known" if unknown else ""), g.id))
            if open_here:
                for m, ids in q.keys:
                    if ids and m in here.ids and not any(
                            kind == "key" and set(ids) & group for kind, group, _ in bring):
                        need("key", ids, q)

        out.bring = [(text + (f" ×{n}" if (n := sum(counts.values())) > 1 else ""), ids, quests)
                     for text, ids, quests, counts in bring.values()]
        out.needs, out.todo = bring, list(dict.fromkeys([n["q"] for n in nodes] + [q for q, *_ in out.anywhere]))
        if not route:
            return out
        mine = bool(have) and any(e[0] in have for e in here.exits if transits or not e[0].startswith("Transit to "))
        if mine:                                # a transit is not in the list of extracts
            forced = [e for e in forced if e[0] in have or e[0].startswith("Transit to ")]
        exits = self.exits(place, end, have, transits, forced)
        if not nodes and (forced or end or start and mine):
            out.end = min(exits, key=lambda e: here.metres(start, e[1])) if start else exits[0]
            out.length = here.metres(start, out.end[1]) if start else 0
        if nodes:
            route, out.end, out.length = shortest(nodes, start, exits, metres=here.metres, tidy=True)
            for n, spot in route:
                task = nodes[n]["q"], nodes[n]["text"], here.floor(spot), nodes[n]["id"]
                last = out.stops[-1] if out.stops else None
                if last and math.hypot(spot[0] - last.spot[0], spot[2] - last.spot[2]) <= SAME_STOP \
                        and here.area(spot) == here.area(last.spot):
                    last.tasks.append(task)
                else:
                    out.stops.append(Stop(spot, [task]))
        self.connect(out, place, start)
        return out

    def exits(self, place, end, have, transits, forced=()):
        """Where a route may end, see plan(). forced: what a quest asks for. -> [(name, spot)]"""
        here = self.places[place]
        usable = [e for e in here.exits if transits or not e[0].startswith("Transit to ")]
        mine = [e for e in usable if e[0] in have] if have else []
        known = mine or usable
        kind = lambda e: extracts.FREE if have and have.get(e[0]) and here.asks[e[0]].rule.sure else here.asks[e[0]].kind
        easiest = min(map(kind, known), default=0)
        easy = [e for e in known if kind(e) == easiest]
        return [e for e in here.exits if e[0] == end] or list(forced[:1]) or [e for e in easy if mine and have[e[0]]] or easy

    def connect(self, plan, place, start):
        """Works out how to get from stop to stop: length, and the ways in and out of bunkers."""
        here, plan.legs, plan.around, plan.length = self.places[place], {}, {}, 0
        plan.asks = here.asks.get(plan.end[0]) if plan.end else None
        line = [start] + [s.spot for s in plan.stops] + [plan.end and plan.end[1]]
        for n, (a, b) in enumerate(zip(line, line[1:]), 1):
            if a and b:
                metres, doors, plan.around[n] = here.way(a, b)
                plan.length += metres
                if doors:
                    plan.legs[n] = doors
        first = next(filter(None, line), None)
        plan.below = bool(first and here.area(first))


def _clusters(points, metres):
    """Centres of the groups that points close to each other form."""
    groups = []
    for p in points:
        near = [g for g in groups if any(metres(p, o) <= SAME_SPOT for o in g)]
        groups = [g for g in groups if g not in near] + [[p] + [o for g in near for o in g]]
    # the real point nearest to the middle: the middle itself may be on another floor
    return [min(g, key=lambda p: sum(metres(p, o) for o in g)) for g in groups]


def _tidy(best, others, d, started, after):
    """The shortest route leaves a thing behind when fetching it on the way back saves a few metres. In a raid that is
    wrong: you may not live to come back. So a stop costs extra when you were near it, walked away and return.
    after: {spot: the spots that must come before it}. Always as many tries, so that every PC finds the same route."""
    first, n, d = 0 if started else 1, len(best), d.astype(np.float32)
    inner = best[first:-1]
    near = max(60.0, REACH * float(d[np.ix_(inner, inner)].max()))
    close = np.clip(1 - d / near, 0, None)
    upper = np.triu(np.ones((n - 1 - first,) * 2, bool), 1)
    most = float(d[best[:-1], best[1:]].sum()) * LONGER
    pairs = np.array([(a, b) for b, those in after.items() for a in those], int).reshape(-1, 2)

    def costs(routes):
        legs = d[routes[:, :-1], routes[:, 1:]]
        total = legs.sum(axis=1)
        at = np.concatenate((np.zeros((len(routes), 1), np.float32), np.cumsum(legs, axis=1)), axis=1)[:, first:-1]
        r = routes[:, first:-1]
        rows, cols = r[:, :, None], r[:, None, :]
        away = np.clip(at[:, None, :] - at[:, :, None] - d[rows, cols], 0, near)    # walked between them for nothing
        value = total + AGAIN * (close[rows, cols] * away * upper).max(axis=1).sum(axis=1) + 5 * np.clip(total - most, 0, None)
        if len(pairs):
            place = np.zeros((len(routes), d.shape[1]), int)
            np.put_along_axis(place, routes, np.arange(n)[None, :], 1)
            value = value + 1e6 * (place[:, pairs[:, 0]] > place[:, pairs[:, 1]]).any(axis=1)
        return value

    # many routes at once, each changed a little again and again. Worse ones are kept less and less often
    many, steps, dice = 96, 250 + 50 * n, np.random.default_rng(1)
    steps = int(steps * min(1, (30 / n) ** 3))      # a try takes longer with more stops, and nobody waits a minute
    starts = [best, *others[:7]]
    routes = np.array([starts[k % len(starts)] for k in range(many)])
    value = costs(routes)
    k = int(value.argmin())
    found = float(value[k]), routes[k].copy()
    line, row = np.arange(n)[None, :], np.arange(many)
    for step in range(steps):
        size = np.minimum(dice.integers(1, 9, many), n - 2)
        i = 1 + (dice.random(many) * (n - 1 - size)).astype(int)        # a stretch, and where it goes
        to = 1 + (dice.random(many) * (n - 1)).astype(int)
        turn = np.where(dice.random(many) < 0.5, -1, 1)
        part = (line >= i[:, None]) & (line < (i + size)[:, None])
        key = np.where(part, to[:, None] - 0.5 + turn[:, None] * (line - i[:, None]) / 100, line)
        key[:, 0], key[:, -1] = -9, n + 9
        new = routes[row[:, None], np.argsort(key, axis=1, kind="stable")]
        c = costs(new)
        heat = near * 0.25 * (1 - step / steps) ** 2 + 0.01
        keep = c < value - heat * np.log(np.clip(dice.random(many), 1e-9, 1))
        routes[keep], value[keep] = new[keep], c[keep]
        k = int(value.argmin())
        if value[k] < found[0] - 0.01:
            found = float(value[k]), routes[k].copy()
    return [int(i) for i in found[1]]


def shortest(nodes, start, exits, budget=0.8, metres=distance, tidy=False):
    """Order in which to visit all nodes, each at one of its spots, ending at an exit.
    A node comes later than those in its "after" list. tidy: rather walk a little more than leave something behind
    that is nearby and come back for it at the end. -> [(node, spot)], exit, metres"""
    spots = [(n, s) for n, node in enumerate(nodes) for s in node["spots"]]
    own = [[i for i, (m, _) in enumerate(spots) if m == n] for n in range(len(nodes))]
    S, E = len(spots), len(spots) + 1
    d = [[metres(a, b) for _, b in spots] + [0 if start is None else metres(start, a),
         min((metres(a, e) for _, e in exits), default=0)] for _, a in spots]
    d.append([row[S] for row in d] + [0, 0])
    after = [set(n["after"]) for n in nodes]
    linked = any(after)

    def allowed(route):
        seen = set()
        for i in route[1:-1]:
            n = spots[i][0]
            if after[n] - seen:
                return False
            seen.add(n)
        return True

    def cost(route):
        return sum(d[a][b] for a, b in zip(route, route[1:]))

    def greedy(first):
        route, left = [S], set(range(len(nodes)))
        while left:
            free = [n for n in left if not after[n] & left]
            pick = first if first is not None and len(route) == 1 else min(
                (i for n in free for i in own[n]), key=lambda i: d[route[-1]][i])
            route.append(pick)
            left.remove(spots[pick][0])
        return route + [E]

    def improve(r):
        better = True
        while better and time.time() < stop:
            better = False
            for i in range(1, len(r) - 1):          # another spot for the same thing
                k = min(own[spots[r[i]][0]], key=lambda k: d[r[i - 1]][k] + d[k][r[i + 1]])
                if d[r[i - 1]][k] + d[k][r[i + 1]] < d[r[i - 1]][r[i]] + d[r[i]][r[i + 1]] - 1e-6:
                    r[i], better = k, True
            for i in range(1, len(r) - 2):          # walk a stretch the other way round
                for j in range(i + 1, len(r) - 1):
                    if d[r[i - 1]][r[j]] + d[r[i]][r[j + 1]] < d[r[i - 1]][r[i]] + d[r[j]][r[j + 1]] - 1e-6:
                        new = r[:i] + r[i:j + 1][::-1] + r[j + 1:]
                        if not linked or allowed(new):
                            r, better = new, True
            for size in (1, 2, 3):                  # move a stretch elsewhere
                for i in range(1, len(r) - size):
                    part = r[i:i + size]
                    if part[-1] == E:
                        break
                    rest = r[:i] + r[i + size:]
                    gain = d[r[i - 1]][part[0]] + d[part[-1]][r[i + size]] - d[r[i - 1]][r[i + size]]
                    options = []
                    for j in range(len(rest) - 1):
                        a, b = rest[j], rest[j + 1]
                        for p in (part, part[::-1]):
                            extra = d[a][p[0]] + d[p[-1]][b] - d[a][b]
                            if extra < gain - 1e-6:
                                options.append((extra, j, p))
                    for _, j, p in sorted(options):
                        new = rest[:j + 1] + p + rest[j + 1:]
                        if not linked or allowed(new):
                            r, better = new, True
                            break
        return r

    stop = time.time() + (10 if tidy else budget)   # tidy: the number of tries ends it, not the speed of the PC
    firsts = [None] if start is not None else [i for i in range(S) if not after[spots[i][0]]]
    tries = sorted((greedy(f) for f in firsts), key=cost)
    if start is not None:                           # other beginnings, to not get stuck in the first idea
        tries += sorted((greedy(i) for i in range(S) if not after[spots[i][0]]), key=cost)
    best, seen = None, []
    for t in tries:
        t = improve(t)
        seen.append(t)
        if best is None or cost(t) < cost(best) - 1e-6:
            best = t
        if time.time() > stop:
            break
    tries = 25 if tidy else 80
    dice = random.Random(1)                         # always the same route for the same quests
    for _ in range(tries if len(nodes) > 2 else 0):    # shake the best one a little and tidy it again
        if time.time() > stop:
            break
        inner = best[1:-1]
        for _ in range(3):
            inner.insert(dice.randrange(len(inner)), inner.pop(dice.randrange(len(inner))))
        t = [S, *inner, E]
        if not linked or allowed(t):
            t = improve(t)
            if cost(t) < cost(best) - 1e-6:
                best = t
    if tidy and len(nodes) > 2:
        used = {spots[i][0]: i for i in best[1:-1]}         # each thing stays at the spot that was chosen for it
        first = {i: {used[m] for m in after[n]} for n, i in used.items()} if linked else {}
        best = _tidy(best, [r for r in sorted(seen, key=cost) if set(r) == set(best)], np.array(d), start is not None, first)
    route = [spots[i] for i in best[1:-1]]
    end = min(exits, key=lambda e: metres(route[-1][1], e[1]), default=None)
    return route, end, cost(best)
