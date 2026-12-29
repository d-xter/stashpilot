"""Find the inventory grid in a screenshot, split it into items, read their names."""
from dataclasses import dataclass
import cv2
import numpy as np

BORDER = np.array([84, 81, 73])  # BGR of Tarkov's normal item border


@dataclass
class Slot:
    x: int
    y: int
    w: int      # cells
    h: int
    pitch: float
    cut_top: bool = False
    cut_bottom: bool = False
    text: str = ""
    conf: float = 0.0
    count: int | None = None    # stack size; None when it could not be read

    def rect(self):
        p = self.pitch
        return self.x, self.y, round(self.w * p), round(self.h * p)


# cell size is 63 px at 1080p and scales with screen height
KNOWN = [63 * h / 1080 for h in (900, 1080, 1200, 1440, 1600, 2160)]


def _lines(profile):
    """Keep only thin peaks: border lines, not patches of similar colour."""
    pad = np.pad(profile, 4, mode="edge")
    around = np.median(np.lib.stride_tricks.sliding_window_view(pad, 9), axis=1)
    p = np.clip(profile - around - 0.02, 0, None)
    return p + np.append(p[1:], 0)          # a line may fall between two pixels


def _axis(lines, p):
    """(share of all line strength that lies on the grid, offset) for cell size p."""
    total = lines.sum() / 2
    if total <= 0:
        return 0.0, 0
    n, best = len(lines), (0.0, 0)
    for o in range(int(np.ceil(p))):
        idx = np.round(np.arange(o, n, p)).astype(int)
        s = lines[idx[idx < n]].sum() / total
        if s > best[0]:
            best = (float(s), o)
    return best


def _pieces(img):
    """Border lines that hang together. -> (picture with their numbers, [(x, y, w, h, pixels)] from number 1)"""
    m = (np.abs(img.astype(int) - BORDER).max(2) <= 6).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    return labels, [tuple(int(v) for v in s) for s in stats[1:]]


def _is_pocket(part, pitch):
    """Whether this piece is a closed frame around whole cells, like a pocket of a rig."""
    h, w = part.shape
    if any(round(v / pitch) < 1 or abs(v - 2 - round(v / pitch) * pitch) > 2.5 for v in (w, h)):
        return False
    return all(side.max(axis).mean() > 0.9 for side, axis in (
        (part[:3], 0), (part[-3:], 0), (part[:, :3], 1), (part[:, -3:], 1)))


def _pocket_pitch(img):
    """Cell size from the pockets of a rig or bag. There are gaps between those, so together they
    do not make one grid. None if there are not at least two."""
    labels, pieces = _pieces(img)
    best = (0, None)
    for p in KNOWN:
        found = [area for n, (x, y, w, h, area) in enumerate(pieces, 1)
                 if min(w, h) > p * 0.9 and _is_pocket(labels[y:y + h, x:x + w] == n, p)]
        if len(found) > 1:
            best = max(best, (sum(found), p))
    return best[1]


def find_grid(img):
    m = (np.abs(img.astype(int) - BORDER).max(2) <= 6).astype(np.float32)
    lx, ly = _lines(m.mean(0)), _lines(m.mean(1))

    def pick(pitches):
        found = []
        for p in pitches:
            (sx, ox), (sy, oy) = _axis(lx, p), _axis(ly, p)
            found.append((sx + sy, p, ox, oy))
        top = max(f[0] for f in found)
        # half-size cells explain the same lines, so take the largest that explains them
        return max((f for f in found if f[0] >= top * 0.93), key=lambda f: f[1])

    best = pick(KNOWN)
    if best[0] < 1.3 and (p := _pocket_pitch(img)):
        return pick([p])[1:]
    if best[0] < 1.3:
        other = pick(np.arange(48, 132, 0.5))
        if other[0] > best[0] * 1.1:
            best = other
    if best[0] < 0.7:
        raise ValueError("No Tarkov inventory grid found. Use an unscaled screenshot "
                         "that shows several items.")
    return best[1:]


