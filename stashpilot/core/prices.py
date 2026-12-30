"""Item data and prices from json.tarkov.dev, cached on disk."""
import gzip
import json
import math
import os
import ssl
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from functools import cache

from ..paths import ROOT

MODES = {"PvP": "regular", "PvE": "pve", "Seasonal": "pvp-season"}   # label -> API name
BASE = "https://json.tarkov.dev"
CACHE = ROOT / "cache"
TTL = 3600
OLD = 24 * 3600         # a flea price not checked for this long gets a warning
FEW = 5                 # fewer flea offers than this: the average says little


@cache
def trust():
    """Windows gets the certificates of some sites only when a program of its own needs them, and Python cannot ask for
    that. So on some PCs those of the wiki's pictures and the group relay are missing: bring our own list as well."""
    context = ssl.create_default_context()
    try:
        import certifi
        context.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass
    return context


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "stash-price-tool/1.0",
                                               "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout, context=trust()) as r:
        data = r.read()
        return gzip.decompress(data) if r.headers.get("Content-Encoding") == "gzip" else data


def save_atomic(f, data):
    """Safe when several threads or app windows write the same file."""
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f"{f.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    try:
        tmp.replace(f)
    except PermissionError:      # another process has it open: its copy is as good
        tmp.unlink(missing_ok=True)


def cache_file(path):
    return CACHE / (path.replace("/", "_") + ".json")


def downloaded(mode):
    """When the saved prices of this mode were downloaded (epoch seconds), or None."""
    try:
        return cache_file(f"{mode}/items").stat().st_mtime
    except OSError:
        return None


