"""The offline guesser: a point-cloud recognizer and a dozen doodles to compare with.

The matching is the $P recognizer (Vatavu, Anthony and Wobbrock, "Gestures as Point Clouds",
ICMI 2012): every drawing is resampled to the same number of points, scaled and centred, and
compared with each template as an unordered cloud, so the order and direction of the strokes
don't matter. That suits a hand in the air, which draws a house roof first as often as last.
The templates are drawn here, in code, from simple geometry; no dataset is used.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .drawing import Drawing, Point

N = 48  # points a cloud


@dataclass(frozen=True)
class Match:
    name: str
    distance: float  # smaller is closer; 0 is the template itself


def _cloud(drawing: Drawing, n: int = N) -> list[Point]:
    tagged = [(x, y, i) for i, stroke in enumerate(drawing.strokes) for x, y in stroke]
    if not tagged:
        raise ValueError("an empty drawing")
    length = sum(math.dist(a[:2], b[:2]) for a, b in zip(tagged, tagged[1:]) if a[2] == b[2])
    if length == 0:  # dots only
        return [(0.0, 0.0)] * n
    step = length / (n - 1)
    out: list[Point] = [tagged[0][:2]]
    gone = 0.0
    points = list(tagged)
    i = 1
    while i < len(points):
        a, b = points[i - 1], points[i]
        if a[2] == b[2]:
            d = math.dist(a[:2], b[:2])
            if gone + d >= step and d > 0:
                t = (step - gone) / d
                q = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]), a[2])
                out.append(q[:2])
                points.insert(i, q)
                gone = 0.0
            else:
                gone += d
        i += 1
    while len(out) < n:
        out.append(points[-1][:2])
    out = out[:n]
    # scale to the unit square, the shape kept, then centre on the centroid
    xs, ys = zip(*out)
    size = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    scaled = [((x - min(xs)) / size, (y - min(ys)) / size) for x, y in out]
    cx, cy = sum(x for x, _ in scaled) / n, sum(y for _, y in scaled) / n
    return [(x - cx, y - cy) for x, y in scaled]


def _cloud_distance(a: list[Point], b: list[Point], start: int) -> float:
    n = len(a)
    matched = [False] * n
    total = 0.0
    i = start
    while True:
        best, index = math.inf, -1
        for j in range(n):
            if not matched[j]:
                d = math.dist(a[i], b[j])
                if d < best:
                    best, index = d, j
        matched[index] = True
        total += (1 - ((i - start + n) % n) / n) * best
        i = (i + 1) % n
        if i == start:
            return total


def _greedy_match(a: list[Point], b: list[Point]) -> float:
    n = len(a)
    step = max(1, math.floor(n ** 0.5))
    return min(min(_cloud_distance(a, b, i), _cloud_distance(b, a, i)) for i in range(0, n, step))


class Recognizer:
    def __init__(self, templates: dict[str, list[Drawing]] | None = None) -> None:
        self.templates: list[tuple[str, list[Point]]] = []
        for name, drawings in (templates or TEMPLATES).items():
            for drawing in drawings:
                self.templates.append((name, _cloud(drawing)))

    def matches(self, drawing: Drawing) -> list[Match]:
        """Each name once, closest first."""
        cloud = _cloud(drawing)
        best: dict[str, float] = {}
        for name, template in self.templates:
            d = _greedy_match(cloud, template)
            best[name] = min(d, best.get(name, math.inf))
        return [Match(name, d) for name, d in sorted(best.items(), key=lambda item: item[1])]


# The doodles -----------------------------------------------------------------------------------


def _arc(cx: float, cy: float, rx: float, ry: float, start: float, end: float, n: int = 24) -> list[Point]:
    return [(cx + rx * math.cos(start + (end - start) * i / (n - 1)), cy + ry * math.sin(start + (end - start) * i / (n - 1))) for i in range(n)]


def _circle(cx: float, cy: float, r: float, n: int = 28) -> list[Point]:
    return _arc(cx, cy, r, r, -math.pi / 2, 1.5 * math.pi, n)


def _mirror(drawing: Drawing) -> Drawing:
    return Drawing([[(1 - x, y) for x, y in s] for s in drawing.strokes])


def _rotate(drawing: Drawing, degrees: float) -> Drawing:
    """Turned about the middle: an arrow points any way a hand draws it."""
    a = math.radians(degrees)
    cos, sin = math.cos(a), math.sin(a)
    return Drawing([[(0.5 + (x - 0.5) * cos - (y - 0.5) * sin, 0.5 + (x - 0.5) * sin + (y - 0.5) * cos) for x, y in s]
                    for s in drawing.strokes])


def _sun(rays: int) -> Drawing:
    disc = _circle(0.5, 0.5, 0.22)
    spokes = [
        [(0.5 + 0.3 * math.cos(a), 0.5 + 0.3 * math.sin(a)), (0.5 + 0.48 * math.cos(a), 0.5 + 0.48 * math.sin(a))]
        for a in (2 * math.pi * k / rays for k in range(rays))
    ]
    return Drawing([disc, *spokes])


def _heart(halves: bool) -> Drawing:
    def at(t: float) -> Point:
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        return (0.5 + x / 36, 0.45 - y / 36)

    if halves:
        return Drawing([[at(math.pi * i / 20) for i in range(21)], [at(-math.pi * i / 20) for i in range(21)]])
    return Drawing([[at(2 * math.pi * i / 40) for i in range(41)]])


def _star(drawn: bool) -> Drawing:
    outer = [(0.5 + 0.48 * math.cos(-math.pi / 2 + 2 * math.pi * k / 5), 0.52 + 0.48 * math.sin(-math.pi / 2 + 2 * math.pi * k / 5)) for k in range(5)]
    if drawn:  # the one-line star: every second point
        return Drawing([[outer[k % 5] for k in (0, 2, 4, 1, 3, 0)]])
    inner = [(0.5 + 0.2 * math.cos(-math.pi / 2 + math.pi / 5 + 2 * math.pi * k / 5), 0.52 + 0.2 * math.sin(-math.pi / 2 + math.pi / 5 + 2 * math.pi * k / 5)) for k in range(5)]
    path = [p for pair in zip(outer, inner) for p in pair]
    return Drawing([path + [outer[0]]])


def _fish(one_line: bool) -> Drawing:
    if one_line:  # the old curve that crosses itself into a tail
        return Drawing([_arc(0.45, 0.5, 0.38, 0.22, -0.15 * math.pi, -1.85 * math.pi, 30)[::-1] + [(0.95, 0.25)]])
    body = _arc(0.42, 0.5, 0.32, 0.2, 0, 2 * math.pi, 30)
    tail = [(0.74, 0.5), (0.95, 0.3), (0.95, 0.7), (0.74, 0.5)]
    return Drawing([body, tail, [(0.25, 0.45)]])


def _tree(round_top: bool) -> Drawing:
    trunk = [(0.44, 0.97), (0.44, 0.62), (0.56, 0.62), (0.56, 0.97)]
    if round_top:
        return Drawing([trunk, _circle(0.5, 0.36, 0.28)])
    return Drawing([trunk, [(0.15, 0.62), (0.5, 0.03), (0.85, 0.62), (0.15, 0.62)]])


def _cat(whiskers: bool) -> Drawing:
    face = _circle(0.5, 0.58, 0.32)
    ears = [[(0.24, 0.42), (0.26, 0.1), (0.44, 0.27)], [(0.56, 0.27), (0.74, 0.1), (0.76, 0.42)]]
    eyes = [[(0.38, 0.52)], [(0.62, 0.52)]]
    strokes = [face, *ears, *eyes]
    if whiskers:
        strokes += [[(0.42, 0.68), (0.08, 0.62)], [(0.42, 0.72), (0.08, 0.78)], [(0.58, 0.68), (0.92, 0.62)], [(0.58, 0.72), (0.92, 0.78)]]
    return Drawing(strokes)


def _cup(top: bool) -> Drawing:
    body = [(0.15, 0.15), (0.2, 0.88), (0.65, 0.88), (0.7, 0.15)]
    handle = _arc(0.72, 0.48, 0.16, 0.18, -math.pi / 2, math.pi / 2, 14)
    strokes = [body, handle]
    if top:
        strokes.append(_arc(0.425, 0.15, 0.275, 0.06, 0, 2 * math.pi, 20))
    return Drawing(strokes)


def _arrow() -> Drawing:
    return Drawing([[(0.05, 0.5), (0.95, 0.5)], [(0.68, 0.25), (0.95, 0.5), (0.68, 0.75)]])


def _smiley(eyes_as_lines: bool) -> Drawing:
    eyes = [[(0.37, 0.33), (0.37, 0.45)], [(0.63, 0.33), (0.63, 0.45)]] if eyes_as_lines else [[(0.37, 0.4)], [(0.63, 0.4)]]
    return Drawing([_circle(0.5, 0.5, 0.45), *eyes, _arc(0.5, 0.55, 0.25, 0.2, 0.15 * math.pi, 0.85 * math.pi, 14)])


def _moon() -> Drawing:
    """A crescent opening to the right: the outer edge round the left, the inner edge back."""
    outer = _arc(0.5, 0.5, 0.45, 0.45, 0.3 * math.pi, 1.7 * math.pi, 26)
    inner = _arc(0.66, 0.5, 0.36, 0.36, 1.62 * math.pi, 0.38 * math.pi, 20)
    return Drawing([outer + inner + [outer[0]]])


def _house(door: bool) -> Drawing:
    walls = [(0.15, 0.45), (0.15, 0.95), (0.85, 0.95), (0.85, 0.45), (0.15, 0.45)]
    roof = [(0.08, 0.48), (0.5, 0.06), (0.92, 0.48)]
    strokes = [walls, roof]
    if door:
        strokes.append([(0.42, 0.95), (0.42, 0.68), (0.58, 0.68), (0.58, 0.95)])
    return Drawing(strokes)


TEMPLATES: dict[str, list[Drawing]] = {
    "ball": [Drawing([_circle(0.5, 0.5, 0.45)])],
    "sun": [_sun(8), _sun(6), _sun(12)],
    "house": [_house(False), _house(True)],
    "heart": [_heart(False), _heart(True)],
    "star": [_star(True), _star(False)],
    "fish": [_fish(False), _mirror(_fish(False)), _fish(True), _mirror(_fish(True))],
    "tree": [_tree(True), _tree(False)],
    "cat": [_cat(False), _cat(True)],
    "cup": [_cup(False), _cup(True), _mirror(_cup(False))],
    "arrow": [_rotate(_arrow(), 45 * k) for k in range(8)],  # the four ways, and the diagonals
    "smiley face": [_smiley(False), _smiley(True)],
    "moon": [_moon(), _mirror(_moon())],
}


def wobble(drawing: Drawing, rng: random.Random, spacing: float = 0.04) -> Drawing:
    """The doodle as a hand in the air might draw it: a little stretched, tilted and shaky, and
    told as points about `spacing` apart, as the lamp tells a hand only once it has moved."""
    sx, sy = rng.uniform(0.85, 1.15), rng.uniform(0.85, 1.15)
    turn = math.radians(rng.uniform(-8, 8))
    cos, sin = math.cos(turn), math.sin(turn)
    strokes = []
    for stroke in drawing.strokes:
        moved = [((x - 0.5) * sx, (y - 0.5) * sy) for x, y in stroke]
        moved = [(0.5 + x * cos - y * sin, 0.5 + x * sin + y * cos) for x, y in moved]
        dense = _densify(moved, spacing / 4)
        sparse = [dense[0]]
        for p in dense[1:]:
            if math.dist(p, sparse[-1]) >= spacing:
                sparse.append(p)
        if len(dense) > 1 and sparse[-1] != dense[-1]:
            sparse.append(dense[-1])
        strokes.append([(x + rng.gauss(0, 0.008), y + rng.gauss(0, 0.008)) for x, y in sparse])
    return Drawing(strokes)


def _densify(stroke: list[Point], step: float) -> list[Point]:
    out = [stroke[0]]
    for a, b in zip(stroke, stroke[1:]):
        k = max(1, math.ceil(math.dist(a, b) / step))
        out += [(a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k) for i in range(1, k + 1)]
    return out
