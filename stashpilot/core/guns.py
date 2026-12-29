"""Builds guns out of the parts you can get: the best ones, and the ones that quests ask for.

Ergonomics, recoil, weight and price all simply add up over the parts. So the best filling of a slot does not depend
on the other slots, and the best gun is found exactly, from the ends of the tree inwards. Only parts that exclude each
other break that rule: then the search goes on without the one and without the other.

The stats alone would give guns that nobody uses: empty mounts for +1 ergonomics, 10-round magazines, sights on top of
sights. So see Arsenal.sane for what a real gun does not have, and Goal.part for the least that a part must add."""
import heapq
import itertools
from dataclasses import dataclass, field, replace

from . import prices
from .keys import API_TTL, _values

SIGHTS, SILENCER, MAGAZINE = "5448fe7a4bdc2d6f028b456b", "550aa4cd4bdc2dd8348b456c", "5448bc234bdc2d3c308b4569"
IRON = "55818ac54bdc2d5b648b456e"
MOUNT, FRONT = "55818b224bdc2dde698b456f", {"55818a104bdc2db9688b4569", "56ea9461d2720b67698b456f", "555ef6e44bdc2de9068b457e"}
RED_DOT = {"55818ad54bdc2ddc698b4569", "55818acf4bdc2dde698b456b"}
SCOPE = {"55818ae44bdc2dde698b456c", "55818add4bdc2d5b648b456f"}
OPTICS = RED_DOT | SCOPE | {"55818aeb4bdc2ddc698b456a"}       # and night and thermal ones
FEATURES = ("ergo", "recoil", "weight", "price", "wide", "high")


@dataclass
class Goal:
    """What counts, in points."""
    ergo: list          # [(up to this much ergonomics, points for each)]: over 100 they do nothing in the game
    recoil: float       # for a percent of recoil
    part: float         # what a part must add to be worth buying and mounting it
    price: float        # for a rouble
    about: str = ""

    def handling(self, ergo):
        """Points for this much ergonomics"""
        total, low = min(ergo, 0) * self.ergo[0][1], 0
        for high, points in self.ergo:
            total += max(0, min(ergo, high) - low) * points
            low = high
        return total


GOALS = {
    # what players mean by meta: recoil first, ergonomics to about 50, more is only nice to have, and no money for nothing
    "Meta": Goal([(50, 1.2), (70, 0.4), (100, 0.08)], 1.5, 1, 1.5e-5,
                 "What most experienced players build: low recoil first, then ergonomics up to about 50.\n"
                 "Above that they hardly matter, and parts must be worth their price."),
    "Balanced": Goal([(100, 1)], 1.5, 1, 3e-6, "Recoil and ergonomics count about the same."),
    "Lowest recoil": Goal([(100, 0.05)], 1, 0.3, 1e-6, "As little recoil as possible, also when the gun gets slow to handle."),
    "Best ergonomics": Goal([(100, 1)], 0.2, 0.8, 1e-6, "As quick to handle as possible, with little regard for recoil.")}
AWKWARD = 3             # points off for a sight on the handguard instead of on the receiver
AUTOMATIC = {"Assault rifle", "Assault carbine", "SMG"}     # nobody plays these with 10 rounds
AUTO, NONE = "auto", "none"     # a sight that suits the kind of gun | you put one on yourself
LOCKED, NOWHERE = 1_000_000, 10_000_000         # counted on top of the price when a quest cannot do without such a part
TRIES = 150             # combinations of parts that exclude each other
CLOSE = 0.05            # points: a build this near to the best possible is good enough
LIMITS = {"ergonomics": "Ergonomics", "recoil": "Recoil", "weight": "Weight", "magazineCapacity": "Magazine",
          "effectiveDistance": "Sighting range", "width": "Width", "height": "Height", "durability": "Durability"}


@dataclass
class Offer:
    seller: str         # name of a trader, or "Flea"
    level: int          # loyalty level it takes
    price: int          # roubles; for a barter what its items cost on the flea
    quest: str = ""     # id of the quest that unlocks it
    barter: list = field(default_factory=list)      # [(item id, count)] to trade in
    cash: str = ""      # price as the trader asks it, when that is not in roubles

    def text(self):
        return self.seller if self.seller == "Flea" else f"{self.seller} {self.level}" + (" (barter)" if self.barter else "")


