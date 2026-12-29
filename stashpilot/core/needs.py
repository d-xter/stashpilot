"""What you still need items for: levels of your hideout that are not built, and quests that are not completed."""
from dataclasses import dataclass

from . import prices
from .guide import MONEY, count_of, found_in_raid
from .keys import _values

HIDEOUT, QUEST = "hideout", "quest"
BROAD = 12          # "any food" asks for more kinds than this: no reason to keep one of them in particular
TTL = 24 * 3600


# what the editions of the game start with: short name -> (full name, {station: level})
EDITIONS = {
    "Standard": ("Standard Edition", {"stash": 1}),
    "Left Behind": ("Left Behind Edition", {"stash": 2}),
    "Prepare": ("Prepare for Escape Edition", {"stash": 3}),
    "EOD": ("Edge of Darkness Limited Edition", {"stash": 4}),
    "Unheard": ("The Unheard Edition", {"stash": 4, "cultist-circle": 1})}


@dataclass
class Use:
    kind: str       # HIDEOUT or QUEST
    what: str       # "Generator 2" or the name of the quest
    ids: list       # one of these items is enough
    count: int
    fir: bool       # only counts when found in raid
    soon: bool      # for the next level, or for a quest you have now
    goal: str = ""

@dataclass
class Station:
    id: str
    name: str
    slug: str
    levels: list        # what each level takes: [(item id, count, found in raid)]
    before: list        # and which stations come first: [(station id, level)]
    others: list        # other conditions, as text

    @property
    def top(self):
        return len(self.levels)


class Hideout:
    """The stations of one game mode."""

    def __init__(self, mode):
        failed = []
        data, text, traders, trader_text = (prices._load(f"{mode}/{p}", failed=failed, ttl=TTL)
                                            for p in ("hideout", "hideout_en", "traders", "traders_en"))
        people = {t["id"]: trader_text.get(t["name"], t["normalizedName"].title()) for t in _values(traders)}
        self.mode, self.failed, self.stations = mode, bool(failed), {}
        for s in _values(data):
            levels = sorted(s["levels"], key=lambda l: l["level"])
            self.stations[s["id"]] = Station(
                s["id"], text.get(s["name"], s["normalizedName"].replace("-", " ").title()), s["normalizedName"],
                [[(i["item"], int(i["count"]), bool((i.get("attributes") or {}).get("foundInRaid")))
                  for i in l.get("itemRequirements") or []] for l in levels],
                [[(r["station"], r["level"]) for r in l.get("stationLevelRequirements") or []] for l in levels],
                [[f"{people.get(r['trader'], '?')} loyalty {r['value']}" for r in l.get("traderRequirements") or []
                  if r.get("requirementType") == "level"] for l in levels])

    def given(self, edition):
        """What you have without building it. -> {station id: level}"""
        start = EDITIONS.get(edition, EDITIONS["Standard"])[1]
        return {s.id: min(start[s.slug], s.top) for s in self.stations.values() if s.slug in start}

    def raised(self, levels, station, level, given={}):
        """Your levels after building this one. What it needs must be there too, so that goes up with it.
        given: levels that came with your edition, those needed nothing"""
        out, todo = dict(levels), [(station, level)]
        out[station] = level
        while todo:
            at, high = todo.pop()
            for before in self.stations[at].before[given.get(at, 0):high]:
                for other, least in before:
                    if other in self.stations and out.get(other, 0) < least:
                        out[other] = least
                        todo.append((other, least))
        return out

    def uses(self, levels, skip=()):
        """levels: {station id: level you have}, skip: stations you do not want to build. -> [Use]"""
        out = []
        for s in self.stations.values():
            have = levels.get(s.id, 0)
            for n, items in enumerate(s.levels, 1):
                if n > have and s.id not in skip:
                    out += [Use(HIDEOUT, f"{s.name} {n}", [i], count, fir, n == have + 1) for i, count, fir in items]
        return out


def open_quests(book, active, done):
    """Quests you did not complete and still can. -> [Quest]"""
    past = book.finished_before(active, done)
    sides = {q.faction for q in book.quests if q.id in past | set(active)} - {""}
    return [q for q in book.quests if q.id in active or q.id not in past and not q.ends & past
            and not (q.faction and len(sides) == 1 and q.faction not in sides)]


def quest_uses(book, active, done, steps):
    """-> [Use] for the quests you have and for all that come later"""
    out = []
    for q in open_quests(book, active, done):
        for g in q.goals:
            kind = g.raw.get("type")
            ids = g.raw.get("items") or [] if kind in ("giveItem", "plantItem") else \
                [g.raw["markerItem"]] if kind == "mark" and g.raw.get("markerItem") else []
            if g.id in steps or g.raw.get("optional") or not ids or set(ids) & MONEY:
                continue
            out.append(Use(QUEST, q.name, list(ids), count_of(g), kind == "giveItem" and found_in_raid(g),
                           q.id in active, g.id))
    return out


def summary(uses, most=99):
    """What these are for, as text. Steps of one quest count together."""
    sums = {}
    for u in uses:
        sums[u.what, u.fir] = sums.get((u.what, u.fir), 0) + u.count
    lines = [f"{what} ({n:,}×{', found in raid' if fir else ''})" for (what, fir), n in sums.items()]
    return ", ".join(lines[:most]) + (f" and {len(lines) - most} more" if len(lines) > most else "")


def by_item(uses):
    """-> {item id: [Use]}, what comes first in front. Without money and the quests that take nearly anything."""
    out = {}
    for u in sorted(uses, key=lambda u: (not u.soon, u.kind == HIDEOUT)):
        if len(u.ids) <= BROAD and not set(u.ids) & MONEY:
            for i in u.ids:
                out.setdefault(i, []).append(u)
    return out


class Shares:
    """Divides what you have over what needs it, so that only as many are kept as you can use."""

    def __init__(self, needed):
        self.needed, self.left = needed, {id(u): u.count for uses in needed.values() for u in uses}

    def wants(self, item):
        return any(self.left[id(u)] > 0 for u in self.needed.get(item, ()))

    def take(self, item, count=1):
        """-> the Use this one is for, or None when you have enough or do not need it"""
        for u in self.needed.get(item, ()):
            if self.left[id(u)] > 0:
                self.left[id(u)] -= count
                return u
        return None
