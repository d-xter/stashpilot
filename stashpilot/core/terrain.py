"""Where you can walk on a map, so that a route goes around a lake instead of through it.

Read from the drawings of tarkov.dev: water, minefields, fences and the edge of the map are in the way. Bridges, piers and
the gaps in a fence are not. The shortest way around things always bends at their corners, so only the corners matter: the
ways between all of them are worked out once and kept in cache/maps.
"""
import functools
import hashlib
import math
import re
import threading

import cv2
import numpy as np

from . import prices

VERSION = 1             # of the files in the cache: higher when the way they are made changes
KEEP = 3                # files for one map: the game has three modes
FINE = 2                # pixels for a metre
SKIP = {"factory"}      # inside one building: the floors and stairs matter there, not the ground
OPEN_EDGE = {"streets-of-tarkov"}       # its edge is drawn through houses that you can walk into
LEAKS = 0.1             # the edge of a map is not closed when this part of all things would lie outside it
ROOM = 3                # pixels to stay away from water and mines where there is room for it
SHALLOW = 4             # this many things lying in the water, away from the shore: you can wade through it
STREAM = 8              # metres: water that is not wider than this is only a stream
SHORE = 5               # metres that still count as the shore
ISLAND = 400            # square metres: a part of the map that is cut off counts as an island from this size
EDGE = "#ff00ff"        # the edge of the map
BLOCK, WATER = 1, 2     # what a pixel of the drawing is. 0: you can walk there