@dataclass
class Shop:
    """Where you can buy."""
    levels: dict                                # name of a trader -> your loyalty level
    done: set = field(default_factory=set)      # completed quests
    player: int = 1
    flea: bool = False
    barters: bool = False

    def sells(self, offer, flea_level=0):
        if offer.seller == "Flea":
            return self.flea and self.player >= flea_level
        return self.levels.get(offer.seller, 1) >= offer.level and (not offer.quest or offer.quest in self.done) \
            and (self.barters or not offer.barter)


@dataclass
class Part:
    id: str
    ergo: float
    recoil: float       # -0.2 takes off a fifth
    weight: float
    slots: list         # [(slot id, name, required, [part ids])]
    kinds: frozenset    # categories
    grow: tuple         # cells it adds: left, right, up, down
    forced: bool        # adds them on top of what other parts add
    against: frozenset  # items, slots and categories it does not go with
    capacity: int = 0
    range: int = 0


@dataclass
class Gun(Part):
    name: str = ""
    kind: str = ""
    caliber: str = ""
    vertical: int = 0
    horizontal: int = 0
    size: tuple = (0, 0)
    preset: str = ""    # the standard version
    presets: list = field(default_factory=list)


@dataclass
class Piece:
    """A part in its place in a build."""
    part: str
    slot: str
    depth: int
    offer: Offer | None     # None: it comes with the gun, or nobody sells it
    own: bool = False       # comes with the gun
    locked: bool = False    # you cannot buy it yet


@dataclass
class Build:
    gun: Gun
    base: tuple | None      # (item id, Offer) of what to buy first, None when nobody sells the gun to you
    pieces: list
    ergo: float = 0
    vertical: int = 0
    horizontal: int = 0
    weight: float = 0
    capacity: int = 0
    range: int = 0
    size: tuple = (0, 0)
    price: int = 0
    unmet: list = field(default_factory=list)       # limits it misses, as text
    awkward: int = 0        # sights on the handguard
    notes: list = field(default_factory=list)       # what could not be had, as text

    @property
    def locked(self):
        return [p for p in self.pieces if p.locked]


@dataclass
class Wish:
    """What a build must have."""
    groups: list = field(default_factory=list)      # sets of parts: at least one of each must be on it
    banned: frozenset = frozenset()
    optics: frozenset = frozenset()     # at most one of these is on it, and scope mounts are not empty
    holders: frozenset = frozenset()    # those scope mounts


