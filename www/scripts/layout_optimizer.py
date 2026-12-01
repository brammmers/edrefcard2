"""Place the boxes of a photo card so their leader lines stay readable.

A photo card (a data-driven mapping with a controller picture) has columns of
boxes beside the photo, each box joined to its control by a leader line. This
module chooses, for every box with an anchor point (``button_xy``):

* its order inside its column (the column is then packed top to bottom, each
  box as close as it can get to the height its leader runs at);
* its column, for boxes allowed to switch sides (controls near the middle);
* an optional detour (``leader_via_y``) above or below the hardware.

Boxes without an anchor point stay in their column, stacked at the bottom.

Leaders are modelled exactly as ``renderer._drawDataDrivenBox`` draws them:
horizontal from the box side facing the control, vertical at mid-distance,
horizontal to the control (a detour adds a last vertical drop). On a player's
card a box shrinks to its bound rows and slides to its leader height, so every
check also runs with all boxes shrunk to one and to two rows.

The search is simulated annealing on a cost that counts, in this order of
weight: conflicts (crossing leaders, near-parallel leaders, a leader through
another box or over another control's point), short elbows (a vertical step
of less than ``min_elbow`` pixels looks like a glitch), detours, then the
distance between each box and its leader height, and the total leader length.
Only the boxes a move displaces are recomputed, with vectorised checks.

Pure Python and numpy: no ImageMagick, so it runs anywhere, tests included.
"""

from __future__ import annotations

import copy
import dataclasses
import math
import random
import time
from dataclasses import dataclass, field

import numpy as np

# Same value as renderer._LEADER_EDGE (a test keeps them in sync): a straight
# leader leaves its box at least this far from the top and bottom edges.
LEADER_EDGE = 12


@dataclass(frozen=True)
class Params:
    """Geometry rules and cost weights (pixels of the card image)."""

    gap: int = 16                    # vertical space between two boxes of a column
    near: float = 28                 # parallel leaders closer than this are a conflict...
    min_overlap: float = 10          # ...when they run side by side over more than this
    over_radius: float = 45          # a leader passing this close to another control's point
    min_elbow: float = 150           # vertical steps shorter than this are penalised
    leader_edge: float = LEADER_EDGE
    shrinks: tuple[int, ...] = (104, 134)   # heights of a box shrunk to one and two rows
    via_steps: tuple[int, ...] = (-260, -200, -150, -110, 110, 150, 200, 260)
    conflict_weight: float = 100000
    elbow_weight: float = 20000
    # A detour bends the leader twice: worth it only to avoid a conflict, not
    # to save some leader length (at 1500 the F15EX card got 25 detours out of
    # 29 leaders, 10 of them useless).
    detour_weight: float = 60000
    start_temp: float = 300000
    end_temp: float = 1.84


@dataclass
class Column:
    """A column of boxes: left edge, width, and the vertical span it may use."""

    x: float
    width: float
    top: float
    bottom: float


@dataclass
class Problem:
    """What the annealer works on, built from a mapping by ``build_problem``."""

    columns: list[Column]
    anchored: list[dict]             # {index, label, px, py, h, column, allowed}
    loose: list[dict]                # {index, label, h, column}
    width: float
    height: float


@dataclass
class Result:
    boxes: dict[int, dict]           # mapping box index -> {box_xy, box_wh, leader_via_y}
    conflicts: list[dict]
    cost: float
    iterations: int
    elapsed: float
    restarts: int = 1
    details: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Problem definition

def derive_columns(mapping, tolerance=40):
    """Columns as the mapping already uses them: boxes grouped by left edge.

    Every column gets the same vertical span, from the highest box top to the
    lowest box bottom of the whole card, so the arrangement keeps the room
    the card already gives to its boxes."""
    boxes = [b for b in mapping.get('boxes', []) if b.get('box_xy') and b.get('box_wh')]
    if not boxes:
        raise ValueError('This mapping has no boxes to arrange.')
    top = min(b['box_xy'][1] for b in boxes)
    bottom = max(b['box_xy'][1] + b['box_wh'][1] for b in boxes)
    groups: list[list[dict]] = []
    for box in sorted(boxes, key=lambda b: b['box_xy'][0]):
        if groups and box['box_xy'][0] - groups[-1][0]['box_xy'][0] <= tolerance:
            groups[-1].append(box)
        else:
            groups.append([box])
    return [Column(x=min(b['box_xy'][0] for b in g), width=max(b['box_wh'][0] for b in g),
                   top=top, bottom=bottom) for g in groups]


def _column_of(box, columns):
    x = box['box_xy'][0]
    return min(range(len(columns)), key=lambda c: abs(columns[c].x - x))


def _edge_distance(px, column):
    if px < column.x:
        return column.x - px
    if px > column.x + column.width:
        return px - column.x - column.width
    return 0.0


