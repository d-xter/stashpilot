"""The thinking behind the Quest Guide: which raids to play next, with which quests, and why.

It plays the coming raids on paper: for every map it picks the quests that bring the most for the
time they take, marks those as done, adds the quests that open up, and goes on from there. Several
orders of raids are followed at the same time and the best one is kept.

Times and kills are estimates. Nothing here looks at the game.
"""
import math
import re
from dataclasses import dataclass, field, replace

from . import planner
from . import prices
from .keys import API_TTL, SAME_MAP, _values
from .planner import distance

FOCUS = {"Balanced": "A bit of everything: finish quests, open new ones, earn experience",
         "Open new quests": "Quests that many later quests wait for come first",
         "Experience": "Quests that give the most experience come first",
         "Finish the most quests": "Every quest counts the same, so quick ones come first",
         "Aim for one quest": "Everything that leads to the quest you choose comes first"}
PACES = {"Careful": 1.3, "Normal": 2.0, "Fast": 3.0}        # metres per second, stops to look around included
DETOUR = 1.35               # a real path compared to a straight line
SPAWN = 150                 # metres from an unknown spawn to the first stop
USABLE = 0.75               # part of the raid time to plan for; the rest is for trouble
BETWEEN = 7                 # minutes between raids: stash, loading, queue
NEXT_MAP = 15               # minutes for the second map of a quest that needs two in one raid
WIN = 0.7                   # how often you get a boss that is there
MINUTES = {"visit": 0.4, "mark": 1, "plantItem": 1, "plantQuestItem": 1, "findQuestItem": 1.2, "useItem": 0.7,
           "extract": 0, "shoot": 0, "other": 1}
SEARCH = 4                  # minutes for something without a known place
SCAVS, PMCS = {"Savage", "assaultGroup", "Marksman"}, {"AnyPmc", "Bear", "Usec"}
ROUBLES = "5449016a4bdc2d6f028b456f"
MONEY = {ROUBLES, "5696686a4bdc2da3298b456a", "569668774bdc2da2298b4568"}
GUNS = 2                    # different weapons that one quest may ask for
WORTH_IT = 0.3              # part of the kills of a quest that a raid should bring, to recommend it
WIDTH = 6                   # orders of raids that are followed at the same time


@dataclass
class Options:
    focus: str = "Balanced"
    goal: str = ""          # quest id, for "Aim for one quest"
    raids: int = 5
    most: int = 8           # quests in one raid
    pace: str = "Normal"
    scavs: int = 6          # kills you usually get in a raid
    pmcs: int = 3
    level: int = 79
    avoid: frozenset = frozenset()      # maps
    first: str = ""         # map of the first raid
    pins: dict = field(default_factory=dict)        # quest id -> 1 do first, -1 not now
    counts: dict = field(default_factory=dict)      # goal id -> kills so far
    have: frozenset = frozenset()       # goals you have the items for, and keys you own
    prices: dict = field(default_factory=dict)      # item id -> flea price
    key_limit: int = 500_000            # do not plan quests that need a dearer key you do not have


@dataclass
class Job:
    """What one quest asks for on one map."""
    quest: object
    goals: list             # everything that can be done here
    spots: list             # places to visit
    kills: list             # goals that are about killing
    minutes: float          # without walking
    whole: bool             # nothing is left for other maps


@dataclass
class Raid:
    place: str
    quests: list
    minutes: float
    gain: float = 0
    finishes: list = field(default_factory=list)    # quests
    hand_in: list = field(default_factory=list)     # quests that then only miss items or something outside raids
    moves: list = field(default_factory=list)       # [(quest, what is left as text)]
    opens: list = field(default_factory=list)       # [(quest, note)]
    kills: list = field(default_factory=list)       # [(quest, goal, left before, expected)]
    guns: list = field(default_factory=list)        # [(weapon ids, quests)]
    hours: frozenset | None = None                  # in-game hours that suit all quests
    chains: list = field(default_factory=list)      # quests that go on to another map
    steps: frozenset = frozenset()                  # goals finished before this raid
    done: dict = field(default_factory=dict)        # goal id -> progress


@dataclass
class State:
    active: frozenset
    past: frozenset
    steps: frozenset
    count: dict
    raids: list = field(default_factory=list)
    gain: float = 0
    minutes: float = 0

    @property
    def rank(self):
        return self.gain / math.sqrt(self.minutes or 1)


