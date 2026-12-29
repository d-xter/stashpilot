"""Current quests that tarkov.dev does not have yet, read from their wiki pages.

The wiki gives no coordinates. A place is only known when the text names an exit or a transit.
"""
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import prices
from .keys import WIKI

LINK = re.compile(r"\[\[([^\]|#]+)(#[^\]|]*)?(?:\|([^\]]*))?\]\]")
DAY = 24 * 3600
COLORS = ("red", "green", "yellow", "blue")


def norm(name):
    """Quest names compared without case, punctuation or a (BEAR) at the end."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r" \((?:bear|usec|quest)\)", "", name.lower()))


def ask(**what):
    return json.loads(prices.fetch(WIKI + urllib.parse.urlencode(
        dict(action="query", format="json", formatversion=2, **what))))


def members(category):
    out, more = [], {}
    while True:
        r = ask(list="categorymembers", cmtitle="Category:" + category, cmtype="page", cmlimit=500, **more)
        out += [m["title"] for m in r["query"]["categorymembers"]]
        if "continue" not in r:
            return out
        more = {"cmcontinue": r["continue"]["cmcontinue"]}


def pages(known):
    """-> {title: wiki text} of the quests that are not in known and not over. Kept for a day."""
    f = prices.CACHE / "maps" / "quests_wiki_pages.json"
    saved = json.loads(f.read_bytes()) if f.exists() else {"titles": [], "text": {}}
    try:
        fresh = f.exists() and time.time() - f.stat().st_mtime < DAY
        titles = saved["titles"] if fresh else members("Quests")
        want = [t for t in titles if norm(t) not in known]
        text = dict(saved["text"]) if fresh else {}
        todo = [t for t in want if t not in text]
        parts = [todo[n:n + 50] for n in range(0, len(todo), 50)]
        with ThreadPoolExecutor(4) as pool:
            for r in pool.map(lambda p: ask(prop="revisions", rvprop="content", rvslots="main",
                                            titles="|".join(p)), parts):
                for p in r["query"]["pages"]:
                    page = p["revisions"][0]["slots"]["main"]["content"] if p.get("revisions") else ""
                    # quests that are over stay in the list, so they are not asked for again
                    text[p["title"]] = "" if "{{historical content" in page.lower() else page
        if todo or not fresh:
            prices.save_atomic(f, json.dumps({"titles": titles, "text": text}).encode())
    except Exception:
        if not saved["text"]:
            raise
        text = saved["text"]                # offline: the last known ones
    return {t: x for t, x in text.items() if x and norm(t) not in known}


def field(page, name):
    m = re.search(rf"^\|\s*{name}\s*=(.*)$", page, re.M)
    return [l[1].strip() for l in LINK.finditer(m[1])] if m else []


def plain(line):
    line = LINK.sub(lambda m: m[3] or m[1], line)
    line = re.sub(r"<[^>]+>|'{2,}|\{\{[^}]*\}\}", "", line)
    return " ".join(line.lstrip("*").split())


def goal(line, places, exits, items, area=(), sides=()):
    """One objective in the form tarkov.dev uses. places: {map name: ids}, exits: {map name:
    [(name, spot)]}, items: {item name in lower case: id}, area: maps the quest is about,
    sides: [(map, where its transit leads)] that the guide on the page describes"""
    text = plain(line)
    low = re.sub(r"^\(optional\) ", "", text.lower())
    found = list(LINK.finditer(line))
    links = [m[1].strip() for m in found]
    leads = {m[1].strip() for m in found if re.match(r" transit", line[m.end():])}  # "the Woods transit on Reserve"
    maps = [n for n in links if n in places and n not in leads] or [
        n for n in places if re.search(rf"\b(?:on|in|at|from) {re.escape(n)}\b", text)]
    way = re.search(r"\btransit from (.+?) to ", text)
    if way and way[1] in places:
        maps = [way[1]]                     # the other one is where it leads
    pair = maps[:2] if "between" in low and "transit" in low and len(maps) == 2 else []
    if pair:                                # a transit has two ends: the guide tells which one is meant
        maps = [n for n in pair if (n, pair[1 - pair.index(n)]) in sides] or [
            n for n in pair if n in area] or pair
    maps = list(dict.fromkeys(maps))
    ids = [items[n.lower()] for n in links if n.lower() in items]
    count = re.match(r"(?:\S+ ){1,3}?(\d+)\b", low)
    o = {"type": "other", "count": 1, "optional": "(optional)" in text.lower(), "maps": [i for n in maps for i in places[n]]}
    if re.match(r"hand over|give ", low):
        o.update(type="giveItem", items=ids)
    elif re.match(r"(?:after that, )?(?:survive|extract|use the transit|escape)", low):
        o.update(type="extract", exitName="wiki")
    elif re.match(r"(?:locate and )?(?:eliminate|neutralize|kill)", low):
        o.update(type="shoot")
    elif "ms2000" in low or low.startswith("mark"):
        o.update(type="mark", markerItem=next(iter(ids), items.get("ms2000 marker")))
    elif re.match(r"plant|stash|hide|place|install|leave", low):
        o.update(type="plantItem" if ids else "visit", items=ids[:1])
        o["count"] = int(count[1]) if count and int(count[1]) < 20 else 1
    elif "flare" in low and re.match(r"launch|fire|use|shoot|signal", low):
        color = next((c for c in COLORS if c in low), None)
        o.update(type="useItem", useAny=ids or [i for n, i in items.items() if color and
                 n.startswith("rsp-30") and f"({color})" in n])
    elif re.match(r"find|obtain|locate and obtain", low):
        o.update(type="findItem", items=ids)
    elif maps:
        o.update(type="visit")
    if o["type"] in ("plantItem", "useItem", "visit", "mark", "findItem"):
        o["zones"] = [{"id": name, "map": i, "position": dict(zip("xyz", spot))}
                      for n in maps for name, spot in exits.get(n, []) for i in places[n]
                      if (name.startswith("Transit to ") and (f"{name[11:].lower()} transit" in low
                                                              or name[11:] in pair))
                      or (not name.startswith("Transit") and re.search(rf"\b{re.escape(name.lower())} e(?:xit|xtract)", low))]
        if o["zones"] and o["type"] == "findItem":
            o["type"] = "visit"
    return text, o


def chain(page):
    """What comes before and after a quest according to its page."""
    m = re.search(r"^\|\s*previous\s*=(.*)$", page, re.M)
    text = m[1] if m else ""
    before, either = [], re.search(r"\bor\b", LINK.sub("", text))
    for l in LINK.finditer(text):
        if not l[2]:                    # with a # it points to a list of other requirements
            before.append(([l[1].strip()], bool(re.search(r"accept\s*$", text[:l.start()], re.I))))
    if either and before:
        before = [([n for names, _ in before for n in names], any(a for _, a in before))]
    return before, field(page, "leads to")


def missing(known, places, exits, items):
    """-> [(trader, quest, maps, [(text, objective)], before, after)] for current quests that are not in known.
    Arena quests are left out: they are not done in raids.
    before: [([quest names of which one is enough], accepted is enough)], after: quest names"""
    out = []
    for name, page in pages(known).items():
        area = field(page, "location")
        goals = re.search(r"^==\s*Objectives\s*==\s*$(.*?)(?=^==[^=]|\Z)", page, re.M | re.S)
        lines = [l for l in goals[1].splitlines() if re.match(r"\*+\s*\S", l)] if goals else []
        if not lines or "Arena" in area or any("[[Arena" in l for l in lines):
            continue
        sides = re.findall(r"^===\s*\[\[([^\]|]+)\]\] to \[\[([^\]|]+)\]\] transit", page, re.M)
        maps = [n for n in dict.fromkeys(area) if n in places]
        out.append((next(iter(field(page, "given by")), "?"), name, maps,
                    [goal(l, places, exits, items, maps, sides) for l in lines],
                    *chain(page)))
    return out
