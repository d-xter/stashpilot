"""What each key is for: map, loot behind the lock and quests.

Maps and quests come from json.tarkov.dev, places and loot from the Escape from Tarkov Wiki.
"""
import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field

from . import prices

WIKI = "https://escapefromtarkov.fandom.com/api.php?"
WIKI_TTL, API_TTL = 7 * 24 * 3600, 24 * 3600
# variants of a map that share its doors
SAME_MAP = {"Night Factory": "Factory", "Ground Zero 21+": "Ground Zero",
            "Ground Zero Tutorial": "Ground Zero", "The Lab (Dark)": "The Lab"}
SHORT_MAP = {"Streets of Tarkov": "Streets", "The Lab": "Labs", "The Labyrinth": "Labyrinth"}
GOOD, SOME = 5, 2       # loot score: worth a trip | better than nothing

# what a line of the wiki's loot list is worth; the first match counts
WORTH = [
    (r"very rare|marked room|ledx|graphics card|bitcoin|keycard|intelligence folder|virtex|"
     r"military cofdm|tetriz|colou?red", 4),
    (r"weapon (?:box|crate)|weapons? case|safe\b|grenade box", 2),
    (r"medcase|medbag|cash register|(?:technical|ration|medical) supply|bank safe|weapon (?:rack|locker|spawn)", 1.5),
    (r"sports? bag|duffle|toolbox|pc block|ammo|wooden crate|buried|cache|ground", 1),
    (r"jacket|drawer|filing cabinet|dead scav|suitcase|plastic", 0.5),
    (r"spawn", 1),
]
LOOSE = [(r"valuables", 3), (r"weapons\b|keycard|containers", 2),
         (r"medical suppl|electronics|currency|roubles|stimul|keys", 1.5),
         (r"weapon mods|weapon parts|ammunition|ammo|medical|meds|gear|armor|tools|energy|"
          r"building|other", 0.5)]
NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "multiple": 3, "several": 3}


def short_maps(maps):
    """For the small label on a key"""
    names = [SHORT_MAP.get(m, m) for m in maps]
    return names[0] + (f" +{len(names) - 1}" if names[1:] else "") if names else "No map"


@dataclass
class KeyInfo:
    maps: list = field(default_factory=list)
    opens: str = ""         # one sentence: which door, where
    loot: str = ""          # what is behind it
    score: float = 0
    quests: list = field(default_factory=list)
    use: str = "unknown"    # loot | both | quest | access | poor | nolock | unknown

    @property
    def label(self):
        return {"loot": "Good loot" if self.score >= GOOD else "Some loot", "both": "Loot + quest",
                "quest": "Quest", "access": "Exit / access", "poor": "Poor loot",
                "nolock": "Opens nothing", "unknown": "No info"}[self.use]

    @property
    def map_text(self):
        return ", ".join(self.maps) or ("None" if self.use == "nolock" else "Unknown")

    @property
    def map_short(self):
        return short_maps(self.maps)


def _values(x):
    return list(x.values()) if isinstance(x, dict) else x or []


def _wiki_pages(titles):
    """-> {title: wikitext}. Asks for 50 pages at a time, keeps the answer for a week."""
    f = prices.CACHE / "wiki_keys.json"
    saved = json.loads(f.read_bytes()) if f.exists() else {}
    if saved and time.time() - f.stat().st_mtime < WIKI_TTL and set(titles) <= set(saved):
        return saved, False
    try:
        out = dict.fromkeys(titles, "")
        for n in range(0, len(titles), 50):
            part = titles[n:n + 50]
            q = json.loads(prices.fetch(WIKI + urllib.parse.urlencode(dict(
                action="query", prop="revisions", rvprop="content", rvslots="main", format="json",
                formatversion=2, redirects=1, titles="|".join(part)))))["query"]
            alias = {a["from"]: a["to"] for a in q.get("normalized", []) + q.get("redirects", [])}
            text = {p["title"]: p["revisions"][0]["slots"]["main"]["content"]
                    for p in q["pages"] if p.get("revisions")}
            for t in part:
                name = t
                for _ in range(3):
                    name = alias.get(name, name)
                out[t] = text.get(name, "")
    except Exception:
        return saved, True          # offline: last week's text is still fine
    prices.save_atomic(f, json.dumps(out).encode())
    return out, False


def _section(text, name):
    m = re.search(rf"^==\s*(?:{name})\s*==\s*$(.*?)(?=^==[^=]|^\{{\{{Navbox|^\[\[Category|\Z)", text,
                  re.M | re.S | re.I)
    return m[1] if m else ""


def _plain(text):
    text = re.sub(r"<gallery.*?</gallery>|<ref.*?</ref>|<!--.*?-->|\{\|.*?\|\}", "", text, flags=re.S)
    text = re.sub(r"\[\[(?:File|Image):[^\]]*\]\]", "", text)
    text = re.sub(r"\[\[[a-z]{2}(?:-[a-z]+)?:[^\]]*\]\]", "", text)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\{\{[^}]*\}\}|<[^>]+>|'{2,}", "", text)
    return text.replace("&nbsp;", " ")


def _lines(section):
    out = []
    for line in _plain(section).splitlines():
        line = re.sub(r"\s+", " ", line.strip().lstrip("*:#=").rstrip("=")).strip()
        if line:
            out.append(line)
    return out