def _is_border(strip):
    """strip: (length, thickness, 3) pixels around a cell boundary."""
    if strip.size == 0 or strip.shape[0] < 8:
        return False
    s = strip.astype(int)
    for k in range(s.shape[1]):
        line = s[:, k]
        if (np.abs(line - BORDER).max(1) <= 14).mean() > 0.85:
            return True
        # some borders are drawn a bit brighter: accept those if they stand out as a line
        side = [s[:, n] for n in (k - 1, k + 1) if 0 <= n < s.shape[1]]
        stands_out = np.any([(line - n).min(1) >= 25 for n in side], axis=0)
        if ((np.abs(line - BORDER).max(1) <= 28) & stands_out).mean() > 0.75:
            return True
        med = np.median(line, 0)     # highlighted (cyan/orange) border
        if med.max() >= 100 and med.max() - med.min() > 35 \
                and (np.abs(line - med).max(1) <= 25).mean() > 0.75:
            return True
    return False


def find_windows(img, pitch):
    """Each open container has its own grid position. -> [(ox, oy, box)], smallest first,
    where box (x0, y0, x1, y1) surrounds the border lines that belong to that grid."""
    labels, pieces = _pieces(img)
    groups = []         # [ox, oy, box]
    for n, (x, y, w, h, _) in sorted(enumerate(pieces, 1), key=lambda p: -p[1][4]):
        if min(w, h) < pitch * 0.9:
            continue
        part = (labels[y:y + h, x:x + w] == n).astype(np.float32)
        if _is_pocket(part, pitch):     # its frame is the grid
            ox, oy = (x - 1) % pitch, (y - 1) % pitch
        elif max(w, h) < pitch * 1.9:
            continue
        else:
            (sx, ox), (sy, oy) = _axis(_lines(part.mean(0)), pitch), _axis(_lines(part.mean(1)), pitch)
            if min(sx, sy) < 0.6:       # not a grid (some lines may be a pixel off)
                continue
            ox, oy = (x + ox) % pitch, (y + oy) % pitch
        box = (x, y, x + w, y + h)
        for g in groups:                # large items can split one grid into several pieces
            if all(abs((a - b + pitch / 2) % pitch - pitch / 2) <= 1.5
                   for a, b in ((ox, g[0]), (oy, g[1]))):
                g[2] = (min(g[2][0], box[0]), min(g[2][1], box[1]),
                        max(g[2][2], box[2]), max(g[2][3], box[3]))
                break
        else:
            groups.append([ox, oy, box])
    return sorted(groups, key=lambda g: (g[2][2] - g[2][0]) * (g[2][3] - g[2][1]))


def find_slots(img):
    pitch, ox, oy = find_grid(img)
    windows = find_windows(img, pitch)
    if len(windows) < 2:
        return _split(img, pitch, ox, oy)
    slots = []
    for n, (ox, oy, box) in enumerate(windows):
        # a smaller window lying on top of a larger one hides the cells below it
        slots += _split(img, pitch, ox, oy, box, [w[2] for w in windows[:n]],
                        [w[2] for w in windows[n + 1:]])
    return slots