def build_problem(mapping, columns=None, flexible=None, band=0.3):
    """Turn a mapping into a Problem.

    ``flexible``: labels of the boxes allowed to change column (any column).
    When None, a box may move to another column when its control is about as
    far from that column as from its own (within ``band`` of the two
    distances), which picks the controls near the middle of the photo."""
    if mapping.get('layout') == 'flow':
        raise ValueError('This mapping has no photo (flow layout): there are no leaders to arrange.')
    if any(b.get('no_chrome') for b in mapping.get('boxes', [])):
        raise ValueError('This mapping uses an imported sheet whose artwork draws its own leaders.')
    columns = list(columns) if columns else derive_columns(mapping)
    anchored, loose = [], []
    for index, box in enumerate(mapping.get('boxes', [])):
        home = _column_of(box, columns)
        height = float(box['box_wh'][1])
        label = box.get('label') or f'Group {index + 1}'
        anchor = box.get('button_xy')
        if not anchor:
            loose.append({'index': index, 'label': label, 'h': height, 'column': home})
            continue
        px, py = float(anchor[0]), float(anchor[1])
        if flexible is not None:
            allowed = list(range(len(columns))) if label in flexible else [home]
        else:
            d_home = _edge_distance(px, columns[home])
            allowed = [c for c, col in enumerate(columns)
                       if c == home or abs(_edge_distance(px, col) - d_home)
                       < band * (_edge_distance(px, col) + d_home)]
        anchored.append({'index': index, 'label': label, 'px': px, 'py': py, 'h': height,
                         'column': home, 'allowed': allowed})
    if not anchored:
        raise ValueError('No box has an anchor point: place the leaders first.')
    return Problem(columns=columns, anchored=anchored, loose=loose,
                   width=float(mapping['width']), height=float(mapping['height']))


# ---------------------------------------------------------------------------
# Reference geometry (plain Python, one box at a time). The annealer uses the
# vectorised copy below; tests check that both agree.

def leader_segments(box, shrink=None, edge=LEADER_EDGE):
    """Segments ((x1, y1), (x2, y2)) of a box's leader, as the renderer draws it.

    ``shrink``: height of the box on a player's card when only some of its
    rows are bound (the box slides to its leader height inside its area)."""
    x, y = box['box_xy']
    w, h = box['box_wh']
    px, py = box['button_xy']
    via = box.get('leader_via_y')
    level = via if via is not None else py
    if shrink and shrink < h:
        if y <= level <= y + h:
            y = min(max(level - shrink / 2, y), y + h - shrink)
        h = shrink
    sx = x + w if px >= x + w else x
    sy = level if y + edge <= level <= y + h - edge else y + h / 2
    mx = (sx + px) / 2
    if via is not None:
        return [((sx, sy), (mx, sy)), ((mx, sy), (mx, via)), ((mx, via), (px, via)),
                ((px, via), (px, py))]
    return [((sx, sy), (mx, sy)), ((mx, sy), (mx, py)), ((mx, py), (px, py))]


def segments_cross(s, t):
    """A horizontal and a vertical segment crossing strictly inside both."""
    (a1, b1), (a2, b2) = s
    (c1, d1), (c2, d2) = t
    sh, th = b1 == b2, d1 == d2
    if sh == th:
        return False
    if not sh:
        s, t = t, s
    (x1, y), (x2, _) = s
    (x, y1), (_, y2) = t
    return min(x1, x2) < x < max(x1, x2) and min(y1, y2) < y < max(y1, y2)


def segments_too_close(s, t, near=28, min_overlap=10):
    """Two parallel segments running side by side closer than ``near``."""
    (a1, b1), (a2, b2) = s
    (c1, d1), (c2, d2) = t
    if b1 == b2 and d1 == d2:
        return (abs(b1 - d1) < near and
                min(max(a1, a2), max(c1, c2)) - max(min(a1, a2), min(c1, c2)) > min_overlap)
    if a1 == a2 and c1 == c2:
        return (abs(a1 - c1) < near and
                min(max(b1, b2), max(d1, d2)) - max(min(b1, b2), min(d1, d2)) > min_overlap)
    return False


def find_conflicts(boxes, params=None):
    """Every conflict of a list of mapping boxes, as readable dicts.

    Boxes without an anchor point have no leader but still count as obstacles.
    One entry per pair of leaders (crossing or too close, in any of the shrink
    cases) and per leader over a control or through a box."""
    p = params or Params()
    found: dict[tuple, dict] = {}
    with_leader = [i for i, b in enumerate(boxes) if b.get('button_xy')]
    for shrink in (None, *p.shrinks):
        segs = {i: leader_segments(boxes[i], shrink, p.leader_edge) for i in with_leader}
        for n, i in enumerate(with_leader):
            for j in with_leader[n + 1:]:
                for s in segs[i]:
                    for t in segs[j]:
                        kind = ('crossing' if segments_cross(s, t) else
                                'too close' if segments_too_close(s, t, p.near, p.min_overlap)
                                else None)
                        if kind:
                            key = ('leaders', i, j)
                            if key not in found or kind == 'crossing':
                                found[key] = {'kind': kind, 'box': i, 'other': j}
        for i in with_leader:
            for (x1, y1), (x2, y2) in segs[i]:
                for j, other in enumerate(boxes):
                    if j == i:
                        continue
                    if other.get('button_xy'):
                        ox, oy = other['button_xy']
                        r = p.over_radius
                        if (min(x1, x2) - r < ox < max(x1, x2) + r and
                                min(y1, y2) - r < oy < max(y1, y2) + r):
                            found[('over', i, j)] = {'kind': 'over control', 'box': i, 'other': j}
                    bx, by = other['box_xy']
                    bw, bh = other['box_wh']
                    if not (max(x1, x2) < bx or min(x1, x2) > bx + bw or
                            max(y1, y2) < by or min(y1, y2) > by + bh):
                        found[('through', i, j)] = {'kind': 'through box', 'box': i, 'other': j}
    out = []
    for item in found.values():
        a = boxes[item['box']].get('label') or f"Group {item['box'] + 1}"
        b = boxes[item['other']].get('label') or f"Group {item['other'] + 1}"
        item['message'] = {
            'crossing': f'The leaders of "{a}" and "{b}" cross.',
            'too close': f'The leaders of "{a}" and "{b}" run too close side by side.',
            'over control': f'The leader of "{a}" passes over the control of "{b}".',
            'through box': f'The leader of "{a}" runs through the box "{b}".',
        }[item['kind']]
        out.append(item)
    return sorted(out, key=lambda c: (c['box'], c['other'], c['kind']))