def age(seconds):
    m = max(0, int(seconds // 60))
    if m < 60:
        return f"{m} min"
    if m < 48 * 60:
        return f"{m // 60} h" + (f" {m % 60} min" if m < 600 and m % 60 else "")
    return f"{m // 1440} days"


def _epoch(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() if text else None


def _load(path, force=False, failed=None, ttl=TTL):
    """force: download even if the saved copy is recent. failed: list that collects errors."""
    f = cache_file(path)
    if not force and f.exists() and time.time() - f.stat().st_mtime < ttl:
        return json.loads(f.read_bytes())["data"]
    try:
        raw = fetch(f"{BASE}/{path}")
        data = json.loads(raw)["data"]
    except Exception as e:
        if f.exists():          # offline: old prices beat no prices
            if failed is not None:
                failed.append(str(e) or repr(e))
            return json.loads(f.read_bytes())["data"]
        raise
    save_atomic(f, raw)
    return data


@dataclass
class Item:
    id: str
    name: str
    short: str
    slug: str
    w: int
    h: int
    types: frozenset
    icon: str
    base: int
    flea: int | None
    flea_level: int
    trader: str | None
    trader_price: int
    scanned: float | None = None    # when tarkov.dev last checked the flea price
    offers: int | None = None       # flea offers seen at that moment
    wiki: str = ""              # page title on the Tarkov wiki
    is_ammo: bool = False       # loose rounds, not ammo boxes or hand grenades
    damage: int = 0             # flesh damage of one projectile
    pellets: int = 1
    pen: int = 0
    stack: int = 1
    caliber: str = ""
    low: int | None = None      # cheapest flea offer at the last check
    low_day: int | None = None  # and in the last 24 hours
    average: int | None = None  # average flea price of the last 24 hours
    worn: bool = False          # can be damaged or partly used, traders then pay less
    takes_parts: bool = False   # something can be attached to it, like a sight on top of a scope
    special: bool = False       # explosive, flashbang or flare: damage and penetration say little

    @property
    def flea_warning(self):
        """Why the flea price may be wrong, or an empty string."""
        if not self.flea:
            return ""
        out = []
        if self.scanned and time.time() - self.scanned > OLD:
            out.append(f"flea price is {age(time.time() - self.scanned)} old")
        if self.offers is not None and self.offers < FEW:
            out.append(f"only {self.offers} flea offer{'s' * (self.offers != 1)}"
                       if self.offers else "no flea offers right now")
        return ", ".join(out)

    @property
    def total_damage(self):
        return self.damage * self.pellets

    @property
    def is_gun(self):
        return "gun" in self.types

    @property
    def is_key(self):
        return "keys" in self.types

    @property
    def sellable(self):
        return bool(self.trader_price or self.flea)

    @property
    def is_dogtag(self):
        return "dogtag" in self.slug

    @property
    def wears(self):
        """Price depends on remaining durability / uses."""
        return bool(self.types & {"armor", "armorPlate", "helmet", "rig", "meds", "keys"})


class Market:
    def __init__(self, mode="regular", force=False):
        self.mode = mode
        failed = []
        d = _load(f"{mode}/items", force, failed)
        self.failed = bool(failed)              # could not download: these are old prices
        self.downloaded = downloaded(mode)
        names = _load(f"{mode}/items_en")
        traders = _load(f"{mode}/traders")
        tnames = _load(f"{mode}/traders_en")
        tname = {i: tnames.get(t["name"], t["normalizedName"]) for i, t in traders.items()}
        fm = d["fleaMarket"]
        self.ti, self.tr = fm["sellOfferFeeRate"], fm["sellRequirementFeeRate"]
        self.flea_min = fm["minPlayerLevel"]
        # Seasonal's flea trades in euros only, so its prices are in euros
        self.currency = (fm.get("allowedCurrencies") or ["RUB"])[0]
        code = {"EUR": "euros", "USD": "dollars"}.get(self.currency)
        self.rate = next(x["basePrice"] for x in d["items"].values()
                         if x["normalizedName"] == code) if code else 1
        self.items = []
        for x in d["items"].values():
            if "preset" in x["types"]:
                continue
            best = max(x.get("sellToTrader") or [], key=lambda s: s["priceRUB"], default=None)
            flea = None if "noFlea" in x["types"] else x.get("avg24hPrice") or x.get("lastLowPrice")
            p = x.get("properties") or {}
            low, low_day, average = (None if "noFlea" in x["types"] or not x.get(k) else round(x[k] * self.rate)
                                     for k in ("lastLowPrice", "low24hPrice", "avg24hPrice"))
            worn = "gun" in x["types"] or any((p.get(k) or 0) > 1 for k in ("uses", "units", "hitpoints", "durability"))
            ammo = {}
            if p.get("propertiesType") == "ItemPropertiesAmmo":
                ammo = dict(is_ammo=True, damage=p.get("damage") or 0,
                            pellets=p.get("projectileCount") or 1,
                            pen=p.get("penetrationPower") or 0, stack=p.get("stackMaxSize") or 1,
                            caliber=p.get("caliber") or "",
                            special=p.get("ammoType") in ("grenade", "flashbang")
                            or "flare" in x["normalizedName"])
            self.items.append(Item(
                x["id"], names.get(x["name"], x["normalizedName"]),
                names.get(x["shortName"], ""), x["normalizedName"], x["width"], x["height"],
                frozenset(x["types"]), x["gridImageLink"], x.get("basePrice") or 0,
                round(flea * self.rate) if flea else None,
                x.get("minLevelForFlea") or 0,
                tname.get(best["trader"], "?") if best else None,
                best["priceRUB"] if best else 0,
                _epoch(x.get("lastScan")), x.get("lastOfferCount"),
                urllib.parse.unquote((x.get("wikiLink") or "").partition("/wiki/")[2]).replace("_", " "),
                low=low, low_day=low_day, average=average, worn=worn,
                takes_parts=bool(p.get("slots")), **ammo))

        self.newest = max((i.scanned for i in self.items if i.flea and i.scanned), default=None)
        top = {}        # calibre -> highest flesh damage of any round in the game
        for i in self.items:
            if i.is_ammo and i.caliber and not i.special:
                top[i.caliber] = max(top.get(i.caliber, 1), i.total_damage)
        self.best_flesh = {i.id for i in self.items if i.is_ammo and not i.special
                           and i.total_damage == top.get(i.caliber)}

    def fee(self, item, price):
        """Flea listing fee (community-documented formula, no hideout/skill discount)."""
        vo, vr = item.base, price
        if vo <= 0 or vr <= 0:
            return 0
        po, pr = math.log10(vo / vr), math.log10(vr / vo)
        if vr < vo:
            po = po ** 1.08
        else:
            pr = pr ** 1.08
        return round(vo * self.ti * 4 ** po + vr * self.tr * 4 ** pr)

    def unlock_level(self, item):
        return max(item.flea_level, self.flea_min)

    def decide(self, item, threshold, level):
        """-> (verdict, flea price after fee or None)

        trader | flea | later (worth more on flea, but level too low) | noprice | none
        """
        if "noFlea" in item.types:
            return ("trader" if item.trader_price else "none"), None
        if not item.flea:
            return "noprice", None
        net = item.flea - self.fee(item, item.flea)
        if item.trader_price and net - item.trader_price < threshold:
            return "trader", net
        if net <= 0:
            return "none", net
        return ("flea" if level >= self.unlock_level(item) else "later"), net