class Terrain:
    """One map. Points are game coordinates (x, z)."""

    def __init__(self, config, svg, spots):
        """spots: [(x, z)] places in the game where things lie or players start"""
        self.turn = math.radians(config.get("coordinateRotation") or 0)
        (u1, v1), (u2, v2) = (self.flat(*p) for p in config.get("svgBounds") or config["bounds"])
        self.left, self.top = min(u1, u2), min(v1, v2)
        w, h = abs(u1 - u2), abs(v1 - v2)
        self.size = round(w * FINE), round(h * FINE)
        self.sx, self.sy = self.size[0] / w, self.size[1] / h
        self.lock, self.near, self.pairs = threading.Lock(), {}, {}
        spots = sorted({(round(x, 1), round(z, 1)) for x, z in spots})
        key = hashlib.sha1(repr((VERSION, self.size, spots)).encode() + svg.encode("utf8")).hexdigest()[:16]
        file = prices.CACHE / "maps" / f"{config['key']}_ways_{key}.npz"       # game modes can differ
        try:
            with np.load(file) as saved:
                if str(saved["key"]) == key:
                    self.free = np.unpackbits(saved["free"], axis=1)[:, :self.size[0]].astype(bool)
                    self.corners, self.ways, self.via = saved["corners"], saved["ways"], saved["via"]
                    return
        except Exception:               # not there yet, or damaged
            pass
        spots = np.array([(int(y), int(x)) for x, y in (self.pixel(*s) for s in spots) if 0 <= x < self.size[0] and 0 <= y < self.size[1]],
                         int).reshape(-1, 2)
        self.free = self.walkable(self.read(svg, config["key"] in OPEN_EDGE, spots), spots)
        self.corners = self.find_corners()
        self.ways, self.via = self.connect()
        try:
            part = file.with_suffix(f".{threading.get_ident()}.part")
            with open(part, "wb") as f:
                np.savez_compressed(f, key=key, free=np.packbits(self.free, axis=1), corners=self.corners, ways=self.ways, via=self.via)
            part.replace(file)
            old = sorted(file.parent.glob(f"{config['key']}_ways_*.npz"), key=lambda f: f.stat().st_mtime)
            for f in old[:-KEEP]:               # of drawings from before
                f.unlink()
        except OSError:                 # it is worked out again next time
            pass

    def flat(self, x, z):
        s, c = math.sin(self.turn), math.cos(self.turn)
        return x * c - z * s, -(x * s + z * c)

    def pixel(self, x, z):
        u, v = self.flat(x, z)
        return (u - self.left) * self.sx, (v - self.top) * self.sy

    def game(self, px, py):
        u, v = px / self.sx + self.left, -(py / self.sy + self.top)
        s, c = math.sin(self.turn), math.cos(self.turn)
        return u * c + v * s, -u * s + v * c

    # ---- the drawing
    def read(self, svg, open_edge, spots):
        """-> for each pixel BLOCK, WATER or 0. Every kind of thing gets one flat colour, and what is drawn on top wins"""
        from PySide6.QtCore import QByteArray, QRectF
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        wall, ground = "#ff0000", "#00ff00"
        rules = {"water": "fill:#0000ff", "danger": f"fill:{wall};stroke:{wall};stroke-width:2",
                 "danger_small": f"fill:{wall}", "fence": f"fill:none;stroke:{wall};stroke-width:1;stroke-linecap:square",
                 "map_border": f"fill:none;stroke:{EDGE};stroke-width:2;stroke-linecap:square",
                 "powerline": "fill:none", "railroad": "fill:none"}

        def flat(m):
            name, old = m[1], m[2]
            if name in rules:
                return f".{name} {{ {rules[name]} }}"
            old = re.sub(r"(fill|stroke)\s*:\s*(?!none)[^;}]+", rf"\1:{ground}", old)
            return f".{name} {{ {old} }}"
        svg = re.sub(r"\.([\w-]+)\s*\{([^}]*)\}", flat, svg)
        for name in re.findall(r'<g\b[^>]*\bid="(\w+_(?:Level|Floor)|Basement|Bunkers)"', svg):
            if name != "Ground_Level":
                svg = re.sub(rf'(<g\b[^>]*\bid="{name}")', r'\1 display="none"', svg)
        drawn = QSvgRenderer(QByteArray(svg.encode("utf8")))
        if not drawn.isValid():
            raise ValueError("The map drawing could not be read")
        image = QImage(*self.size, QImage.Format_ARGB32)
        image.fill(0)
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing, False)
        drawn.render(p, QRectF(image.rect()))
        p.end()
        b, g, r, a = np.moveaxis(np.frombuffer(image.constBits(), np.uint8).reshape(self.size[1], self.size[0], 4), 2, 0)
        out = np.zeros(a.shape, np.uint8)
        out[(r > 90) | (a < 90)] = BLOCK        # nothing is drawn: outside the map
        out[(b > 128) & (r <= 90) & (a >= 90)] = WATER
        edge, mines = (b > 128) & (r > 90), (r > 90) & (b <= 128)
        inside = cv2.copyMakeBorder((~(edge | mines)).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
        _, part = cv2.connectedComponents(inside, connectivity=4)
        outside = (part == part[0, 0])[1:-1, 1:-1]
        if outside[spots[:, 0], spots[:, 1]].mean() < LEAKS:
            out[outside] = BLOCK                # like the roads that go on behind it
        if open_edge:
            out[edge & (cv2.dilate(outside.astype(np.uint8), np.ones((4 * FINE + 1,) * 2, np.uint8)) == 0)] = 0
        return out

    def walkable(self, kinds, spots):
        """-> for each pixel whether a route may pass there"""
        water = kinds == WATER
        _, lake = cv2.connectedComponents(water.astype(np.uint8), connectivity=4)
        inside = cv2.distanceTransform(water.astype(np.uint8), cv2.DIST_L2, 3)[spots[:, 0], spots[:, 1]] > SHORE * FINE
        ids, count = np.unique(lake[spots[inside, 0], spots[inside, 1]], return_counts=True)
        wide = cv2.morphologyEx(water.astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (STREAM * FINE + 1,) * 2))
        free = (kinds == 0) | water & (np.isin(lake, ids[count >= SHALLOW]) | (wide == 0))
        self.widen(free)
        # a part of the map that cannot be reached gets a way where it comes closest, like the bridge full of mines at Lighthouse
        _, part, stats, _ = cv2.connectedComponentsWithStats(free.astype(np.uint8), connectivity=4)
        there = part[spots[:, 0], spots[:, 1]]
        ids, count = np.unique(there[there > 0], return_counts=True)
        if not len(ids):
            raise ValueError("Nothing on this drawing is where the game has it")
        main = ids[count.argmax()]
        keep = part == main
        for i in sorted(ids[count >= SHALLOW], key=lambda i: -stats[i, cv2.CC_STAT_AREA]):
            if i == main or stats[i, cv2.CC_STAT_AREA] < ISLAND * FINE ** 2:
                continue
            here = part == i
            gap, nearest = cv2.distanceTransformWithLabels((~keep).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            at = np.where(here, gap, np.inf).argmin()
            y, x = np.unravel_index(at, gap.shape)
            ty, tx = np.argwhere(keep & (nearest == nearest[y, x]))[0]
            line = keep | here
            line = line.astype(np.uint8)
            cv2.line(line, (int(x), int(y)), (int(tx), int(ty)), 1, 3 * FINE)
            keep = line.astype(bool)
        keep[[0, -1]] = keep[:, [0, -1]] = False        # so that no outline runs along the edge of the picture itself
        return keep

    @staticmethod
    def widen(free):
        """A hole in a fence that you only just fit through is made a little wider, so that a straight line finds it."""
        small = free & (cv2.morphologyEx(free.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)) == 0)
        n, part, stats, _ = cv2.connectedComponentsWithStats(small.astype(np.uint8), connectivity=8)
        for k in range(1, n):
            x, y, w, h, _ = stats[k]
            if max(w, h) > 12 * FINE:
                continue
            x0, y0 = max(0, x - 6), max(0, y - 6)
            box = np.s_[y0:y + h + 6, x0:x + w + 6]
            hole = part[box] == k
            _, around = cv2.connectedComponents((free[box] & ~hole).astype(np.uint8), connectivity=4)
            near = np.unique(around[cv2.dilate(hole.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0])
            sides = [np.argwhere(around == i) for i in near if i and (around == i).sum() > 6]
            if len(sides) < 2:                  # only a corner
                continue
            a, b = sorted(sides, key=len)[-2:]
            far = ((a[:, None] - b[None]) ** 2).sum(axis=2)
            i, j = np.unravel_index(far.argmin(), far.shape)
            line = np.zeros(hole.shape, np.uint8)
            cv2.line(line, tuple(int(v) for v in a[i][::-1]), tuple(int(v) for v in b[j][::-1]), 1, 5)
            free[box] |= line.astype(bool)

    def find_corners(self):
        """-> pixels (x, y) just beside the corners that a way can bend around"""
        taken = (~self.free).astype(np.uint8)
        round_ = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * ROOM + 1,) * 2)
        wide = cv2.dilate(taken, round_)
        out = self.bends(wide, 2.5)
        # bridges, piers and holes in a fence, where there is no such room
        tight = cv2.dilate(self.between(taken), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (4 * ROOM + 1,) * 2))
        out |= {(x, y) for x, y in self.bends(cv2.dilate(taken, np.ones((3, 3), np.uint8)), 1) if tight[y, x]}
        return np.array(sorted((int(x), int(y)) for x, y in out if self.at(x, y)), np.int32).reshape(-1, 2)

    @staticmethod
    def between(taken):
        """-> 1 for the pixels that have something in the way close by on two opposite sides"""
        gap, nearest = cv2.distanceTransformWithLabels(1 - taken, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
        where = np.zeros((nearest.max() + 1, 2), np.int32)
        ys, xs = np.nonzero(taken)
        where[nearest[ys, xs]] = np.stack((xs, ys), axis=1)
        out = np.zeros(taken.shape, np.uint8)
        ys, xs = np.nonzero((gap > 0) & (gap <= ROOM + 1))
        inside = (ys < taken.shape[0] - 1) & (xs < taken.shape[1] - 1)
        ys, xs = ys[inside], xs[inside]
        a = where[nearest[ys, xs]] - np.stack((xs, ys), axis=1)
        for dx, dy in ((1, 0), (0, 1), (1, 1)):
            b = where[nearest[ys + dy, xs + dx]] - np.stack((xs, ys), axis=1)
            sizes = np.hypot(*a.T) * np.hypot(*b.T)
            opposite = (a * b).sum(axis=1) < -0.75 * sizes
            out[ys[opposite], xs[opposite]] = 1
        return out

    def bends(self, near, rough):
        """-> {(x, y)} where the outlines of this turn around something. rough: pixels that may be cut off"""
        around, _ = cv2.findContours(cv2.copyMakeBorder(near, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        out = set()
        for line in around:
            line = line[:, 0, :].astype(int) - 1
            if line.min() < 0:                  # the outside of the picture
                continue
            line = line[self.finer(line, rough)] if len(line) > 3 else line
            if len(line) < 3:
                out.update(map(tuple, line))
                continue
            for p, a, b in zip(line, np.roll(line, 1, axis=0), np.roll(line, -1, axis=0)):
                m = (a - p) / np.linalg.norm(a - p) + (b - p) / np.linalg.norm(b - p)
                if np.linalg.norm(m) < 0.02:        # straight on
                    continue
                x, y = np.rint(p + 2 * m / np.linalg.norm(m)).astype(int)
                if near[min(max(y, 0), near.shape[0] - 1), min(max(x, 0), near.shape[1] - 1)]:     # else it is a nook
                    out.add(tuple(p))
        return out

    def finer(self, line, rough):
        """The points of an outline that are enough to follow it: between two of them you can walk straight"""
        some = cv2.approxPolyDP(line.astype(np.int32)[:, None, :], rough, True)[:, 0, :]
        where = {tuple(p): n for n, p in reversed(list(enumerate(line)))}
        keep = sorted({where[tuple(p)] for p in some})
        while len(keep) > 1:
            pairs = [(a, b) for a, b in zip(keep, keep[1:] + [keep[0] + len(line)]) if b - a > 1]
            if not pairs:
                break
            a, b = np.array(pairs).T
            blocked = ~self.clear(line[a], line[b % len(line)])
            more = {(int(i) + int(j)) // 2 % len(line) for i, j in zip(a[blocked], b[blocked])}
            if not more - set(keep):
                break
            keep = sorted({*keep, *more})
        return keep

    def at(self, x, y):
        x, y = int(round(x)), int(round(y))
        return 0 <= x < self.size[0] and 0 <= y < self.size[1] and bool(self.free[y, x])

    # ---- ways
    def clear(self, a, b):
        """a, b: pixels, (n, 2) each. -> whether you can walk in a straight line from each a to its b"""
        a, b = np.asarray(a, np.float32), np.asarray(b, np.float32)
        ok = np.ones(len(a), bool)
        steps = np.maximum(1, np.ceil(np.abs(b - a).max(axis=1))).astype(int)
        done = 16
        while True:         # a few points of each line first: most are blocked, and that is soon clear
            left = np.flatnonzero(ok & ((steps > done // 2) | (done == 16)))
            if not len(left):
                return ok
            for some in np.array_split(left, max(1, len(left) * done // 4_000_000)):
                n = np.minimum(steps[some], done)
                t = np.minimum(np.arange(done + 1)[None, :], n[:, None]) / n[:, None]
                x = np.rint(a[some, 0, None] + (b[some, 0] - a[some, 0])[:, None] * t).astype(np.int32)
                y = np.rint(a[some, 1, None] + (b[some, 1] - a[some, 1])[:, None] * t).astype(np.int32)
                ok[some] = self.free[y, x].all(axis=1)
            done *= 4

    def connect(self):
        """-> metres between all corners, and the corner that comes before the last one on the way there"""
        n, at = len(self.corners), self.corners
        ways = np.full((n, n), np.inf, np.float32)
        np.fill_diagonal(ways, 0)
        i, j = np.triu_indices(n, 1)
        seen = self.clear(at[i], at[j]) if n else np.zeros(0, bool)
        i, j = i[seen], j[seen]
        ways[i, j] = ways[j, i] = np.hypot(*((at[i] - at[j]) / (self.sx, self.sy)).T)
        via = np.where(np.isfinite(ways), np.arange(n)[:, None], -1).astype(np.int16)
        new, better = np.empty_like(ways), np.empty(ways.shape, bool)
        for k in range(n):
            np.add(ways[:, k, None], ways[None, k], out=new)
            np.less(new, ways - 1e-3, out=better)
            np.copyto(ways, new, where=better)
            np.copyto(via, via[k].copy(), where=better)
        return ways, via

    def spot(self, p):
        """-> what is known about a point: pixels to walk from, metres to those, metres to every corner, first corner on that way,
        the corners in sight, metres to those, from which of the pixels"""
        if p not in self.near:
            here, n = self.pixel(*p), len(self.corners)
            at, extra = np.array([here]), np.zeros(1)
            if not self.at(*here):              # in a house, in the water, on a mine: you may come out on any side
                at, extra = self.sides(*here, self.free)
            see = lambda at: self.clear(np.repeat(at, n, axis=0), np.tile(self.corners, (len(at), 1))).reshape(len(at), n)
            sight = see(at)
            if n and not np.isfinite(np.where(sight, self.ways[self.hub], np.inf)).any():      # in a crack between a wall and a fence: from there you see nothing
                at, extra = self.sides(*here, self.roomy)
                sight = see(at)
            far = np.hypot(*np.moveaxis((self.corners[None] - at[:, None]) / (self.sx, self.sy), 2, 0)) + extra[:, None]
            far = np.where(sight, far, np.inf)
            side = far.argmin(axis=0) if n else np.zeros(0, int)
            seen = np.flatnonzero(sight.any(axis=0))
            side, far = side[seen], far[side[seen], seen].astype(np.float32)
            if len(seen):
                total = far[:, None] + self.ways[seen]
                first = total.argmin(axis=0)
                to = total[first, np.arange(n)]
                self.near[p] = at, extra, to, first, seen, far, side
            else:
                self.near[p] = at, extra, np.full(n, np.inf, np.float32), np.zeros(n, int), seen, far, side
        return self.near[p]

    @functools.cached_property
    def hub(self):
        """A corner that you can reach from nearly everywhere"""
        return int(np.isfinite(self.ways).sum(axis=1).argmax())

    @functools.cached_property
    def roomy(self):
        """The ground without its cracks and dead corners, all in one piece"""
        wide = cv2.morphologyEx(self.free.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        _, part, stats, _ = cv2.connectedComponentsWithStats(wide, connectivity=4)
        return part == 1 + stats[1:, cv2.CC_STAT_AREA].argmax() if len(stats) > 1 else self.free

    def sides(self, x, y, ground):
        """The nearest ground around a pixel, in eight directions. -> pixels, metres to them"""
        cx, cy = np.clip([round(x), round(y)], 0, np.array(self.size) - 1)
        for reach in (20, 80, 320, max(self.size)):
            x0, y0 = max(0, cx - reach), max(0, cy - reach)
            ys, xs = np.nonzero(ground[y0:cy + reach + 1, x0:cx + reach + 1])
            if len(xs):
                break
        dx, dy = xs + x0 - x, ys + y0 - y
        far, way = np.hypot(dx / self.sx, dy / self.sy), ((np.arctan2(dy, dx) + math.pi) / math.pi * 4).astype(int) % 8
        limit, out = far.min() * 2 + 10, []
        for k in range(8):
            here = np.flatnonzero(way == k)
            if len(here):
                i = here[far[here].argmin()]
                if far[i] <= limit:
                    out.append((xs[i] + x0, ys[i] + y0, far[i]))
        out = np.array(out, float)
        return out[:, :2], out[:, 2]

    def way(self, a, b):
        """-> metres to walk from a to b, [corners (x, z) on the way]"""
        a, b = (round(a[0], 1), round(a[1], 1)), (round(b[0], 1), round(b[1], 1))
        if a == b:
            return 0.0, []
        turned = a > b                              # the way back is the same way
        if turned:
            a, b = b, a
        with self.lock:
            if (a, b) not in self.pairs:
                self.pairs[a, b] = self.find(a, b)
            metres, line = self.pairs[a, b]
        return metres, line[::-1] if turned else line

    def find(self, a, b):
        straight = math.dist(a, b)
        p, extra, to, first, seen_a, _, side_a = self.spot(a)
        q, more, _, _, seen, far, side_b = self.spot(b)
        if min(extra.min(), more.min()) > 0 and straight <= extra.min() + more.min():
            return straight, []                 # in the same house or on the same pier: nothing says what is between them
        i, j = (k.ravel() for k in np.indices((len(p), len(q))))
        direct = np.where(self.clear(p[i], q[j]), extra[i] + more[j] + np.hypot(*((p[i] - q[j]) / (self.sx, self.sy)).T), np.inf)
        k = int(direct.argmin())
        best, line, ends = float(direct[k]), [], (i[k], j[k])
        if len(seen):
            total = to[seen] + far
            k = int(total.argmin())
            if total[k] < best - 0.01:
                best, at, start = float(total[k]), int(seen[k]), int(first[seen[k]])
                ends, begin = (side_a[start], side_b[k]), int(seen_a[start])
                line = [at]
                while at != begin:
                    at = int(self.via[begin, at])
                    line.append(at)
        if not math.isfinite(best):
            return straight, []                 # no way on the drawing
        out = [self.game(*self.corners[c]) for c in line[::-1]]
        if extra[ends[0]] > 1:
            out.insert(0, self.game(*p[ends[0]]))
        if more[ends[1]] > 1:
            out.append(self.game(*q[ends[1]]))
        return best, out