# ---------------------------------------------------------------------------
# Fast geometry for the annealer
#
# Each leader is two horizontal segments (from the box to mid-distance, then
# to the control or to the detour height) and two vertical ones (at
# mid-distance, then the detour's drop onto the control: NaN when there is no
# detour, so every comparison with it is false). A zero-length segment never
# crosses nor runs beside another one, whatever orientation it is given, so
# this fixed orientation per slot matches the reference functions exactly.
#
# A box's leaders, all shrink cases, are one (6, K, 2) block: horizontal y,
# x low, x high, then vertical x, y low, y high; K shrink cases, 2 slots.

_NAN = math.nan
# The four (slot of a, slot of b) combinations of two segment pairs, per shrink case.
_SLOT_A = np.array([0, 0, 1, 1])
_SLOT_B = np.array([0, 1, 0, 1])
# Segment bounding boxes (x low, x high, y low, y high) from the block's values.
_BOUND_VALUE = np.array([[1, 1, 3, 3], [2, 2, 3, 3], [0, 0, 4, 4], [0, 0, 5, 5]])
_BOUND_SLOT = np.array([[0, 1, 0, 1]] * 4)


def _leader_block(x, w, y, h, px, py, via, shrinks, edge, min_elbow):
    """One box's leaders as a flat list (its (6, K, 2) block in C order), plus
    its elbow count, leader length (full box) and drift from its leader height."""
    level = py if via != via else via
    sx = x + w if px >= x + w else x
    mx = (sx + px) / 2
    h1lo, h1hi = (sx, mx) if sx < mx else (mx, sx)
    h2lo, h2hi = (mx, px) if mx < px else (px, mx)
    if via != via:
        drop = dlo = dhi = _NAN
    else:
        drop, dlo, dhi = (px, level, py) if level < py else (px, py, level)
    hy: list[float] = []
    vyl: list[float] = []
    vyh: list[float] = []
    elbows, first = 0, None
    for shrink in (None, *shrinks):
        if shrink is not None and shrink < h:
            hh = shrink
            ys = min(max(level - shrink / 2, y), y + h - shrink) if y <= level <= y + h else y
        else:
            hh, ys = h, y
        sy = level if ys + edge <= level <= ys + hh - edge else ys + hh / 2
        if first is None:
            first = sy
        step = abs(level - sy)
        if 0 < step < min_elbow:
            elbows += 1
        hy += (sy, level)
        if sy < level:
            vyl += (sy, dlo)
            vyh += (level, dhi)
        else:
            vyl += (level, dlo)
            vyh += (sy, dhi)
    k = len(shrinks) + 1
    flat = (hy + [h1lo, h2lo] * k + [h1hi, h2hi] * k + [mx, drop] * k + vyl + vyh)
    length = abs(mx - sx) + abs(level - first) + abs(px - mx) + (0 if via != via else abs(py - level))
    return flat, elbows, length, abs(y + h / 2 - level)


def _sides(blocks):
    """(n, 6, K, 2) blocks -> pair-check layouts for a and b (6, n, K*4) and
    segment bounds (4, n, K*4)."""
    n = blocks.shape[0]
    side_a = blocks[:, :, :, _SLOT_A].transpose(1, 0, 2, 3).reshape(6, n, -1)
    side_b = blocks[:, :, :, _SLOT_B].transpose(1, 0, 2, 3).reshape(6, n, -1)
    bounds = blocks[:, _BOUND_VALUE, :, _BOUND_SLOT].transpose(0, 2, 3, 1).reshape(4, n, -1)
    return side_a, side_b, bounds


def _leader_pairs(a, b, near, min_overlap):
    """(s, N) bool: leaders of a crossing or running too close to leaders of b,
    shrink case by shrink case (a and b laid out by _sides)."""
    ay, axl, axh, ax, ayl, ayh = a[:, :, None, :]
    by, bxl, bxh, bx, byl, byh = b[:, None, :, :]
    hit = (axl < bx) & (bx < axh) & (byl < ay) & (ay < byh)
    hit |= (bxl < ax) & (ax < bxh) & (ayl < by) & (by < ayh)
    hit |= (np.abs(ay - by) < near) & (np.minimum(axh, bxh) - np.maximum(axl, bxl) > min_overlap)
    hit |= (np.abs(ax - bx) < near) & (np.minimum(ayh, byh) - np.maximum(ayl, byl) > min_overlap)
    return hit.any(-1)


def _touching(bounds, rects):
    """(s, R) bool: a segment of each leader touching (bounds included) rectangle R.
    rects: (4, R) as x0, y0, x1, y1."""
    xl, xh, yl, yh = bounds[:, :, None, :]
    x0, y0, x1, y1 = rects[:, None, :, None]
    return ((xh >= x0) & (xl <= x1) & (yh >= y0) & (yl <= y1)).any(-1)


def _point_rects(px, py, r):
    """Rectangles a segment touches exactly when it passes strictly within r of
    the point (the bounds are moved by one float step)."""
    return np.stack((np.nextafter(px - r, np.inf), np.nextafter(py - r, np.inf),
                     np.nextafter(px + r, -np.inf), np.nextafter(py + r, -np.inf)))