@dataclass
class Route:
    """The result: raids in order, and what else is worth knowing."""
    raids: list
    others: list            # [(map, how good compared to the best one, 0 to 1)] for the first raid
    worth: dict             # quest id -> 0 to 100
    path: list              # quests up to the one you aim for
    path_note: str = ""
    left_out: list = field(default_factory=list)    # [(quest, why)]
    minutes: float = 0
    xp: int = 0
    money: int = 0


@dataclass
class Need:
    """Something to get: a key or items to hand in."""
    kind: str               # key | buy | find | later
    text: str
    ids: list
    count: int
    quests: list
    goals: list             # ids to remember that you have it
    price: int | None = None        # for all of them together
    where: str = ""


def hours_of(goal):
    """In-game hours at which it can be done, or None for any time."""
    a, b = goal.raw.get("timeFromHour") or 0, goal.raw.get("timeUntilHour") or 0
    if a == b:
        m = re.search(r"\b(\d{1,2}):00\s*(?:[-–]|to)\s*(\d{1,2}):00", goal.text)
        if not m:
            return None
        a, b = int(m[1]) % 24, int(m[2]) % 24
    return frozenset((a + n) % 24 for n in range((b - a) % 24 or 24))


def required(quest):
    return [g for g in quest.goals if not g.raw.get("optional")]


def count_of(goal):
    n = goal.raw.get("count") or 1
    if n == 1 and goal.id.startswith("wiki:"):      # only the text tells: "Eliminate 5 Scavs"
        m = re.match(r"(?:\(optional\) )?(?:[^\W\d]+ ){1,3}(\d{1,3})(?= )", goal.text, re.I)
        n = int(m[1]) if m else 1
    return max(1, n)


def found_in_raid(goal):
    return bool(goal.raw.get("foundInRaid")) or "found in raid" in goal.text.lower()


