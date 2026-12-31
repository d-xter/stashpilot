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

MONEY, NEEDED, DOCS, ITEM, BOX = "money", "needed", "docs", "item", "box"
LOOSE = 0.4             # how often something lies on a loose spot: a guess
COMMON = 20_000         # what is worth more than this is rarer: four times the price lies there half as often
SEARCH = {"loose": 3, "box": 7}         # seconds it takes to look
MOST = 45               # stops in one route
WORTH = 140             # stops that are looked at, the best ones
BULKY = 8000            # an item that is worth less than this for each cell is usually left behind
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


@dataclass
class Haul:
    """Loot close together: one stop."""
    at: tuple
    value: float
    seconds: float
    spots: list         # [(Spot, text)]

    @property
    def id(self):
        return MARK + ",".join(f"{v:.0f}" for v in self.at)


@dataclass
class Aim:
    """What you are after."""
    what: str = MONEY
    ids: dict = field(default_factory=dict)     # NEEDED and ITEM: item -> how much it counts, DOCS: kind -> 1
    box: str = ""                               # BOX: name of the container


class LootBook:
    """Everything that can be found, for one QuestBook (that knows the maps)."""

    def __init__(self, book, market=None):
        self.book, self.mode = book, book.mode
        market = market or prices.Market(book.mode)
        self.worth, self.names = {}, {}
        for i in market.items:
            price = max(i.trader_price or 0, i.flea or 0)
            self.worth[i.id] = price if price / max(1, i.w * i.h) >= BULKY else price / 4
            self.names[i.id] = i.name
        data = prices._load(f"{book.mode}/maps", ttl=API_TTL)
        text = prices._load(f"{book.mode}/maps_en", ttl=API_TTL)
        boxes = {c["id"]: text.get(c["name"], c["normalizedName"].replace("-", " ").capitalize())
                 for c in _values(data["lootContainers"])}
        self.spots = {name: [] for name in book.places}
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
                    self.spots[name].append(Spot(at, items, box))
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

    def name(self, i):
        return self.names.get(i) or self.book.item(i)

    def boxes(self, place):
        """Kinds of containers on a map, the most first. -> [(name, how many)]"""
        count = {}
        for s in self.spots.get(place, ()):
            if s.box:
                count[s.box] = count.get(s.box, 0) + 1
        return sorted(count.items(), key=lambda c: -c[1])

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
    def judge(self, spot, aim):
        """-> (how much this spot counts, what to look for), or None. Roubles for MONEY, else chances"""
        if aim.what == BOX:
            return (1, spot.box) if spot.box == aim.box else None
        if spot.box:
            value = INSIDE.get(spot.box.lower(), 12) * 1000
            return (value, spot.box) if aim.what == MONEY else None
        if aim.what == MONEY:
            value = LOOSE * sum(w * min(1, (COMMON / w) ** 0.5) for i in spot.items if (w := self.worth.get(i))) / len(spot.items)
            best = sorted(spot.items, key=lambda i: -self.worth.get(i, 0))
            return (value, self.some(best)) if value >= 2000 else None
        if aim.what == DOCS:
            kinds = [k for k in dict.fromkeys(self.papers.get(i) for i in spot.items) if k in aim.ids]
            return (len(kinds), " and ".join(kinds)) if kinds else None
        ids = [i for i in spot.items if i in aim.ids]
        if not ids:
            return None
        return sum(aim.ids[i] for i in ids) / len(spot.items), self.some(sorted(ids, key=lambda i: -aim.ids[i]))

    def some(self, ids):
        names = list(dict.fromkeys(self.name(i) for i in ids))
        return names[0] if len(names) == 1 else " or ".join(names[:2]) + (
            f" (or {len(names) - 2} other{'s' * (len(names) > 3)})" if len(names) > 2 else "")

    def hauls(self, place, aim, skip=()):
        """The loot of a map, what is close together as one. skip: ids of stops you had. -> [Haul], the best first"""
        here, rows = self.book.places[place], []
        for s in self.spots.get(place, ()):
            got = self.judge(s, aim)
            if got:
                rows.append((got[0], s, got[1]))
        rows.sort(key=lambda r: (-r[0], r[1].at))
        grid, out = {}, []
        for n, (_, s, _) in enumerate(rows):
            grid.setdefault((s.at[0] // SAME_STOP, s.at[2] // SAME_STOP), []).append(n)
        used = set()
        for n, (value, s, text) in enumerate(rows):
            if n in used:
                continue
            x, z = s.at[0] // SAME_STOP, s.at[2] // SAME_STOP
            near = [k for a in (-1, 0, 1) for b in (-1, 0, 1) for k in grid.get((x + a, z + b), ()) if k not in used
                    and distance(s.at, rows[k][1].at) <= SAME_STOP and here.area(s.at) == here.area(rows[k][1].at)]
            used.update(near)
            parts = [(rows[k][1], rows[k][2]) for k in sorted(near)]
            haul = Haul(s.at, sum(rows[k][0] for k in near), sum(SEARCH["box" if p.box else "loose"] for p, _ in parts), parts)
            if haul.id not in skip:
                out.append(haul)
        return sorted(out, key=lambda h: -h.value)

    def text(self, haul, aim):
        """What to look for at a stop"""
        count = {}
        for _, text in haul.spots:
            count[text] = count.get(text, 0) + 1
        lines = [f"{n}× {t}" if n > 1 else t for t, n in count.items()]
        text = ", ".join(lines[:4]) + (f" and {len(lines) - 4} more" if len(lines) > 4 else "")
        if aim.what == MONEY:
            return f"{text} (about {haul.value / 1000:,.0f}k ₽)"
        return text + (" may lie here" if aim.what != BOX else "")

    # ---- the route
    def add(self, plan, place, aim, minutes, start=None, pace="Normal", end=None, have=None, transits=True, skip=()):
        """Puts loot in a plan. minutes: time for the whole route when the plan has no stops yet, else the most that it
        may cost extra. The stops of the plan keep their order. Sets plan.loot = (stops, value, minutes)"""
        here, title = self.book.places[place], {DOCS: "Battlepass", NEEDED: "Needed", BOX: "Loot", MONEY: "Loot"}.get(aim.what, "Find")
        rate = DETOUR / PACES.get(pace, 2)              # seconds for a metre on the map
        fixed, hauls = [s.spot for s in plan.stops], self.hauls(place, aim, skip)
        found, free = [], []
        for h in hauls:                                 # what lies at a stop you make anyway costs no walking
            at = next((n for n, s in enumerate(fixed) if here.area(s) == here.area(h.at) and distance(s, h.at) <= SAME_STOP), None)
            (free.append(h) if at is None else found.append((at, h)))
        budget = minutes * 60 - sum(h.seconds for _, h in found) * bool(fixed)
        for at, h in found:
            plan.stops[at].tasks.append((title, self.text(h, aim), here.floor(h.at), h.id))
        free = sorted(free, key=lambda h: -h.value / (h.seconds + 20))[:WORTH]
        exits = self.book.exits(place, end, have, transits) if not (fixed and plan.end) else [plan.end]
        if fixed:
            route = self.between(here, start, fixed, plan.end[1] if plan.end else None, free, budget, rate)
        else:
            route = self.whole(here, start, exits, free, budget, rate)
        stops = iter(plan.stops)
        plan.stops = [next(stops) if h is None else Stop(h.at, [(title, self.text(h, aim), here.floor(h.at), h.id)]) for h in route]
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
