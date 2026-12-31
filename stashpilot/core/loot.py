"""Loot routes: where things lie on a map, what that is worth, and the way past as much of it as fits in your time.

tarkov.dev knows the place of every container and loose item, but not how often something lies there. So what a stop is
worth is an estimate: good enough to compare places with each other, no promise of what you find."""
import math
import re
from dataclasses import dataclass, field

from . import planner, prices
from .guide import DETOUR, PACES
from .keys import API_TTL, SAME_MAP, _values
from .planner import distance, SAME_STOP, Stop, _point

# what you can switch on, the most valuable first: key -> (name, the containers that belong to it). The icon is loot_<key>.png
BOXES = {"safe": ("Safes", ("safe", "bank safe")),
         "pc": ("PC blocks", ("pc block",)),
         "weapon": ("Weapon boxes", ("weapon box",)),
         "medical": ("Medical supply crates", ("medical supply crate",)),
         "tech": ("Tech supply crates", ("technical supply crate",)),
         "ration": ("Ration supply crates", ("ration supply crate",)),
         "cache": ("Hidden caches", ("ground cache", "buried barrel cache", "shturman's stash")),
         "cabinet": ("Filing cabinets", ("drawer",)),
         "med": ("Medbags and cases", ("medbag", "medcase")),
         "toolbox": ("Toolboxes", ("toolbox",)),
         "duffle": ("Duffle bags", ("duffle bag",)),
         "suitcase": ("Suitcases", ("plastic suitcase",)),
         "jacket": ("Jackets", ("jacket",)),
         "register": ("Cash registers", ("cash register", "bank cash register")),
         "ammo": ("Ammo boxes", ("wooden ammo box",)),
         "grenade": ("Grenade boxes", ("grenade box",)),
         "crate": ("Wooden crates", ("wooden crate",)),
         "body": ("Bodies", ("dead scav", "scav body", "civilian body", "pmc body", "lab technician body")),
         "other": ("Other containers", ())}
MONEY, NEEDED, DOCS, KEYS, ITEM = "money", "needed", "docs", "keys", "item"
LYING = {MONEY: "Valuable finds", NEEDED: "What I need", DOCS: "Battlepass papers", KEYS: "Keys"}
PLACES = {"locks": "Locked doors", "bosses": "Bosses", "guns": "Mounted guns", "switches": "Switches", "btr": "BTR stops",
          "mines": "Minefields", "snipers": "Snipers"}      # no loot: only on the map
KINDS = {**{key: name for key, (name, _) in BOXES.items()}, **LYING, ITEM: "The item you search", **PLACES}
BEST = ["safe", "pc", "weapon", "medical", "tech", "cache", MONEY]      # what "Best loot" switches on
KIND = {box: key for key, (_, some) in BOXES.items() for box in some}
CALLED = {"Drawer": "Filing cabinet"}       # where the name on tarkov.dev does not say what it looks like
TITLES = {DOCS: "Battlepass", NEEDED: "Needed", ITEM: "Find"}
LOOSE = 0.4             # how often something lies on a loose spot: a guess
COMMON = 20_000         # what is worth more than this is rarer: four times the price lies there half as often
SEARCH = {"loose": 3, "box": 7}         # seconds it takes to look
MOST = 45               # stops in one route
WORTH = 140             # stops that are looked at, the best ones
BULKY = 8000            # an item that is worth less than this for each cell is usually left behind
PLENTY = 60             # places on a map for what you need: the best ones, as something you need can lie nearly everywhere
RARE = 25_000           # a loose spot is "valuable" from here
COUNTS = {ITEM: 90_000, NEEDED: 40_000, DOCS: 30_000}       # what these count for beside containers, in roubles
MARK = "loot:"          # how the id of a loot step begins
# what is in a container on average, in thousands of roubles: an estimate by hand
INSIDE = {"safe": 45, "bank safe": 45, "weapon box": 28, "pc block": 32, "medcase": 24, "medbag": 22, "toolbox": 22,
          "duffle bag": 20, "jacket": 16, "drawer": 9, "cash register": 12, "bank cash register": 14, "wooden crate": 14,
          "wooden ammo box": 14, "grenade box": 12, "technical supply crate": 28, "medical supply crate": 32,
          "ration supply crate": 16, "ground cache": 26, "buried barrel cache": 28, "plastic suitcase": 20,
          "shturman's stash": 120, "dead scav": 14, "scav body": 14, "civilian body": 12, "pmc body": 22,
          "lab technician body": 22}
DOCUMENT = re.compile(r"^(.*(?:document|personnel files).*?) \(Season (\d+)\)$", re.I)


