"""Turns the quests you have into a raid plan: stops, things to bring and a short route.

Quests, places and exits come from json.tarkov.dev, map coordinates from the tarkov.dev site.
"""
import json
import math
import random
import re
import time
import urllib.parse
from dataclasses import dataclass, field

from . import prices
from . import wikiquests
from .keys import API_TTL, SAME_MAP, _values

CONFIG = "https://raw.githubusercontent.com/the-hideout/tarkov-dev/main/src/data/maps.json"
WEEK = 7 * 24 * 3600
WAY = re.compile(r"use the transit from (.+?) to (.+?)(?: \(|$)", re.I)
SAME_SPAWN = 12         # metres: the members of a group start this close together
ANYWHERE = 5            # a quest that allows more maps than this is not about any one of them
SAME_STOP = 12          # metres: things this close together are one stop
SAME_SPOT = 30          # possible places of one item this close together are searched as one
IN_RAID = ("shoot", "findItem", "extract", "useItem", "visit", "mark", "plantItem",
           "plantQuestItem", "findQuestItem")
SPECIAL_EXIT = re.compile(r"co-op|flare|v-ex|train|descent|transit", re.I)   # need more than walking there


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
    codes: dict = field(default_factory=dict)       # the game's own exit name -> name
    entry: list = field(default_factory=list)       # keys of which you need one to get in
    same: dict = field(default_factory=dict)        # other name of an exit -> the name in exits
    spawns: list = field(default_factory=list)      # [(x, y, z)] where a PMC can start, one per spot
    layers: list = field(default_factory=list)      # floors, to tell which one a stop is on
    minutes: int = 0                                # length of a raid

    def floor(self, spot):
        x, y, z = spot
        outside = any(math.dist((x, z), (at[0], at[2])) < SAME_STOP for _, at in self.exits)
        for layer in self.layers:
            for e in layer.get("extents") or []:
                low, high = e["height"]
                boxes = e.get("bounds")
                if outside and not boxes:       # only a height: that is a hill here, not a floor
                    continue
                if low <= y < high and (not boxes or any(
                        min(b[0][0], b[1][0]) <= x <= max(b[0][0], b[1][0])
                        and min(b[0][1], b[1][1]) <= z <= max(b[0][1], b[1][1]) for b in boxes)):
                    return layer["name"]
        return ""


@dataclass
class Stop:
    spot: tuple
    tasks: list         # [(quest, text, floor, goal id)]


