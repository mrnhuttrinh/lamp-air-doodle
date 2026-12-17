"""A drawing: strokes as the person drawing sees them (x to their right, y down), in any unit."""

from __future__ import annotations

import io
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

Point = tuple[float, float]


@dataclass
class Drawing:
    strokes: list[list[Point]] = field(default_factory=list)

    @property
    def points(self) -> list[Point]:
        return [p for stroke in self.strokes for p in stroke]

    def ink(self) -> float:
        """How much line there is, in the drawing's own units."""
        return sum(math.dist(a, b) for stroke in self.strokes for a, b in zip(stroke, stroke[1:]))

    def bounds(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.points)
        return min(xs), min(ys), max(xs), max(ys)

    def normalized(self) -> Drawing:
        """Fitted into the unit square, its shape kept, centred on the longer side."""
        if not self.points:
            return Drawing([])
        x0, y0, x1, y1 = self.bounds()
        side = max(x1 - x0, y1 - y0) or 1.0
        dx, dy = (side - (x1 - x0)) / 2, (side - (y1 - y0)) / 2
        return Drawing([[((x - x0 + dx) / side, (y - y0 + dy) / side) for x, y in s] for s in self.strokes])

    # What the drawing looks like, for a model that reads only text --------------------------

    def ascii(self, width: int = 28) -> str:
        """Rows of '#' (ink) and '.' (paper), the drawing's shape kept: no row is wider than `width`."""
        if not self.points:
            return ""
        x0, y0, x1, y1 = self.bounds()
        w, h = (x1 - x0) or 1e-9, (y1 - y0) or 1e-9
        cols = width if w >= h else max(3, round(width * w / h))
        rows = width if h >= w else max(3, round(width * h / w))
        grid = [["."] * cols for _ in range(rows)]

        def cell(p: Point) -> tuple[float, float]:
            return (p[0] - x0) / w * (cols - 1), (p[1] - y0) / h * (rows - 1)

        for stroke in self.strokes:
            cells = [cell(p) for p in stroke]
            for (ax, ay), (bx, by) in zip(cells, cells[1:] or cells):
                steps = max(1, math.ceil(max(abs(bx - ax), abs(by - ay)) * 2))
                for i in range(steps + 1):
                    x, y = ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps
                    grid[round(y)][round(x)] = "#"
        return "\n".join("".join(row) for row in grid)

    def summary(self) -> str:
        """One line a stroke: whether it closes on itself, how big it is and where it sits."""
        if not self.points:
            return "nothing drawn"
        x0, y0, x1, y1 = self.bounds()
        side = max(x1 - x0, y1 - y0) or 1.0
        lines = [f"{len(self.strokes)} stroke{'s' if len(self.strokes) != 1 else ''}, in the order drawn:"]
        for n, stroke in enumerate(self.strokes, 1):
            xs, ys = zip(*stroke)
            extent = max(max(xs) - min(xs), max(ys) - min(ys))
            size = extent / side
            length = sum(math.dist(a, b) for a, b in zip(stroke, stroke[1:]))
            # closed: it ends near where it began, after going round (not there and back)
            closed = len(stroke) > 3 and math.dist(stroke[0], stroke[-1]) < 0.2 * extent and length > 2 * extent
            cx, cy = ((sum(xs) / len(xs)) - x0) / side, ((sum(ys) / len(ys)) - y0) / side
            where = f"{_third(cy, ('top', 'middle', 'bottom'))} {_third(cx, ('left', 'centre', 'right'))}"
            kind = "a closed loop" if closed else ("a dot" if length < 0.05 * side else "an open line")
            big = "big" if size > 0.6 else ("small" if size < 0.25 else "medium")
            lines.append(f"{n}. {kind}, {big}, at the {where}")
        return "\n".join(lines)

    # Pictures and files ------------------------------------------------------------------------

    def png(self, size: int = 512) -> bytes:
        """Black lines on white, for a model that sees pictures, or to keep with --save."""
        from PIL import Image, ImageDraw

        image = Image.new("L", (size, size), 255)
        pen = ImageDraw.Draw(image)
        margin = size * 0.08
        span = size - 2 * margin
        for stroke in self.normalized().strokes:
            xy = [(margin + x * span, margin + y * span) for x, y in stroke]
            if len(xy) == 1:
                x, y = xy[0]
                pen.ellipse((x - 6, y - 6, x + 6, y + 6), fill=0)
            else:
                pen.line(xy, fill=0, width=max(6, size // 60), joint="curve")
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()

    def to_json(self) -> str:
        return json.dumps({"strokes": [[[round(x, 4), round(y, 4)] for x, y in s] for s in self.strokes]})

    @classmethod
    def from_json(cls, text: str) -> Drawing:
        return cls([[(float(x), float(y)) for x, y in s] for s in json.loads(text)["strokes"]])

    def save(self, folder: Path, name: str) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.png"
        path.write_bytes(self.png())
        return path


def _third(value: float, names: tuple[str, str, str]) -> str:
    return names[0] if value < 1 / 3 else names[1] if value < 2 / 3 else names[2]