@dataclass
class Spot:
    at: tuple           # (x, y, z)
    items: list         # ids of what may lie here, empty for a container
    box: str = ""       # name of the container
    worth: float = 0    # what may lie here, only for loose things
    keys: bool = False  # mostly keys


@dataclass
class Haul:
    """Loot close together: one stop."""
    at: tuple
    value: float
    seconds: float
    spots: list         # [(Spot, text)]
    kind: str = ""      # what the best of it is, one of KINDS

    @property
    def id(self):
        return MARK + ",".join(f"{v:.0f}" for v in self.at)


@dataclass
class Aim:
    """What you are after."""
    show: tuple = ()                            # some of KINDS
    needs: dict = field(default_factory=dict)   # NEEDED: item -> how much it counts
    papers: tuple = ()                          # DOCS: the kinds of documents
    items: tuple = ()                           # ITEM: ids


class LootBook:
    """Everything that can be found, for one QuestBook (that knows the maps)."""

    def __init__(self, book, market=None):
        self.book, self.mode = book, book.mode
        market = market or prices.Market(book.mode)
        self.worth, self.names, self.shares = {}, {}, {}
        for i in market.items:
            price = max(i.trader_price or 0, i.flea or 0)
            self.worth[i.id] = price if price / max(1, i.w * i.h) >= BULKY else price / 4
            self.names[i.id] = i.name
        keys = {i.id for i in market.items if i.is_key}
        data = prices._load(f"{book.mode}/maps", ttl=API_TTL)
        text = prices._load(f"{book.mode}/maps_en", ttl=API_TTL)
        boxes = {c["id"]: text.get(c["name"], c["normalizedName"].replace("-", " ").capitalize())
                 for c in _values(data["lootContainers"])}
        self.spots = {name: [] for name in book.places}
        self.marks = {name: [] for name in book.places}     # [(place, one of PLACES, text)]
        seen = set()
        for m in _values(data["maps"]):
            name = text.get(m["name"], m["normalizedName"])
            name = SAME_MAP.get(name, name)
            if name not in self.spots:
                continue
            rows = [(l, l.get("items") or [], "") for l in m.get("lootLoose") or []] + [
                (l, [], boxes.get(l["lootContainer"], "Container")) for l in m.get("lootContainers") or []]
            for l, items, box in rows:
                if not l.get("position") or not (items or box):
                    continue
                at = _point(l["position"])
                key = name, box or tuple(items), *(round(v) for v in at)
                if key not in seen:             # day and night have the same places
                    seen.add(key)
                    worth = LOOSE * sum(w * min(1, (COMMON / w) ** 0.5) for i in items if (w := self.worth.get(i))) / len(items) if items else 0
                    self.spots[name].append(Spot(at, items, box, worth, sum(i in keys for i in items) * 2 > len(items)))
            for at, kind, said in self.landmarks(m, data, text):
                if not any(k == kind and s == said and distance(at, a) < 3 for a, k, s in self.marks[name]):
                    self.marks[name].append((at, kind, said))
        # documents: every season has its own, and tarkov.dev does not know the places of the newest ones yet.
        # The wiki names the same maps for each kind in both seasons, so the places of another season are used then.
        self.kinds, self.season, self.old = {}, 0, set()
        for key, name in book.items.items():
            m = DOCUMENT.match(name) if key.endswith(" Name") else None
            if m:
                self.kinds.setdefault(m[1], {})[int(m[2])] = key[:-5]
                self.season = max(self.season, int(m[2]))
        placed = {i for spots in self.spots.values() for s in spots for i in s.items}
        self.papers = {}                        # item id -> kind of document
        for kind, ids in self.kinds.items():
            now = ids.get(self.season)
            if now in placed:
                self.papers[now] = kind
            else:
                older = [i for n, i in sorted(ids.items(), reverse=True) if i in placed][:1]
                self.papers.update((i, kind) for i in older)
                self.old.update([kind] if older else [])
        self.kinds = {k: v for k, v in self.kinds.items() if k in self.papers.values()}

    def landmarks(self, m, data, text):
        """What is on a map besides loot. -> (place, one of PLACES, text)"""
        for l in m.get("locks") or []:
            if l.get("key") and l.get("position"):
                yield _point(l["position"]), "locks", f"Opens with {self.name(l['key'])}" + ", needs power" * bool(l.get("needsPower"))
        for s in m.get("switches") or []:
            if s.get("position"):
                yield _point(s["position"]), "switches", text.get(s["name"], "Switch")
        for g in m.get("stationaryWeapons") or []:
            if g.get("position"):
                yield _point(g["position"]), "guns", text.get(f"{g['stationaryWeapon']} Name") or "Mounted gun"
        for h in m.get("hazards") or []:
            kind = {"minefield": "mines", "sniper": "snipers"}.get(h.get("hazardType"))
            if kind and h.get("position"):
                yield _point(h["position"]), kind, "Minefield" if kind == "mines" else "A sniper shoots at you here"
        for b in m.get("btrStops") or []:
            yield _point(b), "btr", "The BTR stops here"
        for b in m.get("bosses") or []:
            if b["mob"].startswith("boss") and not b["mob"].endswith(("BlackDiv", "Sniper")):
                for zone in b.get("spawnLocations") or []:
                    if zone.get("positions"):       # one mark for a zone, on the place closest to its middle
                        all_ = [_point(p) for p in zone["positions"]]
                        middle = tuple(sum(v) / len(all_) for v in zip(*all_))
                        yield (min(all_, key=lambda p: distance(p, middle)), "bosses",
                               f"{text.get(b['mob'], b['mob'])}: {b['spawnChance'] * zone.get('chance', 1) * 100:.0f}% here")

    def name(self, i):
        return self.names.get(i) or self.book.item(i)

    def counts(self, place, aim):
        """How many places there are of each of KINDS on this map, or on all of them. aim: tells what you need and search"""
        count, papers = dict.fromkeys(KINDS, 0), {i for i, kind in self.papers.items() if kind in aim.papers}
        for name in [place] if place else self.spots:
            least = self.least(name, aim)
            for s in self.spots.get(name, ()):
                if s.box:
                    count[KIND.get(s.box.lower(), "other")] += 1
                else:
                    for kind, on in ((MONEY, s.worth >= RARE), (KEYS, s.keys), (DOCS, not papers.isdisjoint(s.items)),
                                     (NEEDED, self.share(s, aim) >= least), (ITEM, not set(aim.items).isdisjoint(s.items))):
                        count[kind] += on
            for _, kind, _ in self.marks.get(name, ()):
                count[kind] += 1
        return count

    def layer(self, place, aim):
        """What to draw on the map. -> [(place, one of KINDS, text, how much it counts)]"""
        least = self.least(place, aim)
        found = [(s.at, got[1], got[2], got[0]) for s in self.spots.get(place, ()) if (got := self.judge(s, aim, least))]
        return found + [(at, kind, text, 0) for at, kind, text in self.marks.get(place, ()) if kind in aim.show]

    def papers_on(self, place):
        """-> {kind of document: how many places}"""
        out = {}
        for s in self.spots.get(place, ()):
            for kind in {self.papers[i] for i in s.items if i in self.papers}:
                out[kind] = out.get(kind, 0) + 1
        return out

    def where(self, item):
        """-> [(map, how many places)] where this lies loose, the most first"""
        out = [(name, sum(item in s.items for s in spots)) for name, spots in self.spots.items()]
        return sorted((o for o in out if o[1]), key=lambda o: -o[1])

    # ---- what counts
    @staticmethod
    def share(spot, aim):
        """How much of what can lie here is something you need"""
        return sum(aim.needs.get(i, 0) for i in spot.items) / len(spot.items) if spot.items else 0

    def least(self, place, aim):
        """The share that a place on this map needs to be one of the best for what you need"""
        key = place, repr(aim.needs)
        if key not in self.shares:
            some = sorted((v for s in self.spots.get(place, ()) if (v := self.share(s, aim))), reverse=True) if aim.needs else []
            self.shares[key] = some[min(PLENTY, len(some)) - 1] if some else math.inf
        return self.shares[key]

    def judge(self, spot, aim, least):
        """least: see above. -> (how much this spot counts, which of KINDS it is, what to look for), or None"""
        if spot.box:
            kind = KIND.get(spot.box.lower(), "other")
            return (INSIDE.get(spot.box.lower(), 12) * 1000, kind, CALLED.get(spot.box, spot.box)) if kind in aim.show else None
        if ITEM in aim.show and (ids := [i for i in spot.items if i in aim.items]):
            return COUNTS[ITEM] * len(ids) / len(spot.items), ITEM, self.some(ids)
        if NEEDED in aim.show and self.share(spot, aim) >= least:
            ids = [i for i in spot.items if i in aim.needs]
            return COUNTS[NEEDED] * self.share(spot, aim), NEEDED, self.some(sorted(ids, key=lambda i: -aim.needs[i]))
        if DOCS in aim.show and (kinds := [k for k in dict.fromkeys(self.papers.get(i) for i in spot.items) if k in aim.papers]):
            return COUNTS[DOCS] * len(kinds), DOCS, " and ".join(kinds)
        for kind, on in ((KEYS, spot.keys), (MONEY, spot.worth >= RARE)):
            if on and kind in aim.show:
                return max(spot.worth, 2000), kind, self.some(sorted(spot.items, key=lambda i: -self.worth.get(i, 0)))
        return None

    def some(self, ids):
        names = list(dict.fromkeys(self.name(i) for i in ids))
        return " or ".join(names) if len(names) < 3 else f"{names[0]} or {len(names) - 1} others"

    def hauls(self, place, aim, skip=()):
        """The loot of a map, what is close together as one. skip: ids of stops you had. -> [Haul], the best first"""
        here, rows, least = self.book.places[place], [], self.least(place, aim)
        for s in self.spots.get(place, ()):
            got = self.judge(s, aim, least)
            if got:
                rows.append((got[0], s, got[2], got[1]))
        rows.sort(key=lambda r: (-r[0], r[1].at))
        grid, out = {}, []
        for n, (_, s, *_) in enumerate(rows):
            grid.setdefault((s.at[0] // SAME_STOP, s.at[2] // SAME_STOP), []).append(n)
        used = set()
        for n, (_, s, _, kind) in enumerate(rows):
            if n in used:
                continue
            x, z = s.at[0] // SAME_STOP, s.at[2] // SAME_STOP
            near = [k for a in (-1, 0, 1) for b in (-1, 0, 1) for k in grid.get((x + a, z + b), ()) if k not in used
                    and distance(s.at, rows[k][1].at) <= SAME_STOP and here.area(s.at) == here.area(rows[k][1].at)]
            used.update(near)
            parts = [(rows[k][1], rows[k][2]) for k in sorted(near)]
            haul = Haul(s.at, sum(rows[k][0] for k in near), sum(SEARCH["box" if p.box else "loose"] for p, _ in parts), parts, kind)
            if haul.id not in skip:
                out.append(haul)
        return sorted(out, key=lambda h: -h.value)

    @staticmethod
    def text(haul):
        """What to look for at a stop"""
        count = {}
        for _, text in haul.spots:
            count[text] = count.get(text, 0) + 1
        lines = [f"{n}× {t}" if n > 1 else t for t, n in count.items()]
        return ", ".join(lines[:4]) + (f" and {len(lines) - 4} more" if len(lines) > 4 else "") + (
            "" if any(s.box for s, _ in haul.spots) else " may lie here")

    # ---- the route
    def add(self, plan, place, aim, minutes, start=None, pace="Normal", end=None, have=None, transits=True, skip=()):
        """Puts loot in a plan. minutes: time for the whole route when the plan has no stops yet, else the most that it
        may cost extra. The stops of the plan keep their order. Sets plan.loot = (stops, value, minutes)"""
        here, step = self.book.places[place], lambda h: (TITLES.get(h.kind, "Loot"), self.text(h), here.floor(h.at), h.id)
        rate = DETOUR / PACES.get(pace, 2)              # seconds for a metre on the map
        fixed, hauls = [s.spot for s in plan.stops], self.hauls(place, aim, skip)
        found, free = [], []
        for h in hauls:                                 # what lies at a stop you make anyway costs no walking
            at = next((n for n, s in enumerate(fixed) if here.area(s) == here.area(h.at) and distance(s, h.at) <= SAME_STOP), None)
            (free.append(h) if at is None else found.append((at, h)))
        budget = minutes * 60 - sum(h.seconds for _, h in found) * bool(fixed)
        for at, h in found:
            plan.stops[at].tasks.append(step(h))
        free = sorted(free, key=lambda h: -h.value / (h.seconds + 20))[:WORTH]
        exits = self.book.exits(place, end, have, transits) if not (fixed and plan.end) else [plan.end]
        if fixed:
            route = self.between(here, start, fixed, plan.end[1] if plan.end else None, free, budget, rate)
        else:
            route = self.whole(here, start, exits, free, budget, rate)
        stops = iter(plan.stops)
        plan.stops = [next(stops) if h is None else Stop(h.at, [step(h)]) for h in route]
        hauls = [h for h in route if h] + [h for _, h in found]
        if not fixed and plan.stops:
            last = plan.stops[-1].spot
            plan.end = min(exits, key=lambda e: here.metres(last, e[1]), default=None)
        self.book.connect(plan, place, start)
        plan.loot = len(hauls), sum(h.value for h in hauls), (plan.length * rate + sum(h.seconds for h in hauls)) / 60
        return plan

    @staticmethod
    def between(here, start, fixed, end, free, budget, rate):
        """Loot along a route that is there already. -> the stops in order: None for one of the plan, else a Haul"""
        route = [None] * len(fixed)
        line = [start, *fixed, end]
        left = list(free)
        cost = {}

        def extra(h, n):
            """Seconds it costs to go past h between two points of the line"""
            a, b = line[n], line[n + 1]
            if (h.id, a, b) not in cost:
                cost[h.id, a, b] = rate * ((here.metres(a, h.at) if a else 0) + (here.metres(h.at, b) if b else 0)
                                           - (here.metres(a, b) if a and b else 0)) + h.seconds
            return cost[h.id, a, b]
        while left and len(route) < MOST + len(fixed):
            best = None
            for h in left:
                for n in range(len(line) - 1):
                    if line[n] is None and line[n + 1] is None:
                        continue
                    if line[n] is None and start is None and n == 0:
                        continue                # the route begins at the first quest until you say where you spawned
                    c = extra(h, n)
                    if c <= budget and (best is None or h.value / max(c, 1) > best[0]):
                        best = h.value / max(c, 1), h, n, c
            if not best:
                break
            _, h, n, c = best
            left.remove(h)
            line.insert(n + 1, h.at)
            route.insert(n, h)
            budget -= c
        return route

    @staticmethod
    def whole(here, start, exits, free, budget, rate):
        """The best route past loot only, from the start to an exit. -> [Haul]"""
        if not free:
            return []
        n = len(free)
        d = [[rate * here.metres(a.at, b.at) for b in free] for a in free]
        first = [rate * here.metres(start, h.at) if start else 0 for h in free]
        last = [min((rate * here.metres(h.at, e) for _, e in exits), default=0) for h in free]
        step = lambda a, b: (first[b] if a is None else last[a] if b is None else d[a][b]) if a is not None or b is not None else 0
        length = lambda r: sum(step(a, b) for a, b in zip([None, *r], [*r, None])) + sum(free[i].seconds for i in r)
        worth = lambda r: sum(free[i].value for i in r)

        def shorter(r):
            """Turns stretches round and moves stops as long as that saves time."""
            better = True
            while better:
                better = False
                for i in range(len(r)):
                    for j in range(i + 1, len(r)):
                        a, b = r[i - 1] if i else None, r[j + 1] if j + 1 < len(r) else None
                        if step(a, r[j]) + step(r[i], b) < step(a, r[i]) + step(r[j], b) - 1e-6:
                            r[i:j + 1], better = r[i:j + 1][::-1], True
                for i in range(len(r)):
                    rest = r[:i] + r[i + 1:]
                    a, b = r[i - 1] if i else None, r[i + 1] if i + 1 < len(r) else None
                    gain = step(a, r[i]) + step(r[i], b) - (step(a, b) if rest else 0)
                    line = [None, *rest, None]
                    k = min(range(len(line) - 1), key=lambda k: step(line[k], r[i]) + step(r[i], line[k + 1]) - (
                        step(line[k], line[k + 1]) if rest else 0))
                    if step(line[k], r[i]) + step(r[i], line[k + 1]) - (step(line[k], line[k + 1]) if rest else 0) < gain - 1e-6:
                        r, better = rest[:k] + [r[i]] + rest[k:], True
            return r

        def grown(r, power):
            """Adds what gives the most for its time, until nothing fits any more."""
            inside, now = set(r), length(r)
            while len(r) < MOST:
                best = None
                line = [None, *r, None]
                for i in range(n):
                    if i in inside:
                        continue
                    for k in range(len(line) - 1):
                        c = step(line[k], i) + step(i, line[k + 1]) - (step(line[k], line[k + 1]) if r else 0) + free[i].seconds
                        if now + c <= budget:
                            score = free[i].value ** power / max(c, 1)
                            if best is None or score > best[0]:
                                best = score, i, k, c
                if not best:
                    break
                _, i, k, c = best
                r.insert(k, i)
                inside.add(i)
                now += c
            return r

        seeds = [[]] if start else [[i] for i in range(min(n, 12)) if length([i]) <= budget]
        best = []
        for seed in seeds:
            for power in (1, 1.6) if start else (1.3,):
                r = list(seed)
                for _ in range(4):
                    before = len(r)
                    r = shorter(grown(r, power))
                    if len(r) == before:
                        break
                if worth(r) > worth(best) or worth(r) == worth(best) and length(r) < length(best):
                    best = r
        for _ in range(3):                      # leave out the poorest stops and see whether something better fits
            r = sorted(best, key=lambda i: free[i].value)[len(best) // 5 or 1:]
            r = shorter(grown(shorter([i for i in best if i in set(r)]), 1.3))
            if worth(r) <= worth(best) + 1e-6:
                break
            best = r
        return [free[i] for i in best]