@dataclass
class Plan:
    stops: list = field(default_factory=list)
    bring: list = field(default_factory=list)       # [(text, ids of which one is enough, quests)]
    anywhere: list = field(default_factory=list)    # [(quest, text)]
    hand_in: list = field(default_factory=list)     # [(quest, text)]
    end: tuple | None = None                        # (name, spot)
    wants: list = field(default_factory=list)       # [(quest, map)] that ask for the transit to that map
    needs: dict = field(default_factory=dict)       # what bring is made of
    later: object = None                            # Plan for the map after the transit
    todo: list = field(default_factory=list)        # names of the quests with something to do here
    length: float = 0
    links: dict = field(default_factory=dict)       # quest name -> wiki page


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
        for m in _values(maps["maps"]):
            name = map_text.get(m["name"], m["normalizedName"])
            names[m["id"]] = name = SAME_MAP.get(name, name)
            slug = name.lower().replace(" ", "-")
            place = self.places.setdefault(name, Place(name, slug, set(), layers=(
                configs.get(slug, {}).get("layers") or [])))
            place.ids.add(m["id"])
            place.minutes = min(place.minutes or 999, m.get("raidDuration") or 999)
            known = {n for n, _ in place.exits}
            # shortest name first: the "UN ..." doubles of an exit are left out
            for e in sorted(m.get("extracts") or [], key=lambda e: len(map_text.get(e["name"], e["name"]))):
                title = map_text.get(e["name"], e["name"])
                if e.get("faction") != "scav":
                    place.codes[e["name"]] = title
                if e.get("faction") != "scav" and e.get("position"):
                    double = next((n for n, s in place.exits if title == n or distance(_point(e["position"]), s) < 5), None)
                    if double is None:
                        place.exits.append((title, _point(e["position"])))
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
                    groups = _clusters(places)
                    for n, c in enumerate(groups):
                        found.setdefault(o.get("questItem"), []).append(len(nodes))
                        nodes.append(dict(q=q.name, id=g.id, spots=[c], after=[], text=g.text + (
                            f" (possible spot {n + 1} of {len(groups)})" if len(groups) > 1 else "")))
                elif spots:
                    nodes.append(dict(q=q.name, id=g.id, text=g.text, spots=spots, after=list(
                        found.get(o.get("questItem"), [])) if kind == "plantQuestItem" else []))
                else:
                    unknown = kind not in ("shoot", "findItem", "extract", "other")
                    out.anywhere.append((q.name, g.text + (" – exact place not known" if unknown else "")))
            if open_here:
                for m, ids in q.keys:
                    if ids and m in here.ids and not any(
                            kind == "key" and set(ids) & group for kind, group, _ in bring):
                        need("key", ids, q)

        out.bring = [(text + (f" ×{n}" if (n := sum(counts.values())) > 1 else ""), ids, quests)
                     for text, ids, quests, counts in bring.values()]
        out.needs, out.todo = bring, list(dict.fromkeys([n["q"] for n in nodes] + [q for q, _ in out.anywhere]))
        if not route:
            return out
        usable = [e for e in here.exits if transits or not e[0].startswith("Transit to ")]
        mine = [e for e in usable if e[0] in have] if have else []
        known = mine or usable
        if mine:                                # a transit is not in the list of extracts
            forced = [e for e in forced if e in mine or e[0].startswith("Transit to ")]
        easy = [e for e in known if not SPECIAL_EXIT.search(e[0])]
        exits = [e for e in here.exits if e[0] == end] or forced[:1] \
            or [e for e in easy if mine and have[e[0]]] or easy or known
        if not nodes and (forced or end or start and mine):
            out.end = min(exits, key=lambda e: distance(start, e[1])) if start else exits[0]
            out.length = distance(start, out.end[1]) if start else 0
        if nodes:
            route, out.end, out.length = shortest(nodes, start, exits)
            for n, spot in route:
                task = nodes[n]["q"], nodes[n]["text"], here.floor(spot), nodes[n]["id"]
                last = out.stops[-1] if out.stops else None
                if last and math.hypot(spot[0] - last.spot[0], spot[2] - last.spot[2]) <= SAME_STOP:
                    last.tasks.append(task)
                else:
                    out.stops.append(Stop(spot, [task]))
        return out


def _clusters(points):
    """Centres of the groups that points close to each other form."""
    groups = []
    for p in points:
        near = [g for g in groups if any(distance(p, o) <= SAME_SPOT for o in g)]
        groups = [g for g in groups if g not in near] + [[p] + [o for g in near for o in g]]
    # the real point nearest to the middle: the middle itself may be on another floor
    return [min(g, key=lambda p: sum(distance(p, o) for o in g)) for g in groups]


def shortest(nodes, start, exits, budget=0.8):
    """Order in which to visit all nodes, each at one of its spots, ending at an exit.
    A node comes later than those in its "after" list. -> [(node, spot)], exit, metres"""
    spots = [(n, s) for n, node in enumerate(nodes) for s in node["spots"]]
    own = [[i for i, (m, _) in enumerate(spots) if m == n] for n in range(len(nodes))]
    S, E = len(spots), len(spots) + 1
    d = [[distance(a, b) for _, b in spots] + [0 if start is None else distance(start, a),
         min((distance(a, e) for _, e in exits), default=0)] for _, a in spots]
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

    stop = time.time() + budget
    firsts = [None] if start is not None else [i for i in range(S) if not after[spots[i][0]]]
    tries = sorted((greedy(f) for f in firsts), key=cost)
    if start is not None:                           # other beginnings, to not get stuck in the first idea
        tries += sorted((greedy(i) for i in range(S) if not after[spots[i][0]]), key=cost)
    best = None
    for t in tries:
        t = improve(t)
        if best is None or cost(t) < cost(best) - 1e-6:
            best = t
        if time.time() > stop:
            break
    dice = random.Random(1)                         # always the same route for the same quests
    for _ in range(80 if len(nodes) > 2 else 0):    # shake the best one a little and tidy it again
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
    route = [spots[i] for i in best[1:-1]]
    end = min(exits, key=lambda e: distance(route[-1][1], e[1]), default=None)
    return route, end, cost(best)
