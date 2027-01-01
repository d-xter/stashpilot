"""Screenshot -> identified items -> marked image.   CLI: python -m stashpilot.core.scan shot.png"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from . import needs, vision
from .keys import KeyGuide, KeyInfo, short_maps
from .prices import CACHE, MODES, Item, Market, fetch, save_atomic

ICONS = CACHE / "icons"
SMALLER = [n / 100 for n in range(70, 97, 2)]       # sizes of an item with something attached


@dataclass
class Result:
    slot: vision.Slot
    item: Item | None = None
    name_score: float = 0
    icon_score: float = 0
    verdict: str = "unknown"    # trader | flea | later | noprice | none | keep | hideout | quest | ignored | gun | unknown
    net: int | None = None
    note: str = ""
    warn: str = ""              # why the flea price may be wrong
    alts: list = field(default_factory=list)
    key: KeyInfo | None = None  # what the key is for, in the keys view
    guess: Item | None = None   # best match, even when it was not good enough
    attached: bool = False      # something is attached to it, which the price leaves out
    use: needs.Use | None = None    # what your hideout or a quest needs it for
    where: set = field(default_factory=set)     # keys view: the maps it is for, of all keys that it could be
    quests: list = field(default_factory=list)  # keys view: [(quest, "done", "mine", "new" or None if not known)]

    @property
    def quests_over(self):
        """You completed every quest that this key is for."""
        return bool(self.quests) and all(state == "done" for _, state in self.quests)

    @property
    def quest_mark(self):
        """For the views that tell what to sell. -> "Quest done", "Quest open", or "" if it is for no quest or not known"""
        states = [state for _, state in self.quests]
        return "Quest done" if self.quests_over else "Quest open" if "mine" in states or "new" in states else ""

    @property
    def key_use(self):
        """What the key is still good for: as KeyInfo.use, or "done"."""
        return {"quest": "done", "both": "loot"}.get(self.key.use, self.key.use) if self.quests_over else self.key.use

    @property
    def key_label(self):
        return {"done": "Quest done", "loot": "Good loot"}[self.key_use] if self.key_use != self.key.use else self.key.label

    @property
    def count(self):
        """Rounds in an ammo stack (1 if unreadable); 1 for everything else."""
        return self.slot.count or 1 if self.item.is_ammo else 1

    @property
    def value(self):
        """What the best trader pays for the whole stack."""
        return self.item.trader_price * self.count

    @property
    def extra(self):
        """What flea earns on top of the best trader, after the fee."""
        return None if self.net is None else self.net - self.item.trader_price

    twins: list = field(default_factory=list)   # identical items that can't be sold


# letters the reader mixes up, and Cyrillic ones that look Latin
LOOKALIKE = str.maketrans("01iqасеорхукмтвн", "ollo" + "aceopxykmtbh")


@lru_cache(maxsize=None)      # the same few thousand names are compared for every slot
def norm(s):
    s = "".join(ch for ch in s.lower() if ch.isalnum())
    return s.translate(LOOKALIKE)


def name_score(text, name, one_wide):
    t, n = norm(text), norm(name)
    if not t or not n:
        return 0
    best = fuzz.ratio(t, n)
    if one_wide and len(t) >= 7 and len(n) > len(t):      # game cuts long names off
        best = max(best, fuzz.ratio(t, n[:len(t)]) - 2)
    if len(n) >= 4 and 0 < len(t) - len(n) <= 3:          # stray artwork read as letters
        best = max(best, fuzz.ratio(t[-len(n):], n) - 4)
    return best


def load_icon(item):
    f = ICONS / f"{item.id}.webp"
    if not f.exists() or f.stat().st_size == 0:
        try:
            data = fetch(item.icon, 20)
        except Exception:
            return None
        save_atomic(f, data)
    return cv2.imdecode(np.frombuffer(f.read_bytes(), np.uint8), cv2.IMREAD_COLOR)


def turned(icon, item, slot):
    """The icon as the item lies in the slot"""
    return icon if (item.w, item.h) == (slot.w, slot.h) else cv2.rotate(icon, cv2.ROTATE_90_CLOCKWISE)


def icon_score(img, slot, item, icon):
    if icon is None:
        return 0.0
    x, y, w, h = slot.rect()
    shot = img[y:y + h, x:x + w]
    if shot.shape[0] < h * 0.98 or shot.shape[1] < w * 0.98:
        return 0.0
    icon = cv2.resize(turned(icon, item, slot), (w, h), interpolation=cv2.INTER_AREA)
    k = slot.pitch / 84
    t, m, b = round(20 * k), round(6 * k), round(20 * k)   # skip name + bottom badges
    return float(cv2.matchTemplate(shot[t - 4:h - b + 4, m - 4:w - m + 4],
                                   icon[t:h - b, m:w - m], cv2.TM_CCOEFF_NORMED).max())


def fitted_score(img, slot, item, icon):
    """The game draws an item smaller when something is attached to it, like a sight on top of a scope.
    -> (icon score at the size that fits best, that size)"""
    x, y, w, h = slot.rect()
    if icon is None or y + h > img.shape[0] or x + w > img.shape[1]:
        return 0.0, 1
    k = slot.pitch / 84
    t, m, b = round(20 * k), round(6 * k), round(20 * k)
    area = img[y + t - 4:y + h - 2, x + 2:x + w - 2]
    art = cv2.resize(turned(icon, item, slot), (w, h), interpolation=cv2.INTER_AREA)[t:h - b, m:w - m]
    return max((float(cv2.matchTemplate(area, cv2.resize(art, None, fx=size, fy=size, interpolation=cv2.INTER_AREA),
                                        cv2.TM_CCOEFF_NORMED).max()), size) for size in SMALLER)


def prefer(img, slot, a, b, icon_a, icon_b, size=1):
    """How much better the picture fits item a than b, judged only where their icons differ. size: from fitted_score"""
    if icon_a is None or icon_b is None:
        return 0.0
    x, y, w, h = slot.rect()
    k = slot.pitch / 84
    t, m, e = round(20 * k), round(6 * k), round(20 * k)
    shot = img[y + t - 4:y + h - e + 4, x + m - 4:x + w - m + 4]
    icons = [cv2.resize(turned(i, item, slot), (w, h), interpolation=cv2.INTER_AREA)[t:h - e, m:w - m]
             for item, i in ((a, icon_a), (b, icon_b))]
    if size != 1:
        shot = img[y + t - 4:y + h - 2, x + 2:x + w - 2]
        icons = [cv2.resize(i, None, fx=size, fy=size, interpolation=cv2.INTER_AREA) for i in icons]
    differ = np.abs(icons[0].astype(int) - icons[1]).max(2) > 12
    if differ.sum() < 40 or shot.shape[0] < icons[0].shape[0] or shot.shape[1] < icons[0].shape[1]:
        return 0.0
    fits = []
    for i in icons:
        _, _, _, (cx, cy) = cv2.minMaxLoc(cv2.matchTemplate(shot, i, cv2.TM_CCOEFF_NORMED))
        part = shot[cy:cy + i.shape[0], cx:cx + i.shape[1]]
        fits.append(np.corrcoef(part[differ].ravel(), i[differ].ravel())[0, 1])
    return float(np.nan_to_num(fits[0] - fits[1]))


class Scanner:
    def __init__(self, mode="regular"):
        self.reader = vision.Reader()
        self.set_mode(mode)

    def set_mode(self, mode):
        self.set_market(Market(mode))

    def set_market(self, market, results=()):
        """Use other prices; items already recognised in results get them too."""
        self.market = market
        new = {i.id: i for i in market.items}
        for r in results:
            r.item = r.item and new.get(r.item.id, r.item)
            r.guess = r.guess and new.get(r.guess.id, r.guess)
            r.alts = [new.get(a.id, a) for a in r.alts]
        # recognised by picture: dogtags show a player's name, cash is easy to tell
        self.by_picture = [i for i in self.market.items if (i.w, i.h) == (1, 1) and
                           (i.is_dogtag or i.slug in ("roubles", "euros", "dollars"))]

    def candidates(self, img, s):
        if not s.text.strip():
            return []
        least = 40 if s.cut_top else 70     # half-hidden names read badly; the picture decides
        out = []
        for i in self.market.items:
            fits = (i.w, i.h) in ((s.w, s.h), (s.h, s.w))
            if s.cut_bottom:
                fits = i.w == s.w and i.h >= s.h or i.h == s.w and i.w >= s.h
            if i.is_gun:                      # attachments change a gun's size
                fits = s.w >= 2 or fits
            if fits and (n := name_score(s.text, i.short, s.w == 1)) >= least:
                out.append((n, i))
        out.sort(key=lambda c: -c[0])
        out = [c for c in out if c[0] >= out[0][0] - 15][:40]
        if (s.w, s.h) == (1, 1) and not s.cut_bottom:   # dogtags show the player's name
            known = {i.id for _, i in out}
            if any(i.is_ammo for _, i in out) or vision.has_ammo_color(img, s):     # M61/M62, BS/BT…: let the picture object
                t = norm(s.text)
                near = [i for i in self.market.items if i.is_ammo and i.id not in known
                        and Levenshtein.distance(t, norm(i.short)) == 1]
                out += [(name_score(s.text, i.short, True), i) for i in near]
                known |= {i.id for i in near}
            out += [(0, d) for d in self.by_picture if d.id not in known]
        return out

    def scan(self, img, progress=lambda msg: None):
        progress("Finding items…")
        slots = vision.find_slots(img)
        progress(f"Reading {len(slots)} names…")
        self.reader.read(img, slots)
        cands = [self.candidates(img, s) for s in slots]
        self.read_counts(img, slots, cands)
        need = {i.id: i for c in cands for _, i in c}
        progress(f"Comparing icons ({len(need)})…")
        with ThreadPoolExecutor(12) as ex:
            icons = dict(zip(need, ex.map(load_icon, need.values())))
        results = [self.match(img, s, c, icons) for s, c in zip(slots, cands)]
        return self.rejoin(img, self.split_ammo(img, results, icons), icons)

    def read_counts(self, img, slots, cands):
        self.reader.read_counts(img, [s for s, c in zip(slots, cands)
                                      if any(i.is_ammo for _, i in c)])

    def split_ammo(self, img, results, icons):
        """Something covering a border (a stream overlay) can glue ammo stacks together.
        Cut unidentified pieces into single cells; keep that only if ammo turns up."""
        out = []
        for r in results:
            s = r.slot
            if r.item or not 1 < s.w * s.h <= 14:
                out.append(r)
                continue
            cells = [vision.Slot(round(s.x + a * s.pitch), round(s.y + b * s.pitch), 1, 1, s.pitch,
                                 s.cut_top and b == 0, s.cut_bottom and b == s.h - 1)
                     for b in range(s.h) for a in range(s.w)]
            cells = [c for c in cells if not vision.is_empty(img, c)]
            if not any(vision.has_ammo_color(img, c) for c in cells):
                out.append(r)
                continue
            self.reader.read(img, cells)
            cands = [self.candidates(img, c) for c in cells]
            self.read_counts(img, cells, cands)
            for c in cands:
                for _, i in c:
                    if i.id not in icons:
                        icons[i.id] = load_icon(i)
            parts = [self.match(img, c, k, icons) for c, k in zip(cells, cands)]
            good = any(p.item and p.item.is_ammo and p.icon_score >= 0.7 for p in parts)
            out += parts if good else [r]
        return out

    def rejoin(self, img, results, icons):
        """Artwork can look like a border and split one item into pieces. Try joining
        unidentified pieces with their neighbours; keep a join only if it matches an item."""
        if not results:
            return results
        p = results[0].slot.pitch
        starts, cell, box = [], {}, []      # every open container has its own grid, that starts somewhere else
        for n, r in enumerate(results):
            for g, (x0, y0) in enumerate(starts):
                c, t = (r.slot.x - x0) / p, (r.slot.y - y0) / p
                if max(abs(c - round(c)), abs(t - round(t))) * p <= 2.5:
                    c, t = round(c), round(t)
                    break
            else:
                g, c, t = len(starts), 0, 0
                starts.append((r.slot.x, r.slot.y))
            w, h = r.slot.w, r.slot.h
            box.append((g, c, t, w, h))
            cell.update({(g, a, b): n for a in range(c, c + w) for b in range(t, t + h)})
        weak = {n for n, r in enumerate(results) if r.item is None or r.icon_score < 0.6}
        sizes = {d for i in self.market.items if not i.is_gun
                 for d in ((i.w, i.h), (i.h, i.w)) if i.w * i.h > 1}
        joins = {}
        for n in weak:
            if results[n].item is not None:
                continue
            g, c, t, w, h = box[n]
            for W, H in sizes:
                if W < w or H < h:
                    continue
                for a in range(c + w - W, c + 1):
                    for b in range(t + h - H, t + 1):
                        parts = {cell.get((g, i, j)) for i in range(a, a + W)
                                 for j in range(b, b + H)}
                        if len(parts) > 1 and parts <= weak and \
                                sum(box[k][3] * box[k][4] for k in parts) == W * H:
                            joins[g, a, b, W, H] = parts
        if not joins:
            return results
        slots = [vision.Slot(round(starts[g][0] + a * p), round(starts[g][1] + b * p), W, H, p)
                 for g, a, b, W, H in joins]
        self.reader.read(img, slots)
        cands = [self.candidates(img, s) for s in slots]
        need = {i.id: i for c in cands for _, i in c if i.id not in icons}
        with ThreadPoolExecutor(12) as ex:
            icons.update(zip(need, ex.map(load_icon, need.values())))
        good = []
        for s, c, parts in zip(slots, cands, joins.values()):
            r = self.match(img, s, c, icons)
            if r.item and not r.item.is_gun and r.name_score >= 80 and r.icon_score >= 0.6:
                good.append((r.icon_score, len(good), r, parts))
        used = set()
        for _, _, r, parts in sorted(good, key=lambda g: g[:2], reverse=True):
            if not parts & used:
                used |= parts
                results.append(r)
        return [r for n, r in enumerate(results) if n not in used]

    def match(self, img, s, cands, icons):
        r = Result(s)
        if not cands:
            r.note = "cut off at the top" if s.cut_top else "name not recognised"
            return r
        scored = []
        for n, i in cands:
            ic = icon_score(img, s, i, icons[i.id])
            scored.append(((0.55 if i.is_dogtag else n / 100) + ic, n, ic, i))
        scored.sort(key=lambda c: -c[0])
        if not scored[0][3].sellable:       # a sellable twin (same name and picture) goes first
            top = scored[0]
            twin = next((c for c in scored[1:] if c[0] > top[0] - 0.01 and c[3].sellable
                         and c[3].short == top[3].short), None)
            if twin:
                scored.remove(twin)
                scored.insert(0, twin)
        first = scored[0][3]
        if first.is_ammo or first.is_key:   # different ones share names (BP, Safe…): compare closely
            for c in scored[1:]:
                if (c[3].is_ammo, c[3].is_key) == (first.is_ammo, first.is_key) and c[1] == scored[0][1] and c[2] > scored[0][2] - 0.1 and prefer(
                        img, s, c[3], scored[0][3], icons[c[3].id], icons[scored[0][3].id]) > 0.02:
                    scored.remove(c)
                    scored.insert(0, c)
                    break
        size, first = 1, scored[0]
        if first[2] < 0.7 and first[1] >= 90 and first[3].takes_parts and not (
                s.cut_top or s.cut_bottom or any(c[3].is_gun for c in scored if c[1] >= 85)):
            fits = [(*fitted_score(img, s, c[3], icons[c[3].id]), c) for c in scored
                    if c[1] >= first[1] - 3 and c[3].takes_parts]
            top = max(fits, key=lambda f: f[0])
            if top[0] >= 0.75:
                size, r.attached = top[1], True
                scored = sorted(((c[1] / 100 + fit, c[1], fit, c[3]) for fit, _, c in fits), key=lambda c: -c[0])
        total, r.name_score, r.icon_score, best = scored[0]
        r.guess = best
        gun = next((c for c in scored if c[3].is_gun and c[1] >= 85), None)
        if gun and r.icon_score < 0.6:
            _, r.name_score, r.icon_score, r.item = gun
            return r
        if s.cut_top:           # may be a taller item: only trust a clear picture match
            ok = r.icon_score >= 0.9
        elif s.cut_bottom:
            ok = r.name_score >= 92 and sum(c[1] >= r.name_score - 3 for c in scored) == 1
        elif best.is_dogtag:
            ok = r.icon_score >= 0.9
        else:
            rivals = [c for c in scored if c[1] >= r.name_score - 3 and c[3] is not best]
            ok = (r.icon_score >= 0.7 or r.name_score >= 90 and r.icon_score >= 0.35
                  or r.name_score >= 97 and not rivals)
        r.alts = [c[3] for c in scored[1:] if c[0] > total - 0.06]
        if best.is_ammo:
            same = [c for c in scored[1:] if c[3].is_ammo and c[1] >= r.name_score - 3]
            # the name alone does not tell the calibre, and a misread name needs a sure picture
            if same and r.icon_score < 0.7 or r.name_score < 90 and r.icon_score < 0.9:
                ok = False
            r.alts = [c[3] for c in same if c[2] > r.icon_score - 0.1 and prefer(
                img, s, best, c[3], icons[best.id], icons[c[3].id]) < 0.02]
            # one letter off, but the picture fits clearly better: the name may be misread
            r.alts += [c[3] for c in scored[1:] if c[3].is_ammo and c not in same
                       and c[2] > r.icon_score + 0.03]
            if s.count and s.count > best.stack:
                s.count = None
        elif best.is_key:       # many keys look identical, so any doubt about the name matters
            exact = norm(s.text) == norm(best.short)
            r.alts = [a for a in r.alts if not a.is_key] + [
                c[3] for c in scored[1:] if c[3].is_key and c[2] > r.icon_score - 0.1
                and (norm(c[3].short) == norm(best.short) if exact else c[1] >= r.name_score - 12)
                and prefer(img, s, best, c[3], icons[best.id], icons[c[3].id]) < 0.02]
        elif r.icon_score >= 0.7 and not best.is_dogtag:    # same thing in another colour, like the black and FDE SpecterDR
            r.alts = [c[3] for c in scored[1:] if c[3] in r.alts and not (
                c[3].short == best.short and c[2] < r.icon_score - 0.02
                and prefer(img, s, best, c[3], icons[best.id], icons[c[3].id], size) > 0.1)]
        if best.sellable:       # nobody buys the lookalike, so it can't change the advice
            r.twins = [a.name for a in r.alts if not a.sellable and a.short == best.short]
            r.alts = [a for a in r.alts if a.sellable]
        if ok:
            r.item = best
        else:
            r.note = f"maybe {best.name}?"
        return r

    def judge(self, img, results, threshold=10000, level=79, keep=(), skip_wishlist=True,
              dogtags=True, ammo=None, needed=None):
        """ammo: (flesh damage, penetration, need both, keep best flesh) switches to judging ammo only.
        needed: what your hideout and quests still take, from needs.by_item"""
        if ammo:
            return self.judge_ammo(img, results, keep, skip_wishlist, *ammo)
        shares = needs.Shares(needed or {})
        for r in results:
            i, r.warn, r.use = r.item, "", None
            if i is None:
                r.verdict = "unknown"
                continue
            r.note = ""
            if i.is_dogtag and not dogtags:
                r.verdict, r.net = "ignored", None
                continue
            r.verdict, r.net = self.market.decide(i, threshold, level)
            if i.is_gun and r.icon_score < 0.9:      # flares etc. look exactly like their icon
                r.verdict, r.note = "gun", "value depends on attachments"
            elif i.id in keep:
                r.verdict, r.note = "keep", "on your keep list"
            elif skip_wishlist and vision.is_wishlisted(img, r.slot):
                r.verdict, r.note = "keep", "wishlisted in game"
            elif not i.is_dogtag and i.id in shares.needed and all(a.id in shares.needed for a in r.alts) \
                    and (use := shares.take(i.id, r.count)):
                r.use, r.verdict = use, use.kind
                r.note = needs.summary(shares.needed[i.id], 3)
            elif i.is_dogtag:
                r.note = "dogtag: real price rises with level"
            elif not i.is_dogtag and any(shares.wants(a.id) for a in [i, *r.alts]) and r.alts:
                r.verdict = "unknown"
                r.note = "one of these is needed for your hideout or a quest: " + ", ".join(a.name for a in [i, *r.alts][:3])
            elif any(self.market.decide(a, threshold, level)[0] != r.verdict for a in r.alts):
                r.verdict, r.note = "unknown", "lookalikes: " + ", ".join(
                    a.name for a in [i, *r.alts][:3])
            elif r.verdict == "later":
                r.note = f"flea unlocks at level {self.market.unlock_level(i)}"
            elif r.verdict == "noprice":
                r.note = "tarkov.dev has no flea price, check flea first"
            elif i.wears:
                r.note = "price is for full condition"
            if i.id in shares.needed and not r.use and not r.note and not r.alts:
                r.note = "you have enough of these for your hideout and quests"
            if r.attached and r.verdict not in ("keep", *NEEDED):
                r.note = "; ".join(t for t in (r.note, "something is attached: the price is without it") if t)
            if r.twins and not r.note:
                r.note = "looks the same as " + ", ".join(sorted(set(r.twins))[:2])
            if r.verdict not in ("keep", "gun", *NEEDED) and not i.is_dogtag:
                r.warn = i.flea_warning
        return results

    def judge_keys(self, results, guide, standing=lambda quest: None):
        """guide: a KeyGuide for the same game mode. standing: tells how far you are with a quest,
        see Result.quests"""
        found = [r.item.is_key for r in results if r.item]
        mostly_keys = sum(found) * 2 > len(found)       # then an unreadable slot is likely a key
        for r in results:
            i, r.net, r.warn, r.key, r.quests, r.where = r.item, None, "", None, [], set()
            if i is None:
                r.verdict = "unknown" if r.guess and r.guess.is_key or \
                    mostly_keys and (r.slot.w, r.slot.h) == (1, 1) else "ignored"
                continue
            r.note = ""
            if not i.is_key or i.id not in guide.info:
                r.verdict = "ignored"
                continue
            r.verdict, r.key = "key", guide.info[i.id]
            options = [a for a in [i, *r.alts] if a.id in guide.info]
            r.where = {m for a in options for m in guide.info[a.id].maps}
            if len({(guide.info[a.id].map_text, guide.info[a.id].use) for a in options}) > 1:
                r.verdict = "unknown"
                r.note = "looks the same as others, could be: " + "; ".join(
                    f"{a.name} ({guide.info[a.id].map_text}, {guide.info[a.id].label.lower()})"
                    for a in options)
            elif len(options) > 1:
                r.note = "or " + ", ".join(a.name for a in options[1:])
            # it may be any of these, so the quests of all of them count
            r.quests = [(q, standing(q)) for q in dict.fromkeys(q for a in options for q in guide.info[a.id].quests)]
        return results

    @staticmethod
    def key_quests(results, guide, standing):
        """Only looks up the quests of keys, for the views that tell what to sell."""
        for r in results:
            r.quests = []
            if r.item and r.item.is_key:
                options = [a for a in [r.item, *r.alts] if a.id in guide.info]
                r.quests = [(q, standing(q)) for q in dict.fromkeys(q for a in options for q in guide.info[a.id].quests)]

    def judge_ammo(self, img, results, keep, skip_wishlist, damage, pen, both, flesh=False):
        def reaches(i):
            return (all if both else any)((i.total_damage >= damage, i.pen >= pen))

        def verdict(i):
            if i.special:
                return "unknown"
            if reaches(i) or flesh and i.id in self.market.best_flesh:
                return "keep"
            return "trader" if i.trader_price else "none"

        for r in results:
            i, r.net, r.warn = r.item, None, ""
            if i is None:
                maybe = r.guess.is_ammo if r.guess else \
                    (r.slot.w, r.slot.h) == (1, 1) and vision.has_ammo_color(img, r.slot)
                r.verdict = "unknown" if maybe else "ignored"
                continue
            r.note = ""
            if not i.is_ammo:
                r.verdict = "ignored"
                continue
            r.verdict = verdict(i)
            if i.id in keep:
                r.verdict, r.note = "keep", "on your keep list"
            elif skip_wishlist and vision.is_wishlisted(img, r.slot):
                r.verdict, r.note = "keep", "wishlisted in game"
            elif any(verdict(a) != r.verdict for a in r.alts):
                r.verdict, r.note = "unknown", "lookalikes: " + ", ".join(
                    a.name for a in [i, *r.alts][:3])
            elif i.special:
                r.note = "explosive or flare: the sliders don't apply"
            else:
                notes = []
                if r.verdict == "keep" and not reaches(i):
                    notes.append("best flesh damage in its calibre")
                if r.slot.count is None:
                    notes.append("stack size not readable, counted as 1")
                r.note = "; ".join(notes)
        return results


TRADER_COLORS = {
    "Prapor": (255, 90, 90), "Therapist": (80, 205, 255), "Fence": (170, 170, 170),
    "Skier": (250, 225, 60), "Peacekeeper": (110, 155, 255), "Mechanic": (195, 135, 255),
    "Ragman": (255, 110, 195), "Jaeger": (75, 205, 85), "Ref": (0, 190, 165)}


def trader_color(name):
    return TRADER_COLORS.get(name, (235, 235, 235))


def text_on(c):
    """Black or white, whichever is readable on colour c."""
    return (0, 0, 0) if c[0] * 0.3 + c[1] * 0.59 + c[2] * 0.11 > 125 else (255, 255, 255)


KEY_COLORS = {"loot": (90, 225, 130), "both": (80, 205, 255), "quest": (250, 225, 60),
              "access": (195, 135, 255), "poor": (170, 170, 170), "nolock": (255, 90, 90),
              "unknown": (235, 235, 235), "done": (150, 150, 150)}
COLORS = {"gun": (255, 170, 40), "unknown": (255, 170, 40),
          "noprice": (255, 170, 40)}
NEEDED = {needs.HIDEOUT: (90, 205, 255), needs.QUEST: (225, 130, 255)}      # shown in every view of the stash


def short_price(v):
    return f"{v / 1000:.0f}k" if v >= 10000 else f"{v / 1000:.1f}k" if v >= 1000 else str(v)


FLEA_COLOR = (90, 225, 130)
QUEST_TAGS = {"Quest done": (110, 210, 120), "Quest open": (250, 205, 60)}


def quest_tag(d, r, x, y, w):
    """On a key, at the top: whether its quests are completed"""
    text = r.quest_mark
    if text:
        size = max(9, round(r.slot.pitch * 0.16))
        while size > 7 and d.textlength(text, font=ImageFont.truetype("arialbd.ttf", size)) > w - 12:
            size -= 1
        font = ImageFont.truetype("arialbd.ttf", size)
        d.rectangle((x + 3, y + 3, x + 9 + d.textlength(text, font=font), y + size + 7), fill=QUEST_TAGS[text] + (255,))
        d.text((x + 6, y + 4), text, font=font, fill=(0, 0, 0, 255))


def draw(img, results, view="trader", maps=()):
    """view: which items to mark, the ones to sell to a 'trader' or on the 'flea'.
    'ammo' marks both what to sell and what to keep. maps: only mark the keys for these"""
    shown = {"trader", "keep"} if view == "ammo" else {"key"} if view == "keys" else {view}
    pic = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)).convert("RGBA")
    over = Image.new("RGBA", pic.size)
    d = ImageDraw.Draw(over)
    for r in results:
        x, y, w, h = r.slot.rect()
        if r.verdict not in shown and r.verdict not in COLORS and r.verdict not in NEEDED or maps and not r.where & set(maps):
            d.rectangle((x + 1, y + 1, x + w - 1, y + h - 1), fill=(0, 0, 0, 120))
            if view in ("trader", "flea"):
                quest_tag(d, r, x, y, w)
            continue
        c = (trader_color(r.item.trader) if r.verdict == "trader" else
             KEY_COLORS[r.key_use] if r.verdict == "key" else
             NEEDED[r.verdict] if r.verdict in NEEDED else
             FLEA_COLOR if r.verdict in ("flea", "keep") else COLORS[r.verdict])
        d.rectangle((x + 2, y + 2, x + w - 2, y + h - 2), outline=c + (255,), width=3)
        lines = ["?"]
        if r.verdict == "gun":
            lines = ["gun ?"]
        elif r.verdict in NEEDED:
            lines = ["Needed", r.verdict.title()]
        elif r.verdict == "noprice" and view == "flea":
            lines = ["Flea ?"]
        elif r.verdict == "noprice" and r.item.trader:
            lines = [r.item.trader, short_price(r.item.trader_price) + " ?"]
        elif r.verdict == "trader":
            lines = [r.item.trader, short_price(r.value)]
        elif r.verdict == "key":
            lines = [r.key.map_short if not maps else short_maps([m for m in r.key.maps if m in maps]), r.key_label]
        elif r.verdict == "keep":
            lines = ["Keep", f"{r.item.total_damage} / {r.item.pen}"]
        elif r.verdict == "flea":
            lines = [f"Flea {short_price(r.item.flea)}", f"+{short_price(r.extra)}"]
        size = max(10, round(r.slot.pitch * 0.19))
        font = ImageFont.truetype("arialbd.ttf", size)
        while size > 8 and max(d.textlength(t, font=font) for t in lines) > w - 14:
            size -= 1               # long names must fit a single slot
            font = ImageFont.truetype("arialbd.ttf", size)
        bh = (size + 2) * len(lines) + 4
        bw = max(d.textlength(t, font=font) for t in lines) + 8
        by = min(y + h, pic.height) - bh - 4
        if view in ("trader", "flea"):
            quest_tag(d, r, x, y, w)
        d.rectangle((x + 4, by, x + 4 + bw, by + bh), fill=(0, 0, 0, 215))
        for n, t in enumerate(lines):
            d.text((x + 8, by + 1 + n * (size + 2)), t, font=font,
                   fill=(255, 255, 255, 255) if n and r.verdict in shown else c + (255,))
    return Image.alpha_composite(pic, over).convert("RGB")


def totals(results):
    out = {}
    for r in results:
        if r.verdict == "trader":
            n, v = out.get(r.item.trader, (0, 0))
            out[r.item.trader] = (n + 1, v + r.value)
    return dict(sorted(out.items(), key=lambda kv: -kv[1][1]))


def flea_total(results):
    """-> (items, roubles after fees, roubles more than traders pay)"""
    rows = [r for r in results if r.verdict == "flea"]
    return len(rows), sum(r.net for r in rows), sum(r.extra for r in rows)


def read_image(path):
    img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Could not open {path}")
    return img


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--mode", choices=MODES, default="PvP")
    ap.add_argument("--threshold", type=int, default=10000)
    ap.add_argument("--level", type=int, default=79)
    ap.add_argument("--view", choices=("trader", "flea", "ammo", "keys"), default="trader")
    ap.add_argument("--damage", type=int, default=0, help="ammo view: keep from this flesh damage")
    ap.add_argument("--pen", type=int, default=40, help="ammo view: keep from this penetration")
    ap.add_argument("--flesh", action="store_true",
                    help="ammo view: also keep the best flesh ammo of each calibre")
    args = ap.parse_args()
    image = read_image(args.image)
    sc = Scanner(MODES[args.mode])
    res = sc.judge(image, sc.scan(image), args.threshold, args.level,
                   ammo=(args.damage, args.pen, True, args.flesh) if args.view == "ammo" else None)
    if args.view == "keys":
        sc.judge_keys(res, KeyGuide(sc.market))
    for r in res:
        i = r.item
        if r.key:
            print(f"{i.name} | {r.key.map_text} | {r.key.label} | {r.key.opens} | {r.key.loot} | "
                  f"{', '.join(r.key.quests)} | {r.note}")
            continue
        print(f"{r.verdict:8}{r.slot.text:14}{r.name_score:4.0f} {r.icon_score:5.2f}  "
              f"{i.name if i else '-'} | {i.trader if i else ''} {i.trader_price if i else ''}"
              f" | flea net {r.net} | {r.note}" + (f" | {r.warn}" if r.warn else ""))
    print(totals(res))
    out = args.image.rsplit(".", 1)[0] + f"_{args.mode}_marked.png"
    draw(image, res, args.view).save(out)
    print("saved", out)