def _split(img, pitch, ox, oy, box=None, above=(), others=()):
    """Split the grid at offset (ox, oy) into items; only the part around box, if given."""
    H, W = img.shape[:2]
    xs = np.round(np.arange(ox, W + 2, pitch)).astype(int)
    ys = np.round(np.arange(oy, H + 2, pitch)).astype(int)
    if H - ys[-1] > pitch * 0.35:      # half-visible last row: names still readable
        ys = np.append(ys, round(ys[-1] + pitch))
    nx, ny = len(xs) - 1, len(ys) - 1
    q = int(pitch * 0.12)

    def vline(i, r):
        x = xs[i]
        return _is_border(img[ys[r] + q:ys[r + 1] - q, max(x - 1, 0):x + 3])

    def hline(i, c):
        y = ys[i]
        return _is_border(img[max(y - 1, 0):y + 3, xs[c] + q:xs[c + 1] - q].transpose(1, 0, 2))

    V = np.array([[vline(i, r) for i in range(nx + 1)] for r in range(ny)])
    Hh = np.array([[hline(i, c) for c in range(nx)] for i in range(ny + 1)])
    # the grid spans the outermost columns with borders in a good share of rows; lines in
    # between may be rare when the stash is full of large items
    if box is None:
        edges = np.flatnonzero(V.mean(0) > 0.25)
        if len(edges) < 2:
            raise ValueError("Could not make out the item borders in this screenshot.")
        cols, rows = range(edges[0], edges[-1]), range(ny)
    else:
        c0, c1 = (int(np.abs(xs - v).argmin()) for v in (box[0], box[2]))
        r0, r1 = (int(np.abs(ys - v).argmin()) for v in (box[1], box[3]))

        def free(r, c):             # cell is not part of another window
            return not any(xs[c] < b[2] - 4 and xs[c + 1] > b[0] + 4 and
                           ys[r] < b[3] - 4 and ys[r + 1] > b[1] + 4 for b in (*above, *others))

        def row_ok(r):              # highlighted or half-visible rows just outside the box
            return V[r, c0:c1 + 1].mean() > 0.5 and all(free(r, c) for c in range(c0, c1))

        def col_ok(c, edge):
            return V[r0:r1, edge].mean() > 0.5 and all(free(r, c) for r in range(r0, r1))

        while r0 > 0 and row_ok(r0 - 1):
            r0 -= 1
        while r1 < ny and row_ok(r1):
            r1 += 1
        while c0 > 0 and r1 > r0 and col_ok(c0 - 1, c0 - 1):
            c0 -= 1
        while c1 < nx and r1 > r0 and col_ok(c1, c1 + 1):
            c1 += 1
        cols, rows = range(c0, c1), range(r0, r1)
    seen, slots = set(), []
    if above:
        seen = {(r, c) for r in rows for c in cols
                if any(xs[c] < b[2] - 4 and xs[c + 1] > b[0] + 4 and
                       ys[r] < b[3] - 4 and ys[r + 1] > b[1] + 4 for b in above)}
    for r in rows:
        for c in cols:
            if (r, c) in seen:
                continue
            w = 1
            while c + w in cols and (r, c + w) not in seen and not V[r, c + w]:
                w += 1
            h = 1
            # a border runs below the whole item: a line below one of three cells is artwork, like the sticker of a car battery
            while r + h in rows and Hh[r + h, c:c + w].mean() < 0.4 \
                    and not any((r + h, b) in seen for b in range(c, c + w)):
                h += 1
            for a in range(r, r + h):
                for b in range(c, c + w):
                    seen.add((a, b))
            slots.append(Slot(int(xs[c]), int(ys[r]), w, h, pitch,
                              cut_top=r == rows[0] and not Hh[r, c:c + w].all(),
                              cut_bottom=r + h == rows[-1] + 1
                              and not Hh[r + h, c:c + w].all()))
    return [s for s in slots if not is_empty(img, s)]


def is_empty(img, s):
    """Plain dark grey with no name or artwork: a free stash slot."""
    x, y, w, h = s.rect()
    m = max(3, round(s.pitch * 0.06))
    if s.cut_bottom:            # below the visible part is other UI; a name would be on top
        h = round((s.h - 1) * s.pitch + s.pitch * 0.35)
    a = img[y + m:y + h - m, x + m:x + w - m].astype(int)
    return a.size > 0 and a.max() < 55 and a.std((0, 1)).max() < 6 \
        and (a.max(2) - a.min(2)).mean() < 4


def has_ammo_color(img, s):
    """The olive background of ammo (magazines have it too)."""
    x, y, w, h = s.rect()
    k = s.pitch / 84
    b, g, r = np.median(img[y + round(24 * k):y + round(40 * k),
                            x + round(4 * k):x + round(14 * k)].reshape(-1, 3), 0)
    return b < g * 0.8 and abs(g - r) < 8