def loot_score(lines):
    total = 0
    for line in lines:
        t = line.lower()
        if re.search(r"\bnothing\b|\bempty\b", t):
            continue
        m = re.search(r"\b(\d+)\s*[x×]\s", t) or re.match(r"(\d+)\s|(\w+)\s", t)
        n = min(int(m[1]) if m and (m[1] or "").isdigit() else NUMBERS.get(m[m.lastindex], 1) if m else 1, 4)
        if "loose loot" in t:
            total += 0.5 + sum(v for p, v in LOOSE if re.search(p, t)) \
                + (4 if "very rare" in t else 0)
        else:
            worth = next((v for p, v in WORTH if re.search(p, t)), 0)
            total += n * worth or max((v for p, v in LOOSE if re.search(p, t)), default=0)
    return total


class KeyGuide:
    def __init__(self, market):
        self.mode, self.failed = market.mode, False
        failed = []
        load = lambda p: prices._load(f"{self.mode}/{p}", failed=failed, ttl=API_TTL)
        maps, map_names, tasks, task_names = (load(p) for p in ("maps", "maps_en", "tasks", "tasks_en"))
        keys = [i for i in market.items if i.is_key]
        pages, wiki_failed = _wiki_pages(sorted({i.wiki for i in keys if i.wiki}))
        self.failed = bool(failed) or wiki_failed

        locks, known, entry = {}, {}, set()     # entry: keys needed to enter a map
        for m in _values(maps["maps"]):
            name = map_names.get(m["name"], m["normalizedName"])
            name = SAME_MAP.get(name, name)
            known[name] = 1
            cards = [k if isinstance(k, str) else k["id"] for k in m.get("accessKeys") or []]
            entry.update(cards)
            for k in [x["key"] for x in m.get("locks") or [] if x.get("key")] + cards:
                locks.setdefault(k, {})[name] = 1

        quests, titles = {}, set()
        for t in _values(tasks["tasks"]):
            name = re.sub(r"\s*\[PVE ZONE\]", "", task_names.get(t["name"], t["normalizedName"]))
            titles.add(name)
            for need in t.get("neededKeys") or []:
                for k in need.get("keys") or []:
                    quests.setdefault(k, {})[name] = "opens the way"
            for o in t.get("objectives") or []:
                for group in o.get("requiredKeys") or []:
                    for k in group if isinstance(group, list) else [group]:
                        quests.setdefault(k, {})[name] = "opens the way"
                if o["type"] in ("giveItem", "plantItem") and len(o.get("items") or []) <= 3:
                    for k in o["items"]:
                        quests.setdefault(k, {}).setdefault(name, "hand in")

        self.info = {i.id: self._describe(i, pages.get(i.wiki, ""), locks.get(i.id, {}), known,
                                          quests.get(i.id, {}), titles, i.id in entry)
                     for i in keys}
        # a door whose only content is another locked door (Kiba Arms) is worth what lies there
        named = {i.name: self.info[i.id] for i in keys}
        for i in keys:
            k = self.info[i.id]
            other = re.search(r"requires (?:the |an? )?(.+? key(?:card)?)\b", k.loot)
            if k.score < SOME and other and other[1] in named:
                k.score = named[other[1]].score
                k.use = "both" if k.quests else "loot"

    @staticmethod
    def _describe(item, page, locks, known, quests, titles, entry=False):
        usage = re.search(r"\|\s*usage\s*=(.*)", page)
        usage = usage[1].strip() if usage else ""
        place = _section(page, "Lock Locations?|Location|Usage")
        linked = {m: at.start() for m in known
                  if (at := re.search(rf"\[\[{re.escape(m)}[\]|#]", usage + place))}
        k = KeyInfo(maps=sorted(linked, key=linked.get) or list(locks))     # main map first
        k.opens = " ".join(_lines(usage)) or next(iter(_lines(place)), "")
        loot = _lines(_section(page, "Behind the Locks?"))
        k.loot, k.score = "; ".join(loot).replace(":; ", ": "), loot_score(loot)
        if not loot and k.maps and item.name.lower().endswith("safe key"):
            k.loot, k.score = "The contents of a safe", 2

        names = dict(quests)
        for line in _section(page, "Quests?").splitlines():
            for name in re.findall(r"\[\[([^\]|#]+)", line):
                if name in titles or re.search(rf"(?:chapters?|quests?|tasks?)\b[^.]*\[\[{re.escape(name)}", line):
                    if ":" not in name and not re.search(r" key(?:card)?$", name):
                        name = re.sub(r" \(.*\)$", "", name)
                        names.setdefault(name, "story" if "chapter" in line else "opens the way")
        k.quests = [n + (" (hand in the key)" if how == "hand in" else
                         " (story)" if how == "story" else "") for n, how in names.items()]

        dead = re.search(r"not (?:currently )?open any", usage)
        way = re.search(r"extraction|transit|^way to|way to the|button|^the lab|area where|crane yard|"
                        r"ability to|floor where", k.loot, re.I)
        if entry or way and (k.score < GOOD or re.search("extraction", loot[0])):
            k.use = "access"
        elif k.quests:
            k.use = "both" if k.score >= GOOD else "quest"
        elif dead:
            k.use, k.maps = "nolock", []
        elif k.loot:
            k.use = "loot" if k.score >= SOME else "poor"
        return k