class Arsenal:
    """All guns, parts and offers of one game mode."""

    def __init__(self, mode):
        failed = []
        load = lambda p: prices._load(f"{mode}/{p}", failed=failed, ttl=API_TTL)
        items, self.text, traders, trader_text, barters = (
            load(p) for p in ("items", "items_en", "traders", "traders_en", "barters"))
        self.mode, raw = mode, items["items"]
        self.people = {t["id"]: trader_text.get(t["name"], t["normalizedName"].title()) for t in _values(traders)}
        self.tops = {self.people[t["id"]]: {l["level"]: l["requiredPlayerLevel"] for l in t["levels"]} for t in _values(traders)}
        self.raw, self.parts, self.guns, self.offers = raw, {}, {}, {}
        self.walls, self._holders = {}, None
        self.flea_level = {i: x.get("minLevelForFlea") or 0 for i, x in raw.items()}
        for i, x in raw.items():
            p = x.get("properties") or {}
            if "preset" in x["types"] or not ("mods" in x["types"] or p.get("propertiesType") == "ItemPropertiesWeapon"):
                continue
            inc = p.get("increaseSize") or {}
            values = dict(
                id=i, ergo=p.get("ergonomics") or 0, recoil=p.get("recoilModifier") or 0, weight=x.get("weight") or 0,
                slots=[(s["id"], s["nameId"], bool(s["required"]), s["filters"]["allowedItems"]) for s in p.get("slots") or []],
                kinds=frozenset(x.get("categories") or []), grow=tuple(inc.get(k) or 0 for k in ("left", "right", "up", "down")),
                forced=bool(p.get("increaseSizeForced")), capacity=p.get("capacity") or 0, range=p.get("sightingRange") or 0,
                against=frozenset([*x["conflictingItems"], *x["conflictingSlotIds"], *x["conflictingCategories"]]))
            if p.get("propertiesType") == "ItemPropertiesWeapon":
                if p.get("defaultPreset") and values["slots"]:
                    values.update(recoil=0)
                    self.guns[i] = Gun(**values, name=self.name(i), kind=self.kind(x), caliber=caliber(p.get("caliber") or ""),
                                       vertical=p.get("recoilVertical") or 0, horizontal=p.get("recoilHorizontal") or 0,
                                       size=(x["width"], x["height"]), preset=p["defaultPreset"])
            else:
                self.parts[i] = Part(**values)
        for i, x in raw.items():
            base = (x.get("properties") or {}).get("baseItem")
            if base in self.guns:
                self.guns[base].presets.append(i)
        for i, x in raw.items():
            self.offers[i] = [Offer(self.people.get(o["trader"], "?"), o["minTraderLevel"], o["priceRUB"], o.get("taskUnlock") or "",
                                    cash="" if o["currency"] == "RUB" else f"{o['price']:,} {o['currency']}")
                              for o in x["buyFromTrader"]]
            if x.get("lastLowPrice") and "noFlea" not in x["types"]:
                self.offers[i].append(Offer("Flea", 0, x.get("avg24hPrice") or x["lastLowPrice"]))
        for b in _values(barters):
            got = b["offeredItem"]
            costs = [(r["item"], r["count"]) for r in b["requiredItems"]]
            each = [min((o.price for o in self.offers.get(i, []) if not o.barter), default=None) for i, _ in costs]
            if got["item"] in self.offers and None not in each:
                self.offers[got["item"]].append(Offer(self.people.get(b["trader"], "?"), b["minTraderLevel"], round(
                    sum(p * n for p, (_, n) in zip(each, costs)) / max(1, got["count"])), b.get("taskUnlock") or "", costs))
        # traders that sell something for guns
        self.sellers = [n for n in self.people.values() if any(
            o.seller == n for i in (*self.parts, *self.guns, *(p for g in self.guns.values() for p in g.presets))
            for o in self.offers[i])]

    def name(self, i):
        return self.text.get(self.raw[i]["name"], self.raw[i]["normalizedName"]) if i in self.raw else "unknown item"

    def short(self, i):
        return self.text.get(self.raw[i]["shortName"], "") if i in self.raw else ""

    def kind(self, x):
        return self.text.get(f"{(x.get('categories') or [''])[0]} Name", "Other")

    def allowed(self, level):
        """The highest loyalty levels that your own level allows. -> {trader: level}"""
        return {n: max((k for k, need in self.tops[n].items() if need <= level), default=1) for n in self.sellers}

    # ---- offers
    def cheapest(self, item, shop=None):
        """The best offer that shop has, or the best of all. -> Offer or None"""
        fits = [o for o in self.offers.get(item, []) if shop is None or shop.sells(o, self.flea_level[item])]
        return min(fits, key=lambda o: o.price, default=None)

    def bases(self, gun, shop):
        """What you can start from. -> [((item id, Offer) or None, {part: how many come with it})]"""
        out = []
        for i in [gun.id, *gun.presets]:
            o = self.cheapest(i, shop)
            if o:
                out.append(((i, o), self.contents(i, gun)))
        out.sort(key=lambda b: b[0][1].price)
        return out[:3] or [(None, self.contents(gun.preset, gun))]

    def contents(self, item, gun):
        parts = {}
        for c in self.raw[item].get("containsItems") or [] if item in self.raw else []:
            if c["item"] in self.parts and c["item"] != gun.id:
                parts[c["item"]] = parts.get(c["item"], 0) + int(c["count"])
        return parts

    # ---- searching
    def tree(self, gun, usable):
        """The parts that can end up on this gun. -> {id: [(slot id, name, required, [ids])]}"""
        out, todo = {}, [gun]
        while todo:
            p = todo.pop()
            if p.id not in out:
                out[p.id] = [(sid, name, need, [i for i in ids if i in self.parts and i in usable])
                             for sid, name, need, ids in p.slots]
                todo += [self.parts[i] for *_, ids in out[p.id] for i in ids if i not in out]
        return out

    def search(self, gun, tree, cost, weights, wish):
        """The best build for these weights. cost: {part: price}. -> (score, [(part, slot, depth)]) or None"""
        full = (1 << len(wish.groups)) - 1
        eye = full + 1 if wish.optics else 0        # marks that there is a sight on it
        marks = {i: sum(1 << n for n, g in enumerate(wish.groups) if i in g) | (eye if i in wish.optics else 0) for i in tree}
        w = weights
        value = {i: w["ergo"] * p.ergo - w["recoil"] * p.recoil * 100 - w["weight"] * p.weight - w["price"] * cost.get(i, 0) - w.get("part", 0) * (cost.get(i, 0) > 0)
                 - w["wide"] * (p.grow[0] + p.grow[1]) - w["high"] * (p.grow[2] + p.grow[3])
                 for i in tree if i != gun.id for p in (self.parts[i],)}
        count, awkward = itertools.count(), weights.get("awkward", 0) if eye else 0

        def solve(banned):
            memo, open_ = {}, set()

            def fill(i):
                """Best ways to fill this part. -> {groups that are on it: (score, node)}"""
                if i in memo:
                    return memo[i]
                open_.add(i)
                ways = {marks[i]: (value.get(i, 0), ())}
                front = awkward and i in self.parts and self.parts[i].kinds & FRONT
                for sid, name, need, ids in tree[i]:
                    options = {} if need else {0: (0, None)}
                    if sid not in banned:
                        for j in ids:
                            if j not in banned and j not in open_:
                                for mask, (score, node) in fill(j).items():
                                    score -= awkward if front and (j in wish.optics or j in wish.holders) else 0
                                    if mask not in options or options[mask][0] < score:
                                        options[mask] = score, (j, sid, name, node)
                    options = {m: o for m, o in options.items() if not any(
                        k != m and k & m == m and k & eye == m & eye and (p[0] > o[0] or p[0] == o[0] and k > m) for k, p in options.items())}
                    new = {}
                    for m, (score, node) in ways.items():
                        for k, (more, part) in options.items():
                            if m & k & eye:
                                continue
                            if m | k not in new or new[m | k][0] < score + more:
                                new[m | k] = score + more, (*node, part) if part else node
                    ways = new
                open_.discard(i)
                if i in wish.holders:
                    ways = {m: o for m, o in ways.items() if m & eye}
                memo[i] = ways
                return ways
            return max((o for m, o in fill(gun.id).items() if m & full == full), key=lambda o: o[0], default=None)

        def split(banned, node):
            """Every build is either without this part, or with it and without all that it excludes."""
            part = self.clash(gun, node)
            if part is None:
                return None
            ways = [banned | {part}]
            if part not in gun.against:
                ways.append(banned | self.excluded(part))
            return [(-got[0], next(count), b, got[1]) for b in ways if b != banned and (got := solve(b))]

        first = solve(wish.banned)
        if not first:
            return None
        start = (-first[0], next(count), wish.banned, first[1])
        queue, best = [start], None
        for turn in range(TRIES):
            if not queue or best and queue[0][0] >= best[0] - CLOSE:
                break
            at = heapq.heappop(queue)
            while at:                       # straight down to a build that works, the rest waits
                ways = split(at[2], at[3])
                if ways is None:
                    if best is None or at[0] < best[0]:
                        best = at
                    break
                ways.sort()
                for w in ways[1:]:
                    heapq.heappush(queue, w)
                at = ways[0] if ways and (best is None or ways[0][0] < best[0] - CLOSE) else None
        return (-best[0], list(flat(best[3]))) if best else None

    def excluded(self, part):
        """Everything that cannot be on a gun together with this part: ids of parts and slots"""
        if part not in self.walls:
            p = self.parts[part]
            self.walls[part] = frozenset(p.against | {i for i, o in self.parts.items() if i != part and (
                part in o.against or p.against & o.kinds or o.against & p.kinds)}) - {part}
        return self.walls[part]

    def clash(self, gun, node):
        """A part of a build that does not go with another one, the most troublesome first, or None"""
        used = list(flat(node))
        items, filled = {i for i, *_ in used}, {s for _, s, *_ in used}
        for i in gun.against & items:
            return i
        bad = [(len(clash), i) for i in items if (clash := self.excluded(i) & (items | filled))]
        return max(bad)[1] if bad else None

    def finish(self, gun, base, own, found, shop):
        """Adds everything up. -> Build"""
        left, b = dict(own), Build(gun, base, [], gun.ergo, weight=gun.weight, range=gun.range)
        recoil, grow, extra = 0, [0] * 4, [0] * 4
        b.price = base[1].price if base else 0
        above = []
        for i, _, slot, depth in found:
            p = self.parts[i]
            above = above[:depth]
            b.awkward += bool(above and self.parts[above[-1]].kinds & FRONT and (p.kinds & OPTICS or i in self.holders()))
            above.append(i)
            piece = Piece(i, slot, depth, None)
            if left.get(i):
                left[i] -= 1
                piece.own = True
            else:
                piece.offer = self.cheapest(i, shop)
                if not piece.offer:
                    piece.offer, piece.locked = self.cheapest(i), True
                b.price += piece.offer.price if piece.offer else 0
            b.pieces.append(piece)
            b.ergo += p.ergo
            b.weight += p.weight
            recoil += p.recoil
            b.capacity = max(b.capacity, p.capacity)
            b.range = max(b.range, p.range)
            for n in range(4):
                if p.forced:
                    extra[n] += p.grow[n]
                else:
                    grow[n] = max(grow[n], p.grow[n])
        b.vertical, b.horizontal = (round(r * (1 + recoil)) for r in (gun.vertical, gun.horizontal))
        b.ergo, b.weight = round(b.ergo, 1), round(b.weight, 3)
        g = [x + y for x, y in zip(grow, extra)]
        b.size = gun.size[0] + g[0] + g[1], gun.size[1] + g[2] + g[3]
        return b

    def costs(self, tree, own, shop, stretch):
        """What each part costs you. stretch: also parts you cannot get yet, at a price that avoids them"""
        out = {}
        for i in tree:
            o = self.cheapest(i, shop)
            if i in own:
                out[i] = 0
            elif o:
                out[i] = o.price
            elif stretch:
                o = self.cheapest(i)
                out[i] = LOCKED + o.price if o else NOWHERE
        return out

    # ---- what a real gun looks like
    def holders(self):
        """Mounts that are only there to put a sight on"""
        if self._holders is None:
            m = {i for i, p in self.parts.items() if MOUNT in p.kinds}
            direct = {i for i in m if any(s[1].startswith("mod_scope") for s in self.parts[i].slots)}
            self._holders = frozenset(direct | {i for i in m if len(s := self.parts[i].slots) == 1 and set(s[0][3]) & m
                                                and set(s[0][3]) & m <= direct})
        return self._holders

    def sane(self, tree, optics):
        """Leaves out what the stats like but nobody mounts: a second sight on a sight or beside it, and every sight and
        scope mount that is not asked for. optics: the sights that may be on it"""
        out, holders = {}, self.holders()
        for i, slots in tree.items():
            p, new = self.parts.get(i), []
            names = [s[1] for s in slots]
            for sid, name, need, ids in slots:
                if name.startswith("mod_scope") and p and not need and (
                        p.kinds & OPTICS or MOUNT in p.kinds and name != "mod_scope_000" and "mod_scope_000" in names):
                    ids = []
                if name.startswith(("mod_tactical", "mod_foregrip")) and not need:      # sideways on a rail
                    ids = [j for j in ids if not self.parts[j].kinds & OPTICS and j not in holders]
                every = ids
                ids = [j for j in ids if (j in optics if self.parts[j].kinds & OPTICS else
                                          j not in holders or optics and "backup" not in self.name(j).lower())]
                new.append((sid, name, need, ids or every if need else ids))     # it cannot do without: a fixed scope
            out[i] = new
        return out

    def zoom(self, i):
        levels = (self.raw[i].get("properties") or {}).get("zoomLevels") or []
        return max((z for some in levels for z in (some if isinstance(some, list) else [some])), default=1)

    def sights(self, gun, sight):
        """What to try for a wish, the best first. -> [(sights that count, whether iron sights do too, text if it is second best)]"""
        dots = frozenset(i for i, p in self.parts.items() if p.kinds & RED_DOT)
        far = lambda least: frozenset(i for i, p in self.parts.items() if p.kinds & SCOPE and self.zoom(i) >= least)
        none = frozenset()
        kind = self.kind(self.raw[gun.id])
        own = none, False, "No separate sight fits that you can buy, so it only has what is built into the gun."
        if sight == "red dot":
            return [(dots, False, "")]
        if sight == "scope":
            return [(far(2), False, "")]
        if sight == NONE:
            return [(none, False, "")]
        if sight == AUTO and kind == "Sniper rifle":
            return [(far(6), False, ""), (far(2), False, "No strong scope fits that you can buy."),
                    (dots, False, "No scope fits that you can buy."), (none, True, "No scope fits that you can buy."), own]
        if sight == AUTO and kind == "Marksman rifle":
            return [(far(3), False, ""), (dots, False, "No scope fits that you can buy."),
                    (none, True, "No scope fits that you can buy."), own]
        if sight == AUTO and kind not in ("Handgun", "Shotgun", "Revolver Pistol", "Revolver Shotgun", "Grenade launcher", "Revolver Launcher"):
            return [(dots, False, ""), (none, True, "No red dot fits that you can buy."), own]
        return [(none, True, ""), own]

    def magazines(self, gun, rounds):
        """-> [(magazines that count, text if it is second best)]. Without a wish at least as many rounds as standard"""
        mags = {i: p.capacity for i, p in self.parts.items() if MAGAZINE in p.kinds}
        if rounds:
            return [({i for i, n in mags.items() if n >= rounds}, "")]
        if not any("magazine" in s[1] for s in gun.slots):
            return [(None, "")]
        fits = {i for s in gun.slots if "magazine" in s[1] for i in s[3] if i in mags}
        normal = max((mags[i] for i in self.contents(gun.preset, gun) if i in mags), default=0)
        sizes = [min(30, max((mags[i] for i in fits), default=0))] if self.kind(self.raw[gun.id]) in AUTOMATIC else []
        sizes = sorted({max(n, normal) for n in sizes} | {normal}, reverse=True)
        return [({i for i, n in mags.items() if n >= size}, "") for size in sizes] + [
            (set(mags), "You cannot buy a magazine of the normal size for it.")]

    def usable(self, gun, own, shop, stretch):
        return self.parts if stretch else {i for i in self.parts if i in own or self.cheapest(i, shop)}

    def best(self, gun, shop, goal="Meta", budget=0, sight=AUTO, silenced=False, rounds=0):
        """The best build with what you can buy. sight: NONE, AUTO, "" (iron sights), "red dot" or "scope". rounds: least
        in the magazine. -> Build, or None when it cannot be done"""
        goal = GOALS[goal]
        silencers = [{i for i, p in self.parts.items() if SILENCER in p.kinds}] if silenced else []
        irons = {i for i, p in self.parts.items() if IRON in p.kinds}
        all_ = self.tree(gun, self.parts)
        rear = {i for slots in all_.values() for _, name, _, ids in slots if name.startswith("mod_sight_rear") for i in ids}
        irons = irons & rear or irons
        holds = any(self.parts[i].kinds & OPTICS for i in all_ if i in self.parts)
        for optics, iron, less in self.sights(gun, sight):
            for mags, few in self.magazines(gun, rounds):
                groups = silencers + ([mags] if mags is not None else [])
                eyes = optics | (irons if iron else set())
                if not any(i in all_ for i in eyes):
                    if sight in ("red dot", "scope") and holds:
                        continue            # there are other sights for it, but not this kind
                else:                       # else it has sights of its own that do not come off
                    groups = [eyes, *groups]
                b = self.fitted(gun, shop, goal, budget, groups, optics)
                if b:
                    b.notes = [t for t in (less, few) if t]
                    return b
        return None

    def fitted(self, gun, shop, goal, budget, groups, optics):
        """The best build that has one of each group. -> Build or None"""
        out = []
        score = lambda b: goal.handling(b.ergo) - goal.recoil * 100 * (b.vertical + b.horizontal) / max(
            1, gun.vertical + gun.horizontal) - b.price * goal.price - goal.part * sum(not p.own for p in b.pieces) \
            - AWKWARD * b.awkward
        slopes = sorted({points for _, points in goal.ergo} | {0.0})
        if len(slopes) > 2:             # a bend: the best may lie between two of them
            slopes = sorted({*slopes, *((a + b) / 2 for a, b in zip(slopes, slopes[1:]))})
        for base, own in self.bases(gun, shop):
            tree = self.sane(self.tree(gun, self.usable(gun, own, shop, False)), optics)
            there = {i for slots in tree.values() for *_, ids in slots for i in ids}
            if not all(g & there for g in groups):
                continue
            cost = self.costs(tree, own, shop, False)
            wish = Wish(groups, optics=optics, holders=self.holders() if optics else frozenset())

            def tried(ergo, price):
                w = dict(ergo=ergo, recoil=goal.recoil, weight=0.01, price=price, wide=0, high=0, part=goal.part, awkward=AWKWARD)
                found = self.search(gun, tree, cost, w, wish)
                return self.finish(gun, base, own, found[1], shop) if found else None

            def attempt(price, quick=False):
                value = lambda b: score(b) - b.price * (price - goal.price)
                if len(slopes) > 2:
                    some = [b for e in (slopes[1::2] if quick else slopes) if (b := tried(e, price))]
                    return max(some, key=value, default=None)
                high = slopes[-1]
                b, low = tried(high, price), 0
                for _ in range(8 if b and b.ergo > 100 and not quick else 0):     # trade what is over 100 for less recoil
                    c = tried((low + high) / 2, price)
                    b = max(b, c or b, key=value)
                    low, high = (low, (low + high) / 2) if c and c.ergo > 100 else ((low + high) / 2, high)
                return b
            b = attempt(goal.price)
            if b and budget and b.price > budget:       # make money count more, until it fits
                low, high, b = goal.price, None, None
                for _ in range(14):
                    p = low * 8 if high is None else (low * high) ** 0.5
                    if p > 10 or b and b.price > budget * 0.97:
                        break
                    c = attempt(p, quick=True)
                    if c and c.price <= budget:
                        b, high = c, p
                    else:
                        low = p
            if b:
                out.append(self.polish(b, tree, own, shop, score, groups, budget, optics))
        return max(out, key=score, default=None)

    def polish(self, b, tree, own, shop, score, groups, budget, optics):
        """Tries other parts one by one: the search cannot see where ergonomics stop to matter, nor use up a budget."""
        alone = self.holders() | optics
        value, better = score(b), True
        while better:
            better = None
            now = [p.part for p in b.pieces]
            above = []
            for n, p in enumerate(b.pieces):
                above = above[:p.depth]
                parent = above[-1] if above else b.gun.id
                above.append(p.part)
                if n + 1 < len(now) and b.pieces[n + 1].depth > p.depth:        # something is mounted on it
                    continue
                rest = {i for k, i in enumerate(now) if k != n}
                open_ = [g for g in groups if not rest & g]
                for sid, name, _, ids in tree[parent]:
                    if name != p.slot or p.part not in ids:
                        continue
                    for i in ids:
                        if i == p.part or any(need for _, _, need, _ in tree[i]) or i in b.gun.against \
                                or i in alone and p.part not in optics or p.part in optics and i not in optics \
                                or not all(i in g for g in open_) or self.excluded(i) & (rest | {sid}):
                            continue
                        c = self.finish(b.gun, b.base, own, [(i if k == n else q.part, "", q.slot, q.depth)
                                                             for k, q in enumerate(b.pieces)], shop)
                        if score(c) > value + 1e-6 and (not budget or c.price <= budget):
                            better, value = c, score(c)
            b = better or b
        return b

    # ---- quests
    def ordered(self, goal, shop):
        """The cheapest build for a goal of a quest (as tarkov.dev gives it), using as few parts as possible that you
        cannot buy yet. -> Build"""
        gun, limits = self.guns[goal["item"]], goal.get("buildAttributes") or {}
        limits = {k: (v["compareMethod"], v["value"]) for k, v in limits.items() if v.get("value") and k in LIMITS and k != "durability"}
        groups = [{i} for i in goal.get("containsAll") or []]
        groups += [{i for i, p in self.parts.items() if c in p.kinds} for c in dict.fromkeys(goal.get("containsCategory") or [])]
        banned = set()
        how, rounds = limits.get("magazineCapacity", ("", 0))
        if how.startswith(">"):
            groups.append({i for i, p in self.parts.items() if p.capacity >= rounds and MAGAZINE in p.kinds})
        elif how:
            banned |= {i for i, p in self.parts.items() if p.capacity > rounds}
        if not how.startswith(">") and any("magazine" in s[1] for s in gun.slots):
            groups.append({i for i, p in self.parts.items() if MAGAZINE in p.kinds} - banned)      # a gun without one is no use
        how, far = limits.get("effectiveDistance", ("", 0))
        if how.startswith(">") and gun.range < far:
            groups.append({i for i, p in self.parts.items() if p.range >= far})
        groups = [g for n, g in enumerate(groups) if not any(o < g or o == g and m < n for m, o in enumerate(groups))]
        every = frozenset(i for i, p in self.parts.items() if p.kinds & OPTICS)
        real, any_ = Wish(groups, frozenset(banned), every, self.holders()), Wish(groups, frozenset(banned))
        best = None
        # a gun as people build it, else whatever meets the numbers
        for stretch, wish in ((False, real), (False, any_), (True, real), (True, any_)):
            for base, own in self.bases(gun, shop):
                tree = self.tree(gun, self.usable(gun, own, shop, stretch))
                if wish is real:
                    tree = self.sane(tree, every)
                if not all(any(i in tree for i in g) for g in groups):
                    continue
                b = self.within(gun, base, own, tree, self.costs(tree, own, shop, stretch), wish, limits, shop)
                rank = lambda b: (len(b.unmet), len(b.locked), b.price)
                if b and (best is None or rank(b) < rank(best)):
                    best = b
            if best and not best.unmet:
                break
        return best

    def within(self, gun, base, own, tree, cost, wish, limits, shop):
        """The cheapest build that keeps to the limits: what is over a limit weighs more each time, until it fits."""
        keys = {"ergonomics": "ergo", "recoil": "recoil", "weight": "weight", "width": "wide", "height": "high"}
        step = {"ergo": 0.02, "recoil": 0.02, "weight": 0.2, "wide": 0.3, "high": 0.3}
        push, best, known = {keys[k]: 0.0 for k in limits if k in keys}, None, set()
        for turn in range(70):
            w = dict.fromkeys(FEATURES, 0) | {"price": 1e-5} | {
                k: v * (1 if k in ("ergo", "recoil") else -1 if limits[a][0].startswith(">") else 1)
                for a, k in keys.items() if a in limits for v in (push[k],)}
            found = self.search(gun, tree, cost, w, wish)
            if not found:
                return best
            b = self.finish(gun, base, own, found[1], shop)
            b.unmet = self.misses(b, limits)
            rank = lambda b: (len(b.unmet), len(b.locked), b.price)
            if best is None or rank(b) < rank(best):
                best = b
            state = tuple(sorted(p.part for p in b.pieces))
            for a, k in keys.items():
                if a in limits:
                    gap = self.gap(b, a, limits[a])
                    speed = step[k] * (2 if state in known else 1) * (1 + turn / 8)
                    push[k] = max(0.0, push[k] * (0.9 if gap <= 0 else 1) + (speed * min(10, 1 + gap) if gap > 0 else 0))
            if not b.unmet and turn > 25 or not b.unmet and not any(push.values()):
                break
            known.add(state)
        return best

    @staticmethod
    def measured(b, what):
        return {"ergonomics": b.ergo, "recoil": b.vertical + b.horizontal, "weight": b.weight, "magazineCapacity": b.capacity,
                "effectiveDistance": b.range, "width": b.size[0], "height": b.size[1]}[what]

    def gap(self, b, what, limit):
        """How far it is over a limit, in small steps of that thing; 0 or less when it fits"""
        got, unit = self.measured(b, what), {"recoil": 10, "weight": 0.1}.get(what, 1)
        return (limit[1] - got if limit[0].startswith(">") else got - limit[1]) / unit

    def misses(self, b, limits):
        out = []
        for what, limit in limits.items():
            if self.gap(b, what, limit) > 0:
                out.append(f"{LIMITS[what]} {self.measured(b, what):g} instead of {limit[0]} {limit[1]:g}")
        return out


def flat(node, depth=0):
    """-> (part, slot id, slot name, depth), in the order you put them on"""
    for i, sid, name, inner in node:
        yield i, sid, name, depth
        yield from flat(inner, depth + 1)


def caliber(text):
    """Caliber556x45NATO -> 5.56x45 NATO"""
    known = {"556x45NATO": "5.56x45", "545x39": "5.45x39", "762x39": "7.62x39", "762x51": "7.62x51", "762x54R": "7.62x54R",
             "762x35": ".300 Blackout", "762x25TT": "7.62x25", "9x19PARA": "9x19", "9x18PM": "9x18", "9x21": "9x21",
             "9x39": "9x39", "9x33R": ".357", "1143x23ACP": ".45 ACP", "46x30": "4.6x30", "57x28": "5.7x28", "366TKM": ".366",
             "12g": "12/70", "20g": "20/70", "23x75": "23x75", "127x55": "12.7x55", "86x70": ".338 LM", "68x51": "6.8x51",
             "40mmRU": "40 mm", "40x46": "40x46"}
    text = text.removeprefix("Caliber")
    return known.get(text, text)