# ---------------------------------------------------------------------------
# Annealer

class _Layout:
    """Current arrangement and its cached conflict matrices.

    ``via`` is a list with one entry per anchored box: the detour height, or
    NaN without detour. Rectangles are kept as one (4, R) array: the anchor
    points (as rectangles, see _point_rects), the anchored boxes, the loose
    boxes."""

    def __init__(self, problem: Problem, params: Params):
        self.p = params
        self.problem = problem
        an = problem.anchored
        self.n = len(an)
        self.pxl = [a['px'] for a in an]
        self.pyl = [a['py'] for a in an]
        self.hl = [a['h'] for a in an]
        self.allowed = [a['allowed'] for a in an]
        self.colx = [c.x for c in problem.columns]
        self.colw = [c.width for c in problem.columns]
        # loose boxes: bottom of their column, in their mapping order
        self.loose_pos = {}
        self.limit = []
        for c, col in enumerate(problem.columns):
            mine = [lb for lb in problem.loose if lb['column'] == c]
            y = col.bottom - sum(lb['h'] for lb in mine) - params.gap * max(len(mine) - 1, 0)
            self.limit.append(y - params.gap if mine else col.bottom)
            for lb in mine:
                self.loose_pos[lb['index']] = (col.x, y, col.width, lb['h'])
                y += lb['h'] + params.gap
        self.points = _point_rects(np.array(self.pxl), np.array(self.pyl), params.over_radius)
        self.lrect = np.array([(x, y, x + w, y + h) for x, y, w, h in
                               self.loose_pos.values()]).reshape(-1, 4).T

    # -- packing ----------------------------------------------------------
    def stack(self, column, order, via):
        """Tops of the boxes of one column, or None when they do not fit."""
        gap, col, h, py = self.p.gap, self.problem.columns[column], self.hl, self.pyl
        y, tops = col.top, []
        for i in order:
            level = py[i] if via[i] != via[i] else via[i]
            t = max(y, round(level - h[i] / 2))
            tops.append(t)
            y = t + h[i] + gap
        limit = self.limit[column]
        for k in range(len(order) - 1, -1, -1):
            if tops[k] + h[order[k]] > limit:
                tops[k] = limit - h[order[k]]
            limit = tops[k] - gap
        if tops and tops[0] < col.top:
            return None
        return tops

    def _blocks(self, items):
        """items: (box, top, column, via) -> blocks array and per-box scalars."""
        p = self.p
        flat, scalars = [], []
        for i, top, c, via in items:
            block, e, ln, dr = _leader_block(self.colx[c], self.colw[c], top, self.hl[i],
                                             self.pxl[i], self.pyl[i], via, p.shrinks,
                                             p.leader_edge, p.min_elbow)
            flat += block
            scalars.append((e, ln, dr))
        k = len(p.shrinks) + 1
        return np.array(flat, dtype=float).reshape(len(items), 6, k, 2), scalars

    def _box_rects(self, items):
        x0, y0, x1, y1 = [], [], [], []
        for i, top, c, _via in items:
            x0.append(self.colx[c])
            y0.append(top)
            x1.append(self.colx[c] + self.colw[c])
            y1.append(top + self.hl[i])
        return np.array((x0, y0, x1, y1), dtype=float)

    # -- full evaluation --------------------------------------------------
    def load(self, orders, via):
        """Set a whole arrangement; returns False when a column overflows."""
        n = self.n
        col, top = [0] * n, [0.0] * n
        for c, order in enumerate(orders):
            tops = self.stack(c, order, via)
            if tops is None:
                return False
            for i, t in zip(order, tops, strict=True):
                col[i], top[i] = c, t
        self.orders = [list(o) for o in orders]
        self.via = list(via)
        self.col, self.top = col, top
        items = [(i, top[i], col[i], self.via[i]) for i in range(n)]
        blocks, scalars = self._blocks(items)
        self.scalars = scalars
        self.elbows = sum(s[0] for s in scalars)
        self.length = sum(s[1] for s in scalars)
        self.drift = sum(s[2] for s in scalars)
        side_a, self.side_b, self.bounds = _sides(blocks)
        self.rects = np.concatenate((self.points, self._box_rects(items), self.lrect), 1)
        idx = np.arange(n)
        self.X = _leader_pairs(side_a, self.side_b, self.p.near, self.p.min_overlap)
        self.X[idx, idx] = False
        touch = _touching(self.bounds, self.rects)
        self.O, self.T = touch[:, :n], touch[:, n:]
        self.O[idx, idx] = False
        self.T[idx, idx] = False
        self.conflicts = (np.count_nonzero(self.X) // 2 + np.count_nonzero(self.O) +
                          np.count_nonzero(self.T))
        self.cost = self._cost(self.conflicts, self.elbows, self.length, self.drift, self.via)
        return True

    def _cost(self, conflicts, elbows, length, drift, via):
        p = self.p
        detours = sum(1 for v in via if v == v)
        return (conflicts * p.conflict_weight + elbows * p.elbow_weight +
                detours * p.detour_weight + drift + length)

    # -- incremental evaluation -------------------------------------------
    def propose(self, orders, via, columns):
        """Cost of a changed arrangement (only ``columns`` changed), recomputing
        only the boxes that moved. Returns (cost, pending) or None (overflow)."""
        old_via, old_top, old_col = self.via, self.top, self.col
        items = []
        for c in columns:
            tops = self.stack(c, orders[c], via)
            if tops is None:
                return None
            for i, t in zip(orders[c], tops, strict=True):
                v = via[i]
                if t != old_top[i] or c != old_col[i] or not (
                        v == old_via[i] or (v != v and old_via[i] != old_via[i])):
                    items.append((i, t, c, v))
        if not items:
            return self.cost, None
        n = self.n
        S = np.array([it[0] for it in items])
        blocks, scalars = self._blocks(items)
        side_a, side_bs, bounds_s = _sides(blocks)
        side_b = self.side_b.copy()
        side_b[:, S] = side_bs
        bounds = self.bounds.copy()
        bounds[:, S] = bounds_s
        rects = self.rects.copy()
        rects[:, n + S] = self._box_rects(items)
        rows = np.arange(len(items))
        p = self.p
        Xr = _leader_pairs(side_a, side_b, p.near, p.min_overlap)
        Xr[rows, S] = False
        touch = _touching(bounds_s, rects)
        Or, Tr = touch[:, :n], touch[:, n:]
        Or[rows, S] = False
        Tr[rows, S] = False
        Tc = _touching(bounds, rects[:, n + S])
        Tc[S, rows] = False
        X, Ov, T = self.X, self.O, self.T
        XS, TS = X[S], T[S]
        cnz = np.count_nonzero
        old = (cnz(XS) - cnz(XS[:, S]) // 2 + cnz(Ov[S]) + cnz(TS) + cnz(T[:, S]) -
               cnz(TS[:, S]))
        new = (cnz(Xr) - cnz(Xr[:, S]) // 2 + cnz(Or) + cnz(Tr) + cnz(Tc) - cnz(Tr[:, S]))
        conflicts = self.conflicts - old + new
        elbows, length, drift = self.elbows, self.length, self.drift
        for (i, *_), (e, ln, dr) in zip(items, scalars, strict=True):
            oe, oln, odr = self.scalars[i]
            elbows += e - oe
            length += ln - oln
            drift += dr - odr
        cost = self._cost(conflicts, elbows, length, drift, via)
        return cost, (items, S, side_b, bounds, rects, Xr, Or, Tr, Tc, scalars,
                      conflicts, elbows, length, drift)

    def accept(self, orders, via, cost, pending):
        self.orders = orders
        self.via = via
        self.cost = cost
        if pending is None:
            return
        (items, S, side_b, bounds, rects, Xr, Or, Tr, Tc, scalars,
         self.conflicts, self.elbows, self.length, self.drift) = pending
        for (i, top, c, _via), sc in zip(items, scalars, strict=True):
            self.top[i], self.col[i], self.scalars[i] = top, c, sc
        self.side_b, self.bounds, self.rects = side_b, bounds, rects
        self.X[S, :] = Xr
        self.X[:, S] = Xr.T
        self.O[S, :] = Or
        self.T[:, S] = Tc
        self.T[S, :] = Tr


def _initial_orders(problem):
    orders: list[list[int]] = [[] for _ in problem.columns]
    for i, a in enumerate(problem.anchored):
        orders[a['column']].append(i)
    for order in orders:
        order.sort(key=lambda i: (problem.anchored[i]['py'], -problem.anchored[i]['px']))
    return orders


def _current_start(problem, mapping):
    """Column orders and detours of the mapping as it is now."""
    boxes = mapping['boxes']
    orders: list[list[int]] = [[] for _ in problem.columns]
    for i, a in enumerate(problem.anchored):
        orders[a['column']].append(i)
    for order in orders:
        order.sort(key=lambda i: boxes[problem.anchored[i]['index']]['box_xy'][1])
    via = []
    for a in problem.anchored:
        v = boxes[a['index']].get('leader_via_y')
        via.append(math.nan if v is None else float(v))
    return orders, via


def _random_move(lay, rnd, flexible, steps, height):
    """One random change: (orders, via, touched columns), or None."""
    orders = [list(o) for o in lay.orders]
    via = lay.via
    r = rnd.random()
    c = rnd.randrange(len(orders))
    order = orders[c]
    if r < 0.3:
        if len(order) < 2:
            return None
        i, j = rnd.sample(range(len(order)), 2)
        order[i], order[j] = order[j], order[i]
        return orders, via, [c]
    if r < 0.55:
        if len(order) < 2:
            return None
        i, j = rnd.sample(range(len(order)), 2)
        order.insert(j, order.pop(i))
        return orders, via, [c]
    if r < 0.7:
        if not flexible:
            return None
        box = rnd.choice(flexible)
        here = lay.col[box]
        dest = rnd.choice([k for k in lay.allowed[box] if k != here])
        orders[here].remove(box)
        orders[dest].insert(rnd.randrange(len(orders[dest]) + 1), box)
        return orders, via, [here, dest]
    box = rnd.randrange(lay.n)
    step = rnd.choice(steps)
    via = list(via)
    via[box] = math.nan if step is None else lay.pyl[box] + step
    if via[box] == via[box] and not (0 <= via[box] < height):
        return None
    return orders, via, [lay.col[box]]


def _all_moves(lay, rnd, flexible, steps, height):
    """Every single change of the current arrangement, in random order."""
    moves = []
    for c, order in enumerate(lay.orders):
        for i in range(len(order)):
            for j in range(len(order)):
                if i < j:
                    moves.append(('swap', c, i, j))
                if i != j:
                    moves.append(('move', c, i, j))
    for box in flexible:
        for dest in lay.allowed[box]:
            if dest != lay.col[box]:
                for k in range(len(lay.orders[dest]) + 1):
                    moves.append(('side', box, dest, k))
    for box in range(lay.n):
        for step in steps:
            moves.append(('via', box, step, 0))
    rnd.shuffle(moves)
    for kind, a, b, c in moves:
        orders = [list(o) for o in lay.orders]
        via = lay.via
        if kind == 'swap':
            orders[a][b], orders[a][c] = orders[a][c], orders[a][b]
            yield orders, via, [a]
        elif kind == 'move':
            orders[a].insert(c, orders[a].pop(b))
            yield orders, via, [a]
        elif kind == 'side':
            here = lay.col[a]
            orders[here].remove(a)
            orders[b].insert(c, a)
            yield orders, via, [here, b]
        else:
            value = math.nan if b is None else lay.pyl[a] + b
            if value == value and not (0 <= value < height):
                continue
            if value == lay.via[a] or (value != value and lay.via[a] != lay.via[a]):
                continue
            via = list(via)
            via[a] = value
            yield orders, via, [lay.col[a]]


def _polish(lay, rnd, flexible, steps, height, deadline=None):
    """Greedy descent: apply any single change that lowers the cost, until none does."""
    evaluations = 0
    improved = True
    while improved:
        improved = False
        for orders, via, touched in _all_moves(lay, rnd, flexible, steps, height):
            if deadline is not None and time.perf_counter() >= deadline:
                return evaluations
            evaluations += 1
            proposal = lay.propose(orders, via, touched)
            if proposal is not None and proposal[0] < lay.cost - 1e-9:
                lay.accept(orders, via, *proposal)
                improved = True
                break
    return evaluations


def _search(problem, params, iterations, time_limit, seed, start=None, anneal=True):
    """One annealing run (from ``start``, or from the boxes sorted by anchor
    height) then a greedy polish. Returns ((cost, orders, via), evaluations);
    (None, 0) when ``start`` does not fit."""
    rnd = random.Random(seed)
    lay = _Layout(problem, params)
    n = lay.n
    t0 = time.perf_counter()
    deadline = t0 + time_limit if time_limit is not None else None
    orders, via = start if start is not None else (_initial_orders(problem), [math.nan] * n)
    if not lay.load(orders, via):
        if start is not None:
            return None, 0
        raise ValueError('The boxes do not fit in their columns: make the columns taller '
                         'or the boxes smaller.')
    flexible = [i for i in range(n) if len(lay.allowed[i]) > 1]
    steps = (None, *params.via_steps)
    best = (lay.cost, [list(o) for o in lay.orders], list(lay.via))
    ratio = params.end_temp / params.start_temp
    done = 0
    # with a time limit, about 3/4 of it anneals and the rest polishes
    anneal_end = t0 + 0.75 * time_limit if time_limit is not None else None
    while anneal:
        if iterations is not None and done >= iterations:
            break
        now = time.perf_counter()
        if anneal_end is not None and now >= anneal_end:
            break
        if iterations is not None:
            progress = done / iterations
        else:
            assert anneal_end is not None
            progress = (now - t0) / (anneal_end - t0)
        temp = params.start_temp * ratio ** progress
        done += 1
        move = _random_move(lay, rnd, flexible, steps, problem.height)
        if move is None:
            continue
        orders, via, touched = move
        proposal = lay.propose(orders, via, touched)
        if proposal is None:
            continue
        cost, pending = proposal
        if cost < lay.cost or rnd.random() < math.exp((lay.cost - cost) / max(temp, 1e-9)):
            lay.accept(orders, via, cost, pending)
            if cost < best[0]:
                best = (cost, [list(o) for o in orders], list(via))
    lay.load(best[1], best[2])
    done += _polish(lay, rnd, flexible, steps, problem.height, deadline)
    return (lay.cost, [list(o) for o in lay.orders], list(lay.via)), done


def _placed(problem, lay):
    out = {}
    for i, a in enumerate(problem.anchored):
        col = problem.columns[lay.col[i]]
        via = lay.via[i]
        out[a['index']] = {'box_xy': [int(round(col.x)), int(round(lay.top[i]))],
                           'box_wh': [int(round(col.width)), int(round(a['h']))],
                           'leader_via_y': None if via != via else int(round(via))}
    for index, (x, y, w, h) in lay.loose_pos.items():
        out[index] = {'box_xy': [int(round(x)), int(round(y))],
                      'box_wh': [int(round(w)), int(round(h))]}
    return out


def arrange(mapping, *, columns=None, flexible=None, params=None, iterations=None,
            time_limit=None, restarts=1, seed=0, from_current=True):
    """Arrange the boxes of a photo mapping. Returns a Result.

    Each restart anneals from the boxes sorted by anchor height, then polishes
    greedily. With ``from_current``, the mapping's own arrangement is polished
    too, so the result is never worse than what the card has (in this model).
    Give ``iterations`` (per restart) or ``time_limit`` (seconds, shared by all
    runs); with neither, 20000 iterations per restart. The mapping itself is
    not modified: apply the result with ``apply_layout``."""
    params = params or Params()
    problem = build_problem(mapping, columns, flexible)
    if iterations is None and time_limit is None:
        iterations = 20000
    restarts = max(1, int(restarts))
    t0 = time.perf_counter()
    # (seed, start, anneal, share of the time limit): polishing the current
    # arrangement is quick, so it gets a smaller share
    runs = [(seed + k, None, True, 1.0) for k in range(restarts)]
    if from_current:
        runs.append((seed, _current_start(problem, mapping), False, 0.25))
    best, total = None, 0
    for k, (run_seed, start, anneal, share) in enumerate(runs):
        limit = None
        if time_limit is not None:
            left = time_limit - (time.perf_counter() - t0)
            limit = max(0.05, left * share / sum(r[3] for r in runs[k:]))
        run, done = _search(problem, params, iterations, limit, run_seed, start, anneal)
        total += done
        if run is not None and (best is None or run[0] < best[0]):
            best = run
    assert best is not None
    lay = _Layout(problem, params)
    lay.load(best[1], best[2])
    boxes = _placed(problem, lay)
    _drop_useless_detours(mapping, boxes, params)
    conflicts = find_conflicts(apply_layout(mapping, boxes)['boxes'], params)
    return Result(boxes=boxes, conflicts=conflicts, cost=lay.cost, iterations=total,
                  elapsed=time.perf_counter() - t0, restarts=restarts,
                  details={'columns': [vars(c) for c in problem.columns],
                           'flexible': [a['label'] for a in problem.anchored
                                        if len(a['allowed']) > 1]})


def _drop_useless_detours(mapping, boxes, params):
    """Remove, in place, every detour whose removal adds no conflict.

    The search keeps a detour when dropping it would move the boxes of its
    column; with the boxes left where they are, many detours avoid nothing."""
    count = len(find_conflicts(apply_layout(mapping, boxes)['boxes'], params))
    for index in sorted(boxes):
        if boxes[index].get('leader_via_y') is None:
            continue
        via = boxes[index]['leader_via_y']
        boxes[index]['leader_via_y'] = None
        if len(find_conflicts(apply_layout(mapping, boxes)['boxes'], params)) > count:
            boxes[index]['leader_via_y'] = via


# ---------------------------------------------------------------------------
# A player's card: only the boxes this player binds are drawn

# Boxes of one column further apart than this belong to different stacks.
STACK_SPLIT = 250
# A stack may grow down to this far from the bottom edge of the card.
BOTTOM_MARGIN = 40

def _isotonic_l1(targets):
    """Non-decreasing sequence closest to ``targets`` (sum of distances):
    pool adjacent violators, each pool at the median of its targets."""
    pools: list[list[float]] = []
    for t in targets:
        pools.append([t])
        while len(pools) > 1 and _median(pools[-2]) > _median(pools[-1]):
            last = pools.pop()
            pools[-1].extend(last)
    out: list[float] = []
    for pool in pools:
        out += [_median(pool)] * len(pool)
    return out


def _median(values):
    s = sorted(values)
    return s[(len(s) - 1) // 2]


def _level(box):
    via = box.get('leader_via_y')
    return via if via is not None else box['button_xy'][1]


def _pack_column(items, top, bottom, gap):
    """Tops for (box, height) items kept in order, each as close as possible to
    its leader height (anchor-less boxes to where they are), between ``top``
    and ``bottom``. None when they do not fit."""
    offsets, total = [], 0.0
    for _, h in items:
        offsets.append(total)
        total += h + gap
    total -= gap
    if total > bottom - top:
        return None
    wanted = [(_level(b) - h / 2 if b.get('button_xy') else b['box_xy'][1]) - o
              for (b, h), o in zip(items, offsets, strict=True)]
    z = [min(max(v, top), bottom - total) for v in _isotonic_l1(wanted)]
    return [v + o for v, o in zip(z, offsets, strict=True)]


def _static_shown(box, height, edge=LEADER_EDGE):
    """Where the renderer draws a shrunk box left in its reserved area."""
    x, y = box['box_xy']
    w, reserved = box['box_wh']
    height = min(height, reserved)
    if box.get('button_xy'):
        level = _level(box)
        if y <= level <= y + reserved:
            y = min(max(level - height / 2, y), y + reserved - height)
    return {**box, 'box_xy': [x, y], 'box_wh': [w, height]}


def _stacks(mapping, split=STACK_SPLIT):
    """The stacks of boxes of a photo card: (top, bottom, column, limit) per
    run of boxes of one column, a new run starting after a vertical gap wider
    than ``split`` (a card with several photos, such as the URSA MINOR, has
    one stack per photo). A shown box moves only inside its own stack, never
    above its top (the title is there) and down to ``limit``: the next stack
    of the column, or the bottom margin of the card, since the room below a
    stack is empty."""
    columns = derive_columns(mapping)
    stacks = []
    for c in range(len(columns)):
        members = sorted((b for b in mapping['boxes'] if _column_of(b, columns) == c),
                         key=lambda b: b['box_xy'][1])
        run = None
        for b in members:
            y, h = b['box_xy'][1], b['box_wh'][1]
            if run is not None and y - run[1] <= split:
                run[1] = max(run[1], y + h)
            else:
                run = [y, y + h, c]
                stacks.append(run)
    floor = float(mapping.get('height') or 0) - BOTTOM_MARGIN
    out = []
    for top, bottom, c in stacks:
        below = [t for t, _b, col in stacks if col == c and t > top]
        limit = min(below) - Params().gap if below else floor
        out.append((top, bottom, c, max(bottom, limit)))
    return out


def _stack_of(box, stacks, columns):
    """Index of the stack of the full card that holds this box: same column,
    nearest vertical span."""
    c = _column_of(box, columns)
    y = box['box_xy'][1]
    best, distance = None, math.inf
    for s, (top, bottom, column, _limit) in enumerate(stacks):
        if column != c:
            continue
        d = 0 if top <= y <= bottom else min(abs(y - top), abs(y - bottom))
        if d < distance:
            best, distance = s, d
    return best


def reflow_shown(mapping, shown, heights, static_heights, params=None, small_heights=None):
    """Re-place the boxes drawn on a player's card.

    A photo card is arranged for all its boxes; a player's card drops the
    boxes this player does not bind, and the others used to stay where the
    full card put them, with bent leaders next to empty room. Here each
    stack of shown boxes (see ``_stacks``) keeps its order and every box
    slides as close as it can to the height its leader runs at, inside the
    stack's span; then each detour that no longer avoids anything is dropped.

    ``shown``: the boxes drawn (same order as in the mapping), ``heights``:
    their heights once re-placed, ``static_heights``: their shrunk heights in
    their reserved areas (the previous rendering), ``small_heights``: their
    heights with the previous text size once re-placed (default: the same as
    ``static_heights``; the renderer adds a full header). Returns the boxes to draw:
    copies for the re-placed ones, marked ``_reflow`` 'natural' (new height)
    or 'static' (previous height: no room for the new ones, or fewer straight
    leaders with them),
    the very objects of ``shown`` for a stack without room even for those; or None when the previous rendering
    should stay: an imported sheet, nothing re-placed, or more conflicts than
    before.
    """
    p = params or Params()
    checks = dataclasses.replace(p, shrinks=())
    small_heights = small_heights or [min(h, b['box_wh'][1]) for b, h in zip(shown, static_heights,
                                                                            strict=True)]
    if (mapping.get('layout') == 'flow' or not shown
            or any(b.get('no_chrome') for b in mapping.get('boxes', []))):
        return None
    stacks = _stacks(mapping)
    before = [_static_shown(b, h) for b, h in zip(shown, static_heights, strict=True)]
    baseline = len(find_conflicts(before, checks))
    columns = derive_columns(mapping)
    homes = [_stack_of(b, stacks, columns) for b in shown]

    def place(vias, kinds, grow):
        """(boxes to draw, boxes as drawn for the checks, bent leaders).
        ``kinds``: the text sizes tried per stack, in order of preference
        ('natural' new heights, 'static' previous ones), the one leaving the
        fewest bent leaders winning; ``grow``: whether a stack may grow into
        the empty room below it. A stack whose boxes do not fit keeps them
        as they are: the very objects of ``shown``."""
        draw, drawn, total_bent = list(shown), list(before), 0
        for s, (top, bottom, _column, limit) in enumerate(stacks):
            members = [i for i in range(len(shown)) if homes[i] == s]
            members.sort(key=lambda i: (shown[i]['box_xy'][1], i))
            best = None
            for kind in kinds:
                items = []
                for i in members:
                    b = {k: v for k, v in shown[i].items() if k != 'leader_via_y'}
                    if vias[i] is not None:
                        b['leader_via_y'] = vias[i]
                    b['_reflow'] = kind
                    items.append((b, small_heights[i] if kind == 'static' else heights[i]))
                tops = _pack_column(items, top, limit if grow else bottom, p.gap)
                if tops is None:
                    continue
                bent = sum(1 for (b, h), y in zip(items, tops, strict=True)
                           if b.get('button_xy') and not
                           y + p.leader_edge <= _level(b) <= y + h - p.leader_edge)
                if best is None or bent < best[0]:
                    best = (bent, items, tops)
            if best is None:
                total_bent += sum(1 for i in members if shown[i].get('button_xy'))
                continue
            bent, items, tops = best
            total_bent += bent
            for i, (b, h), y in zip(members, items, tops, strict=True):
                b['box_xy'] = [b['box_xy'][0], int(round(y))]
                b['box_wh'] = [b['box_wh'][0], int(math.ceil(h))]
                draw[i] = drawn[i] = b
        return draw, drawn, total_bent

    def attempt(kinds, grow):
        """Place, then drop each detour that no longer avoids anything.
        Returns (conflicts, bent leaders, boxes to draw) or None."""
        vias = [b.get('leader_via_y') for b in shown]
        placed, checked, bent = place(vias, kinds, grow)
        if all(a is b for a, b in zip(placed, shown, strict=True)):
            return None
        count = len(find_conflicts(checked, checks))
        for i in range(len(shown)):
            if vias[i] is None or placed[i] is shown[i]:
                continue
            trial = vias[:i] + [None] + vias[i + 1:]
            candidate, candidate_checked, candidate_bent = place(trial, kinds, grow)
            n = len(find_conflicts(candidate_checked, checks))
            if n <= count:
                vias, placed, count, bent = trial, candidate, n, candidate_bent
        return count, bent, placed

    # Several ways to re-place the boxes; the best one that adds no conflict
    # wins (fewest conflicts, then fewest bent leaders, in this order of
    # preference on a tie). A variant can fail where another works: bigger
    # text or a grown stack may cross a leader that the plain one avoids.
    best = None
    for kinds, grow in ((('natural', 'static'), True), (('static',), True),
                        (('natural', 'static'), False), (('static',), False)):
        result = attempt(kinds, grow)
        if result is None or result[0] > baseline:
            continue
        if best is None or result[:2] < best[:2]:
            best = result
    return best[2] if best else None


def apply_layout(mapping, boxes):
    """A copy of the mapping with the arranged positions (and detours) applied."""
    out = copy.deepcopy(mapping)
    for index, placed in boxes.items():
        box = out['boxes'][index]
        box['box_xy'] = list(placed['box_xy'])
        box['box_wh'] = list(placed['box_wh'])
        if 'leader_via_y' in placed:
            if placed['leader_via_y'] is None:
                box.pop('leader_via_y', None)
            else:
                box['leader_via_y'] = placed['leader_via_y']
    return out