def is_wishlisted(img, s):
    """Pale blue glow just inside all four edges (Tarkov's wishlist highlight).

    Compared with the pixels a little further in, so it works on any item background.
    """
    x, y, w, h = s.rect()
    q = int(s.pitch * 0.15)
    if y + h > img.shape[0] or x + w > img.shape[1]:
        return False

    def glow(edge, inner):          # both (length, thickness, 3)
        e = edge.astype(int)
        e = np.take_along_axis(e, e.sum(2).argmax(1)[:, None, None], 1)[:, 0]
        i = np.median(inner.astype(int), 1)
        hit = (e[:, 0] > 90) & (e[:, 0] >= e[:, 1]) & (e[:, 1] > e[:, 2] + 8) \
            & ((e - i)[:, :2].min(1) > 28)
        # artwork reaching the edge hides the contrast, but the glow is still clearly blue
        hit |= (e[:, 0] > 90) & (e[:, 1] > 80) & (e[:, 0] - e[:, 2] > 32)
        return hit.mean() > 0.55

    v = lambda a, b: glow(img[y + q:y + h - q, a:a + 2], img[y + q:y + h - q, b:b + 3])
    z = lambda a, b: glow(img[a:a + 2, x + q:x + w - q].transpose(1, 0, 2),
                          img[b:b + 3, x + q:x + w - q].transpose(1, 0, 2))
    return v(x + 2, x + 5) and v(x + w - 2, x + w - 7) \
        and z(y + 2, y + 5) and z(y + h - 2, y + h - 7)


class Reader:
    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR
        engine = RapidOCR()
        self.rec = getattr(engine, "text_rec", None) or engine.text_recognizer

    @staticmethod
    def crop(img, s, top=2, bottom=19, left_edge=2):
        """Text at the right edge of a slot; the default rows hold the name."""
        x, y, w, _ = s.rect()
        k = s.pitch / 84
        strip = img[y + round(top * k):y + round(bottom * k), x + round(left_edge * k):x + w]
        if strip.shape[0] < 4 or strip.shape[1] < 6:
            return None
        hi, lo = strip.max(2).astype(int), strip.min(2).astype(int)
        ink = ((lo > 125) & (hi - lo < 40)).any(0)
        left, gap = len(ink), 0
        for i in range(len(ink) - 1, -1, -1):
            if ink[i]:
                left, gap = i, 0
            else:
                gap += 1
                if gap > 11 * k:
                    break
        strip = strip[:, max(0, left - 4):]
        if strip.shape[1] < 6:
            return None
        strip = cv2.copyMakeBorder(strip, 2, 2, 4, 4, cv2.BORDER_REPLICATE)
        return cv2.resize(strip, None, fx=3 / k, fy=3 / k, interpolation=cv2.INTER_CUBIC)

    def read(self, img, slots):
        crops = [(s, self.crop(img, s)) for s in slots]
        crops = [(s, c) for s, c in crops if c is not None]
        if crops:
            res = self.rec([c for _, c in crops])[0]
            for (s, _), r in zip(crops, res):
                s.text, s.conf = r[0], float(r[1])

    def read_counts(self, img, slots):
        """Stack size in the bottom right corner. The game shows no number for a single one."""
        crops = []
        for s in slots:
            x, y, w, h = s.rect()
            k = s.pitch / 84
            if y + h > img.shape[0] + 2:        # number is outside the screenshot
                continue
            corner = img[y + round(66 * k):y + round(79 * k), x + round(60 * k):x + w - round(3 * k)]
            if corner.size and (corner.min(2) > 110).sum() < 8 * k * k:
                s.count = 1
            elif (c := self.crop(img, s, 63, 82, 38)) is not None:
                crops.append((s, c))
        if crops:
            for (s, c), r in zip(crops, self.rec([c for _, c in crops])[0]):
                if r[1] < 0.7:          # reads better alone than padded to the widest in a batch
                    r = max(r, self.rec([c])[0][0], key=lambda a: a[1])
                text = r[0].strip().translate(str.maketrans("OoØøQD", "000000"))
                s.count = int(text) if text.isdecimal() and 0 < int(text) < 1000 \
                    and r[1] >= 0.4 else None