class Guide:
    """Everything that does not depend on your progress; make one per QuestBook."""
    IN_RAID = ("shoot", "extract", "useItem", "visit", "mark", "plantItem", "plantQuestItem", "findQuestItem")

    def __init__(self, book):
        self.book = book
        self.by_id = {q.id: q for q in book.quests}
        raw = {t["id"]: t for t in _values(prices._load(f"{book.mode}/tasks", ttl=API_TTL)["tasks"])}
        self.xp, self.money, self.special = {}, {}, set()
        for i, t in raw.items():
            r = t.get("finishRewards") or {}
            self.xp[i] = t.get("experience") or 0
            self.money[i] = sum(x["count"] for x in r.get("items") or [] if x.get("item") == ROUBLES)
            if r.get("traderUnlock") or r.get("locationUnlock"):
                self.special.add(i)

        names = prices._load(f"{book.mode}/maps_en", ttl=API_TTL)
        self.mobs = {k: " ".join(v.split()) for k, v in names.items()}
        self.bosses = {n: {} for n in book.places}      # map -> {boss: (chance, [spots], {who: how many})}
        self.scavs, self.entry, self.loot = set(), {}, {}   # loot: item -> {map: [(spot, chance)]}
        for m in _values(prices._load(f"{book.mode}/maps", ttl=API_TTL)["maps"]):
            name = names.get(m["name"], m["normalizedName"])
            name = SAME_MAP.get(name, name)
            if name not in self.bosses:
                continue
            if "scavs" in (m.get("enemies") or []):
                self.scavs.add(name)
            if m.get("accessKeys"):
                self.entry[name] = [k if isinstance(k, str) else k["id"] for k in m["accessKeys"]]
            for b in m.get("bosses") or []:
                group = {b["mob"]: 1}
                for e in b.get("escorts") or []:
                    group[e["mob"]] = group.get(e["mob"], 0) + sum(
                        a["chance"] * a["count"] for a in e.get("amount") or [])
                spots = [planner._point(p) for l in b.get("spawnLocations") or [] for p in l.get("positions") or []]
                old = self.bosses[name].get(b["mob"])
                if old is None or old[0] < b["spawnChance"]:
                    self.bosses[name][b["mob"]] = b["spawnChance"], spots, group
            for l in m.get("lootLoose") or []:
                if l.get("position") and l.get("items"):
                    for i in l["items"]:
                        self.loot.setdefault(i, {}).setdefault(name, {})[planner._point(l["position"])] = 1 / len(l["items"])

        self.children = {}
        for q in book.quests:
            for ids, states in q.needs:
                if {"complete", "active"} & set(states):
                    for i in ids:
                        self.children.setdefault(i, set()).add(q.id)
        self.later = {q.id: self.after_it(q.id) for q in book.quests}
        self.spots, self.raid_cache, self.job_cache, self.open_cache, self.locked = {}, {}, {}, {}, {}

    # ---- quests and their order
    def after_it(self, quest):
        """All quests that wait for this one, directly or through others."""
        seen, todo = set(), [quest]
        while todo:
            for i in self.children.get(todo.pop(), ()):
                if i not in seen and i != quest:
                    seen.add(i)
                    todo.append(i)
        return seen

    def finished_before(self, active, done):
        """Quests that must be finished, because you have one that comes after them."""
        return self.book.finished_before(active, done)

    def path_to(self, goal, past):
        """Quests to finish for this one, first ones first, itself last."""
        memo = {}

        def walk(i, above):
            if i in memo:
                return memo[i]
            out = []
            for ids, states in self.by_id[i].needs:
                if not {"complete", "active"} & set(states) or any(j in past for j in ids):
                    continue
                ways = [walk(j, above | {i}) for j in ids if j in self.by_id and j not in above and j != i]
                if ways:
                    out += [j for j in min(ways, key=len) if j not in out]
            memo[i] = [*out, i]
            return memo[i]
        return walk(goal, frozenset()) if goal in self.by_id and goal not in past else []

    def chain(self, quest):
        """Map where a quest starts that needs several maps in one raid, or None."""
        way = next((g for g in quest.goals if "use the transit" in g.text.lower() and "one raid" in g.text.lower()), None)
        if not way or len(quest.maps) < 2:
            return None
        return next((n for n in quest.maps if self.book.places[n].ids & set(way.raw.get("maps") or [])), None)

    def is_raid(self, quest, goal):
        kind = goal.raw["type"]
        if not goal.raw.get("maps") and (kind == "visit" and not quest.maps or re.search(r"\bin Arena\b", goal.text)):
            return False                    # done in Arena
        return kind in self.IN_RAID or kind == "other" and bool(goal.raw.get("maps"))

    def raid_goals(self, quest):
        return [g for g in required(quest) if self.is_raid(quest, g)]

    def dear_key(self, quest, place, goal, o):
        """A key this needs that you do not have and that costs more than you want to pay: (name, price) or None"""
        groups = [i if isinstance(i, list) else [i] for i in goal.raw.get("requiredKeys") or []]
        if not any(g.raw.get("requiredKeys") for g in quest.goals):     # only known for the quest as a whole
            groups = [ids for m, ids in quest.keys if ids and m in self.book.places[place].ids]
        for ids in groups:
            costs = [o.prices[i] for i in ids if o.prices.get(i)]
            if not set(ids) & o.have and costs and min(costs) > o.key_limit:
                return self.book.any_of(ids), min(costs)
        return None

    def missing(self, quest, o, steps=frozenset()):
        """What stays between you and the reward when all raid work is done: [goal].
        Items that the flea sells are not in the way."""
        out = []
        for g in required(quest):
            kind = g.raw["type"]
            if g.id in steps or g.id in o.have or self.is_raid(quest, g) or kind == "giveQuestItem":
                continue
            if kind in ("giveItem", "findItem"):
                pair = kind == "findItem" and any(p.raw["type"] == "giveItem" and p.raw.get("items") == g.raw.get("items")
                                                  for p in quest.goals)
                if pair or not found_in_raid(g):
                    continue
            out.append(g)
        return out

    # ---- what a quest is worth
    def value(self, quest, o, path=()):
        i, waiting = quest.id, len(self.later[quest.id])
        xp = self.xp.get(i, 0)
        even = 1 + 0.5 * math.log2(1 + waiting) + xp / 40000 + 1.5 * (i in self.special)
        v = {"Open new quests": 0.3 + 1.3 * math.log2(1 + waiting) + 1.5 * (i in self.special),
             "Experience": 0.1 + xp / 12000,
             "Finish the most quests": 1.0,
             "Aim for one quest": 8.0 if i in path else 0.2 * even}.get(o.focus, even)
        return v + 10 * (o.pins.get(i) == 1)

    # ---- one quest on one map
    def kill_rate(self, goal, place, o):
        """How many of these you can expect in one raid here."""
        r, who = goal.raw, set(goal.raw.get("targetNames") or [])
        if not who:             # from the wiki: only the text tells
            low = goal.text.lower()
            who = {"AnyPmc"} if "pmc" in low else {"Savage"} if "scav" in low else {
                k for k, v in self.mobs.items() if k.startswith(("boss", "follower")) and len(v) > 3 and v.lower() in low} or {"Any"}
        scavs = o.scavs if place in self.scavs else 0
        if "Any" in who:
            n = scavs + o.pmcs
        else:
            n = (scavs if "Savage" in who else min(scavs, 0.7) if "Marksman" in who else 0) \
                + (o.pmcs if "AnyPmc" in who else o.pmcs / 2 if who & PMCS else 0)
            for chance, _, group in self.bosses[place].values():
                n += WIN * chance * sum(k for mob, k in group.items() if mob in who)
        far = r.get("distance") or {}
        metres = far.get("value") or 0
        if metres:
            n *= 0.5 if "<" in (far.get("compareMethod") or "") else 0.3 if metres >= 80 else 0.45 if metres >= 40 else 0.7
        if r.get("bodyParts"):
            n *= 0.4
        if r.get("zones"):
            n *= 0.45
        if r.get("playerHealthEffect") or r.get("enemyHealthEffect"):
            n *= 0.6
        return n

    def is_here(self, goal, quest, place):
        maps = goal.raw.get("maps")
        return bool(self.book.places[place].ids & set(maps)) if maps else not quest.maps or place in quest.maps

    def places_of(self, quest, place):
        """goal id -> where to go for it"""
        key = quest.id, place
        if key not in self.spots:
            found = {}
            for s in self.book.plan(place, {quest.id}).stops:
                for _, _, _, goal in s.tasks:
                    found.setdefault(goal, []).append(s.spot)
            self.spots[key] = found
        return self.spots[key]

    def job(self, quest, place, steps, o):
        left = [g for g in self.raid_goals(quest) if g.id not in steps]
        key = quest.id, place, tuple(g.id for g in left)
        if key in self.job_cache:
            return self.job_cache[key]
        start = self.chain(quest)
        if start and any("transit" in g.text.lower() for g in left):    # all of it in one go, or nothing
            here = left if place == start else []
        else:
            here = [g for g in left if self.is_here(g, quest, place)
                    and (g.raw["type"] != "shoot" or self.kill_rate(g, place, o) > 0.02)]
            for g in list(here):
                dear = self.dear_key(quest, place, g, o)
                if dear:
                    self.locked[quest.id] = dear
                    here.remove(g)
            ids = {g.id for g in here}      # an item must be found before it is placed
            here = [g for g in here if g.raw["type"] != "plantQuestItem" or not any(
                p.raw["type"] == "findQuestItem" and p.raw.get("questItem") == g.raw.get("questItem")
                and p.id not in ids for p in left)]
            if all(g.raw["type"] == "extract" for g in here) and len(here) < len(left):
                here = []                   # leaving is the last thing, not a reason to go
        job = None
        if here:
            known, spots, minutes = self.places_of(quest, place), [], 0
            for g in here:
                kind = g.raw["type"]
                minutes += MINUTES.get(kind, 1) * max(1, len(known.get(g.id, ())) if kind == "findQuestItem" else 1)
                if g.id in known:
                    spots += known[g.id]
                elif kind not in ("shoot", "extract"):
                    minutes += SEARCH
            job = Job(quest, here, spots, [g for g in here if g.raw["type"] == "shoot"],
                      minutes + NEXT_MAP * bool(start), len(here) == len(left))
        self.job_cache[key] = job
        return job

    # ---- one raid
    @staticmethod
    def fits(job, guns, clothes, hours):
        """Whether a quest can be done with the gear and time of the others.
        -> (guns, clothes, hours) with it, or None"""
        guns, clothes = list(guns), list(clothes)
        for g in job.goals:
            h = hours_of(g)
            if h is not None:
                hours = h if hours is None else hours & h
                if not hours:
                    return None
            use = frozenset(g.raw.get("usingWeapon") or ())
            if use:
                n = next((n for n, (ids, _) in enumerate(guns) if ids & use), None)
                if n is not None:
                    guns[n] = guns[n][0] & use, guns[n][1] + [job.quest] * (job.quest not in guns[n][1])
                elif len(guns) < GUNS:
                    guns.append((use, [job.quest]))
                else:
                    return None
            wear = [frozenset(x["id"] for x in s) for s in g.raw.get("wearing") or []]
            ban = {x["id"] if isinstance(x, dict) else x for x in g.raw.get("notWearing") or []}
            if wear or ban:
                for other, others_ban in clothes:
                    if wear and other and not set(wear) & set(other):
                        return None
                    if wear and all(s & others_ban for s in wear) or other and all(s & ban for s in other):
                        return None
                clothes.append((wear, ban))
        return guns, clothes, hours

    def raid(self, state, place, o, path):
        """The best use of one raid on this map, or None."""
        jobs = [j for i in state.active if i in self.by_id and o.pins.get(i) != -1
                and (j := self.job(self.by_id[i], place, state.steps, o))]
        closed = place in self.entry or not self.book.places[place].exits
        if not jobs or closed and not any(place in j.quest.maps for j in jobs):
            return None                     # a keycard only for kills that count anywhere is a waste
        jobs.sort(key=lambda j: j.quest.id)
        key = place, tuple((j.quest.id, len(j.goals), tuple(round(state.count.get(g.id, 0), 2) for g in j.kills))
                           for j in jobs), frozenset(g.id for j in jobs for g in j.goals)
        if key not in self.raid_cache:
            self.raid_cache[key] = self.choose(state, place, jobs, o, path)
        return self.raid_cache[key]

    def choose(self, state, place, jobs, o, path):
        spot = self.book.places[place]
        exits = [s for n, s in spot.exits if not planner.SPECIAL_EXIT.search(n)] or [s for _, s in spot.exits]
        speed, limit = PACES.get(o.pace, 2) * 60 / DETOUR, max(12, (spot.minutes or 40) * USABLE)
        out = lambda p: min((distance(p, e) for e in exits), default=0)
        fight = 0.8 * (o.pmcs + (o.scavs if place in self.scavs else 0))
        worth = {j.quest.id: self.value(j.quest, o, path) for j in jobs}

        def share(job, guns):
            """-> part of the quest's remaining raid work done here, whether that is all of it, {goal: amount}"""
            total = done = 0
            amounts, all_done = {}, job.whole
            here = {g.id for g in job.goals}
            for g in self.raid_goals(job.quest):
                if g.id in state.steps:
                    continue
                weight = {"shoot": 2, "extract": 0.3}.get(g.raw["type"], 1)
                total += weight
                if g.id not in here:
                    continue
                if g.raw["type"] == "shoot":
                    left = max(0.01, count_of(g) - state.count.get(g.id, 0))
                    n = self.kill_rate(g, place, o) if not self.chain(job.quest) else left
                    if g.raw.get("usingWeapon"):
                        n /= max(1, len(guns))
                    amounts[g.id] = min(left, n)
                    done += weight * min(1, n / left)
                    all_done &= n >= left - 1e-6
                else:
                    amounts[g.id] = count_of(g)
                    done += weight
            return done / total if total else 0, all_done, amounts

        def gain(job, guns):
            part, everything, _ = share(job, guns)
            ready = everything * (0.4 if self.missing(job.quest, o, state.steps) else 1)
            return worth[job.quest.id] * (0.45 * part + 0.55 * ready)

        def detour(route, spots):
            """Metres that these places add, each put where it costs the least. -> metres, new route"""
            route, extra = list(route), 0
            for p in spots:
                if not route:
                    route, extra = [p], extra + SPAWN + out(p)
                    continue
                options = [(distance(p, route[0]), 0),
                           (distance(route[-1], p) + out(p) - out(route[-1]), len(route))]
                options += [(distance(a, p) + distance(p, b) - distance(a, b), n)
                            for n, (a, b) in enumerate(zip(route, route[1:]), 1)]
                more, n = min(options)
                route.insert(n, p)
                extra += max(0, more)
            return extra, route

        chosen, route, minutes = [], [], 0
        gear = [], [], None
        special = {j.quest.id for j in jobs if self.book.gear(j.quest, place, state.steps)}       # one of these in a raid
        left = list(jobs)
        while left and len(chosen) < o.most:
            best = None
            taken = any(j.quest.id in special for j in chosen)
            for j in left:
                new = self.fits(j, *gear)
                if new is None or taken and j.quest.id in special:
                    continue
                metres, way = detour(route, j.spots)
                hunt = 0
                if j.kills and not any(c.kills for c in chosen):
                    hunt = fight
                cost = metres / speed + j.minutes + hunt
                if chosen and minutes + cost > limit:
                    continue
                first = o.pins.get(j.quest.id) == 1
                score = first, gain(j, new[0]) / (cost + 1.5)
                if best is None or score > best[0]:
                    best = score, j, new, way, cost
            if best is None:
                break
            _, j, gear, route, cost = best
            chosen.append(j)
            left.remove(j)
            minutes += cost
        if not chosen:
            return None

        raid = Raid(place, [j.quest for j in chosen], minutes, guns=[g for g in gear[0]], hours=gear[2],
                    steps=state.steps, chains=[j.quest for j in chosen if self.chain(j.quest)])
        for j in chosen:
            part, everything, amounts = share(j, gear[0])
            raid.gain += gain(j, gear[0])
            raid.done.update(amounts)
            for g in j.kills:
                left_now = count_of(g) - state.count.get(g.id, 0)
                raid.kills.append((j.quest, g, left_now, amounts.get(g.id, 0)))
            if everything and not self.missing(j.quest, o, state.steps):
                raid.finishes.append(j.quest)
            elif everything:
                raid.hand_in.append(j.quest)
            else:
                open_ = [g for g in self.raid_goals(j.quest) if g.id not in state.steps and not (
                    g.id in amounts and state.count.get(g.id, 0) + amounts[g.id] >= count_of(g) - 1e-6)]
                kills = sum(count_of(g) - state.count.get(g.id, 0) - amounts.get(g.id, 0) for g in open_)
                if any(g.raw["type"] != "shoot" for g in open_):
                    text = f"{len(open_)} step{'s' * (len(open_) != 1)} left"
                elif kills < 1:
                    text = "may take a few tries"
                else:
                    text = f"about {math.ceil(kills)} kill{'s' * (math.ceil(kills) != 1)} left"
                raid.moves.append((j.quest, text))
        return raid

    def recommend(self, place, active, done, steps, o):
        """What you can really get done in one raid on this map. -> Raid, None when there is nothing to do"""
        self.raid_cache, self.job_cache, self.open_cache, self.locked = {}, {}, {}, {}
        active = frozenset(i for i in active if i in self.by_id)
        full = {g.id for i in active for g in self.by_id[i].goals
                if g.raw["type"] == "shoot" and o.counts.get(g.id, 0) >= count_of(g)}
        past = frozenset(self.finished_before(active, done))
        path = self.path_to(o.goal, past) if o.focus == "Aim for one quest" else []
        state = State(active, past, frozenset(steps) | full, dict(o.counts))
        pins, best = dict(o.pins), None
        for _ in range(len(active) + 1):
            raid = self.raid(state, place, replace(o, pins=pins), path)
            if not raid:
                break
            best = raid
            slow = [q for q, _ in raid.moves if pins.get(q.id) != 1 and not self.moves_on(q, raid)]
            if not slow:
                break
            pins.update({q.id: -1 for q in slow})       # their place is for something that you can get done
            self.raid_cache = {}
        return best

    @staticmethod
    def moves_on(quest, raid):
        """Whether a raid that does not finish a quest still brings it a good bit further"""
        kills = {g.id: left for q, g, left, _ in raid.kills if q is quest}
        return any(n / kills[i] >= WORTH_IT if i in kills else True for i, n in raid.done.items()
                   if any(g.id == i for g in quest.goals))

    def play(self, state, raid, o):
        """How things stand after a raid."""
        count, steps = dict(state.count), set(state.steps)
        goals = {g.id: g for q in raid.quests for g in q.goals}
        for i, n in raid.done.items():
            count[i] = count.get(i, 0) + n
            if goals[i].raw["type"] != "shoot" or count[i] >= count_of(goals[i]) - 1e-6:
                steps.add(i)
        won = frozenset(q.id for q in raid.finishes)
        active, past, opens = state.active - won, state.past | won, []
        if won:
            key = won, state.active, state.past
            if key not in self.open_cache:
                self.open_cache[key] = self.book.unlocked(won, state.active, state.past, o.level)
            found, failed = self.open_cache[key]
            opens = [(q, note) for q, sure, note in found if sure]
            active = (active | {q.id for q, _ in opens}) - {q.id for q in failed}
        raid = Raid(**{**raid.__dict__, "opens": opens, "steps": state.steps})
        n = len(state.raids)
        return State(active, past, frozenset(steps), count, [*state.raids, raid],
                     state.gain + raid.gain * 0.93 ** n, state.minutes + raid.minutes + BETWEEN)

    # ---- all raids
    def route(self, active, done, steps, o):
        """Your quests -> Route"""
        self.raid_cache, self.job_cache, self.open_cache, self.locked = {}, {}, {}, {}
        active = frozenset(i for i in active if i in self.by_id)
        past = frozenset(self.finished_before(active, done))
        path = self.path_to(o.goal, past) if o.focus == "Aim for one quest" else []
        # steps only count as finished when they are ticked; a full count is as good
        full = {g.id for i in active for g in self.by_id[i].goals
                if g.raw["type"] == "shoot" and o.counts.get(g.id, 0) >= count_of(g)}
        beam = [State(active, past, frozenset(steps) | full, dict(o.counts))]
        maps = [p for p in self.book.places if p not in o.avoid]
        others = []
        for n in range(o.raids):
            new = []
            for s in beam:
                options = [r for p in maps if (r := self.raid(s, p, o, path)) and r.gain > 0.01]
                options.sort(key=lambda r: -r.gain / math.sqrt(r.minutes + BETWEEN))
                if n == 0:
                    top = options[0].gain / math.sqrt(options[0].minutes + BETWEEN) if options else 1
                    others = [(r.place, r.gain / math.sqrt(r.minutes + BETWEEN) / top) for r in options]
                    if o.first in {r.place for r in options}:
                        options = [r for r in options if r.place == o.first]
                new += [self.play(s, r, o) for r in options[:WIDTH + 1]]
            if not new:
                break
            seen, beam = set(), []
            for s in sorted(new, key=lambda s: -s.rank):
                key = s.active, s.steps, frozenset((k, round(v, 1)) for k, v in s.count.items())
                if key not in seen:         # the same raids in another order: the better one is enough
                    seen.add(key)
                    beam.append(s)
                if len(beam) == WIDTH:
                    break
        raids = beam[0].raids
        won = [q.id for r in raids for q in r.finishes]
        values = {i: self.value(self.by_id[i], o, path) for i in active}
        top = max((v for i, v in values.items() if o.pins.get(i) != 1), default=1) or 1
        worth = {i: -1 if o.pins.get(i) == -1 else min(100, round(100 * v / top)) for i, v in values.items()}
        return Route(raids, others, worth, [self.by_id[i] for i in path], self.path_note(path, active, past, o),
                     self.left_out(active, beam[0].steps, maps, o), beam[0].minutes, sum(self.xp.get(i, 0) for i in won), sum(self.money.get(i, 0) for i in won))

    def left_out(self, active, steps, maps, o):
        """Quests with raid work that no raid can have, and why. steps: how things stand after the raids"""
        out = []
        for i in active:
            q = self.by_id[i]
            if o.pins.get(i) == -1 or all(g.id in steps for g in self.raid_goals(q)) \
                    or any(self.job(q, p, steps, o) for p in maps):
                continue
            if i in self.locked:
                out.append((q, "needs {} ({:,} ₽)".format(*self.locked[i])))
            elif any(self.job(q, p, steps, o) for p in o.avoid if p in self.book.places):
                out.append((q, "only on a map you avoid"))
            else:
                out.append((q, "nobody it asks for is known to be on its maps"))
        return sorted(out, key=lambda x: x[0].name)

    def path_note(self, path, active, past, o):
        if o.focus != "Aim for one quest":
            return ""
        if o.goal not in self.by_id:
            return "Choose the quest you want to get to."
        if not path:
            return "You already finished this quest."
        if not set(path) & active:
            q = self.by_id[path[0]]
            return f"None of the quests you ticked leads there. It starts with “{q.name}” from {q.trader}: " \
                   "tick it in Maps if you have it."
        return ""

    def why(self, quest, o, path=()):
        """A few words on what makes a quest worth doing."""
        out, n = [], len(self.later[quest.id])
        if o.pins.get(quest.id) == 1:
            out.append("you want it first")
        if quest.id in path:
            out.append("leads to your goal")
        if n:
            out.append(f"{n} later quest{'s wait' if n != 1 else ' waits'} for it")
        if quest.id in self.special:
            out.append("unlocks a trader or map")
        if self.xp.get(quest.id, 0) >= 25000:
            out.append(f"{self.xp[quest.id]:,} XP")
        if not self.raid_goals(quest):
            out.append("not done in raids")
        if self.chain(quest):
            out.append("needs several maps in one raid")
        return ", ".join(out)

    # ---- one raid in detail
    def detail(self, raid, wanted, o):
        """The real route and what to look out for on it.
        wanted: {item id: name} you must find in raid. -> Plan, minutes, [(name, [stops])], [(boss, chance, [stops])]"""
        plan = self.book.plan(raid.place, {q.id for q in raid.quests}, raid.steps)
        loot = {}
        for i, name in wanted.items():
            near, chance = set(), 0
            for spot, c in self.loot.get(i, {}).get(raid.place, {}).items():
                stops = [n for n, s in enumerate(plan.stops, 1) if distance(s.spot, spot) < 45]
                if stops:
                    near.add(min(stops, key=lambda n: distance(plan.stops[n - 1].spot, spot)))
                    chance += c
            if near:
                old = loot.get(name, (set(), 0))
                loot[name] = old[0] | near, old[1] + chance
        loot = [(name, sorted(near)) for name, (near, _) in sorted(loot.items(), key=lambda x: -x[1][1])][:8]
        bosses = []
        for mob, (chance, spots, _) in self.bosses[raid.place].items():
            near = [n for n, s in enumerate(plan.stops, 1) if any(distance(s.spot, p) < 90 for p in spots)]
            if near and mob.startswith("boss") and chance >= 0.05:
                bosses.append((self.mobs.get(mob, mob), chance, near))
        length = SPAWN + plan.length if plan.stops else 0
        jobs = [j for q in raid.quests if (j := self.job(q, raid.place, raid.steps, o))]
        minutes = length * DETOUR / PACES.get(o.pace, 2) / 60 + sum(j.minutes for j in jobs)
        if any(j.kills for j in jobs):
            minutes += 0.8 * (o.pmcs + (o.scavs if raid.place in self.scavs else 0))
        return plan, minutes, loot, sorted(bosses, key=lambda b: -b[1])

    # ---- things to get
    def needs(self, active, steps, o, market=None):
        """-> [Need] for your quests, and for the ones that come right after them"""
        items = {i.id: i for i in market.items} if market else {}
        found = {}

        def price(ids, count):
            costs = [items[i].flea for i in ids if i in items and items[i].flea]
            return min(costs) * count if costs else None

        def add(kind, ids, count, quest, goals):
            n = found.setdefault((kind, frozenset(ids)), Need(kind, self.book.any_of(ids), list(ids), 0, [], []))
            n.count = max(n.count, count) if kind == "key" else n.count + count
            if quest.name not in n.quests:
                n.quests.append(quest.name)
            n.goals += [g for g in goals if g not in n.goals]

        mine = [self.by_id[i] for i in active if i in self.by_id and o.pins.get(i) != -1]
        soon = {i for q in mine for i in self.children.get(q.id, ())} - set(active)
        for q, now in [(q, True) for q in mine] + [(self.by_id[i], False) for i in sorted(soon)]:
            if now:
                opened = set()
                for g in q.goals:
                    if g.id not in steps:
                        for ids in g.raw.get("requiredKeys") or []:
                            ids = ids if isinstance(ids, list) else [ids]
                            opened.update(ids)
                            add("key", ids, 1, q, sorted(ids))
                left = [g for g in self.raid_goals(q) if g.id not in steps]
                for m, ids in q.keys:
                    if ids and not opened & set(ids) and any(not g.raw.get("maps") or m in g.raw["maps"] for g in left):
                        add("key", ids, 1, q, sorted(ids))
            for g in q.goals:
                ids = [i for i in g.raw.get("items") or [] if i not in MONEY]
                if g.id in steps or not ids or g.raw.get("optional"):
                    continue
                if g.raw["type"] == "giveItem":
                    fir = found_in_raid(g)
                    if now:
                        add("find" if fir else "buy", ids, count_of(g), q, [g.id])
                    elif fir:           # things you can buy when the time comes are no reason to keep them
                        add("later", ids, count_of(g), q, [g.id])
        for (kind, _), n in found.items():
            if kind in ("key", "buy"):          # the others only count when you find them yourself
                n.price = price(n.ids, n.count)
            if kind in ("find", "later") and len(n.ids) <= 12:
                spots = {}
                for i in n.ids:
                    for place, at in self.loot.get(i, {}).items():
                        spots[place] = spots.get(place, 0) + len(at)
                n.where = ", ".join(f"{p} ({k} spot{'s' * (k != 1)})" for p, k in
                                    sorted(spots.items(), key=lambda x: -x[1])[:3])
        return sorted(found.values(), key=lambda n: (("key", "buy", "find", "later").index(n.kind),
                                                     -len(n.quests), n.text))

    def without_raid(self, active, steps, o, market=None):
        """Quests that need no raid any more. -> [(quest, what is left, price or None)]"""
        items = {i.id: i for i in market.items} if market else {}
        out = []
        for i in active:
            q = self.by_id.get(i)
            if not q or any(g.id not in steps for g in self.raid_goals(q)):
                continue
            left = [g for g in required(q) if g.id not in steps and not (
                g.raw["type"] == "findItem" and any(p.raw["type"] == "giveItem" and p.raw.get("items") == g.raw.get("items")
                                                    for p in q.goals))]
            cost = 0
            for g in left:
                costs = [items[k].flea for k in g.raw.get("items") or [] if k in items and items[k].flea]
                if g.id in o.have or g.raw["type"] == "giveQuestItem":
                    continue
                if g.raw["type"] != "giveItem" or found_in_raid(g) or not costs:
                    cost = None
                    break
                cost += min(costs) * count_of(g)
            out.append((q, left, cost))
        return sorted(out, key=lambda x: (x[2] is None, x[2] or 0, x[0].name))
