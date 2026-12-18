"""The lamp's own camera as the hand: the hand found in `camera/jpeg`'s frames, on the lamp itself.

No model and no second device: each frame is decoded at an eighth of its size (`jpegdc`), shrunk
to about 80 x 60, and the hand is a skin-coloured patch outside the face: the one that moves (with
none moving, the biggest), then followed from frame to frame. Skin is a YCbCr range, narrowed to
the face's own colour when the lamp's eyes give a face (`humans/faces/tracked`). Skin that stays
put for long (a wooden desk, an arm on it) stops counting until it moves.

Nothing says whether a hand is open or closed, so the pen goes by stillness instead: hold the
hand up and still to start, move it to draw, and hold it still again to lift the pen (held
still, the drawing is done; a hand leaving the picture ends it too).
"""

from __future__ import annotations

import base64
import binascii
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pai

from . import jpegdc
from .hands import Feed, HandTrack

CAMERA = "camera/jpeg"
FACES = "humans/faces/tracked"

HOW = ("Let's play Air Doodle! Raise your hand where I can see it and hold it still. Then draw something "
       "big and slow in the air, and hold still when you're done.")
HINT = "Raise your hand and hold it still, then draw big and slow in the air. Hold still to finish."
LIFTED = "Pen up. Hold still to finish, or move to draw more."

Box = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax: shares of the picture


@dataclass
class Picture:
    """A frame shrunk to about 80 x 60: `w` x `h` cells, row by row, 0 to 255 each."""

    w: int
    h: int
    y: list[int]
    cb: list[int]
    cr: list[int]


def shrink(small: jpegdc.Small, most: int = 100) -> Picture:
    """The frame's blocks, averaged 2 x 2 until it is at most `most` cells across."""
    w, h, y, cb, cr = small.width, small.height, list(small.y), list(small.cb), list(small.cr)
    while w > most and h >= 2:
        y, _, _ = _halve(y, w, h)
        cb, _, _ = _halve(cb, w, h)
        cr, w, h = _halve(cr, w, h)
    return Picture(w, h, y, cb, cr)


def _halve(values: list[int], w: int, h: int) -> tuple[list[int], int, int]:
    half_w, half_h = w // 2, h // 2
    out: list[int] = []
    for r in range(half_h):
        a = values[2 * r * w:2 * r * w + 2 * half_w]
        b = values[(2 * r + 1) * w:(2 * r + 1) * w + 2 * half_w]
        out += [(p + q + s + t + 2) >> 2 for p, q, s, t in zip(a[0::2], a[1::2], b[0::2], b[1::2])]
    return out, half_w, half_h


@dataclass(frozen=True)
class Found:
    x: float  # the palm's centre, a share of the picture from its left
    y: float  # and from its top
    size: float  # its width, about, a share of the picture's
    confidence: float
    cells: int  # the patch's cells
    moving: float  # the share of them that changed since the last frame


# Skin in JPEG's YCbCr (Chai and Ngan, 1999): a wide range, for any skin under most light.
SKIN_CB = (77, 127)
SKIN_CR = (133, 173)
DARKEST = 40  # brightness under this is shadow: its colour can't be told


class HandFinder:
    """The hand in one picture after another. Found anew, it is the biggest skin-coloured patch
    outside the face, the one that moves most first; its palm is the patch's far end from the
    body. Then it is followed: the middle of the skin around where it was (mean shift), moving
    skin counting thrice, until no skin is left there or a still hand loses to one that moves."""

    def __init__(self, motion: int = 10, static_after: float = 8.0, smallest: float = 0.0025,
                 face_tolerance: int = 10) -> None:
        self.motion = motion  # a cell whose brightness changed this much since the last frame moved
        self.static_after = static_after  # skin still this many seconds is the room, until it moves
        self.smallest = smallest  # the least patch, a share of the picture
        self.face_tolerance = face_tolerance  # how far from the face's colour a hand's may be
        self.face_colour: tuple[float, float] | None = None
        self._prev: list[int] | None = None
        self._still: list[float] = []
        self._at: float | None = None
        self._track: tuple[float, float, float] | None = None  # where the hand was: column, row, reach (cells)

    def find(self, pic: Picture, at: float, face: Box | None = None) -> Found | None:
        w, h = pic.w, pic.h
        n = w * h
        if len(self._still) != n:
            self._still, self._prev, self._track = [0.0] * n, None, None
        dt = 0.0 if self._at is None else min(1.0, max(0.0, at - self._at))
        self._at = at
        if face is not None:
            self._learn_face(pic, face)
        lo_b, hi_b, lo_r, hi_r = SKIN_CB[0], SKIN_CB[1], SKIN_CR[0], SKIN_CR[1]
        if self.face_colour is not None:
            tol = self.face_tolerance
            fb, fr = self.face_colour
            lo_b, hi_b = max(lo_b, fb - tol), min(hi_b, fb + tol)
            lo_r, hi_r = max(lo_r, fr - tol), min(hi_r, fr + tol)
        skin = [lo_b <= b <= hi_b and lo_r <= r <= hi_r and v >= DARKEST
                for v, b, r in zip(pic.y, pic.cb, pic.cr)]
        prev, self._prev = self._prev, pic.y
        if prev is None:
            moving = [False] * n
        else:
            step = self.motion
            moving = [abs(a - b) >= step for a, b in zip(pic.y, prev)]
            if sum(moving) > n // 2:  # the light changed, or the lamp moved: not a hand
                moving = [False] * n
        # Skin that keeps still for long is the room; it counts again once it moves.
        still = self._still
        decay = 4 * dt
        for i in range(n):
            if skin[i] and not moving[i]:
                still[i] += dt
            elif still[i]:
                still[i] = max(0.0, still[i] - decay)
        after = self.static_after
        mask = bytearray(s and (m or t < after) for s, m, t in zip(skin, moving, still))
        if face is not None:
            _clear(mask, w, h, _around(face))
        found, reach = self._follow(mask, moving, w, h, face)
        self._track = None if found is None else (found.x * w, found.y * h, reach)
        return found

    def _follow(self, mask: bytearray, moving: list[bool], w: int, h: int,
                face: Box | None) -> tuple[Found | None, float]:
        """The hand, and how far around it to look for it next time (cells)."""
        least = max(4, round(self.smallest * w * h))
        followed = None
        if self._track is not None:
            followed = _shift(mask, moving, w, h, self._track)
            if followed is not None and followed[2] < least:
                followed = None
        blob = self._best_patch(bytearray(mask), moving, w, least)
        if followed is not None and self._track is not None:
            x, y, count, stirring = followed
            reach = self._track[2]
            # A hand kept still loses to skin elsewhere that moves: what was followed wasn't one.
            if stirring or blob is None or not blob[1] or _near(blob[0], w, (x, y), 1.5 * reach):
                return self._found(x / w, y / h, count, stirring, reach / (0.8 * w)), reach
        if blob is None:
            return None, 0.0
        cells, stirring = blob
        x, y, size = _palm(cells, w, h, face)
        return self._found(x, y, len(cells), stirring, size), min(max(2.5, 0.8 * size * w), 0.15 * w)

    def _found(self, x: float, y: float, cells: int, stirring: int, size: float) -> Found:
        share = stirring / cells if cells else 0.0
        confidence = min(0.95, 0.6 + 0.6 * share + (0.05 if self.face_colour is not None else 0.0))
        return Found(round(x, 4), round(y, 4), round(size, 4), round(confidence, 3), cells, round(share, 3))

    def _learn_face(self, pic: Picture, face: Box) -> None:
        """The face's own skin colour, from its middle (cheeks and nose), kept as a slow average."""
        x0, y0, x1, y1 = face
        bw, bh = x1 - x0, y1 - y0
        inner = (x0 + 0.25 * bw, y0 + 0.35 * bh, x1 - 0.25 * bw, y1 - 0.15 * bh)
        c0, r0, c1, r1 = _cells(inner, pic.w, pic.h)
        bs, rs = [], []
        for row in range(r0, r1):
            for col in range(c0, c1):
                i = row * pic.w + col
                b, r = pic.cb[i], pic.cr[i]
                if SKIN_CB[0] <= b <= SKIN_CB[1] and SKIN_CR[0] <= r <= SKIN_CR[1] and pic.y[i] >= DARKEST:
                    bs.append(b)
                    rs.append(r)
        if len(bs) < 3:
            return
        bs.sort()
        rs.sort()
        b, r = bs[len(bs) // 2], rs[len(rs) // 2]
        if self.face_colour is None:
            self.face_colour = (b, r)
        else:
            fb, fr = self.face_colour
            self.face_colour = (fb + 0.3 * (b - fb), fr + 0.3 * (r - fr))

    def _best_patch(self, mask: bytearray, moving: list[bool], w: int, least: int) -> tuple[list[int], int] | None:
        """The patch the hand is likeliest in: of those that move, the one most of whose cells
        moved; with none moving, the biggest. Its cells, and how many of them moved."""
        n = len(mask)
        best, best_score = None, (False, 0, 0)
        i = mask.find(1)
        while i >= 0:
            cells = _patch(mask, i, w, n)  # takes the patch's cells out of the mask
            if len(cells) >= least:
                stirring = sum(moving[c] for c in cells)
                stirs = stirring >= max(2, len(cells) // 10)
                score = (stirs, stirring if stirs else 0, len(cells))
                if score > best_score:
                    best, best_score = (cells, stirring if stirs else 0), score
            i = mask.find(1, i + 1)
        return best


def _shift(mask: bytearray, moving: list[bool], w: int, h: int, track: tuple[float, float, float],
           rounds: int = 5) -> tuple[float, float, int, int] | None:
    """Mean shift from where the hand was: the middle of the skin within its reach, again and
    again. (column, row, skin cells, moving ones) where it settles, or None for no skin there."""
    x, y, reach = track
    reach2 = reach * reach
    count = stirring = 0
    for _ in range(rounds):
        c0, c1 = max(0, int(x - reach)), min(w, int(x + reach) + 1)
        r0, r1 = max(0, int(y - reach)), min(h, int(y + reach) + 1)
        sx = sy = total = 0.0
        count = stirring = 0
        for row in range(r0, r1):
            dy2 = (row + 0.5 - y) ** 2
            base = row * w
            for col in range(c0, c1):
                i = base + col
                if mask[i] and (col + 0.5 - x) ** 2 + dy2 <= reach2:
                    weight = 3.0 if moving[i] else 1.0
                    sx += weight * (col + 0.5)
                    sy += weight * (row + 0.5)
                    total += weight
                    count += 1
                    stirring += moving[i]
        if not total:
            return None
        nx, ny = sx / total, sy / total
        settled = abs(nx - x) + abs(ny - y) < 0.3
        x, y = nx, ny
        if settled:
            break
    return x, y, count, stirring


def _cells(box: Box, w: int, h: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = box
    c0, r0 = max(0, math.floor(x0 * w)), max(0, math.floor(y0 * h))
    c1, r1 = min(w, math.ceil(x1 * w)), min(h, math.ceil(y1 * h))
    return c0, r0, max(c0, c1), max(r0, r1)


def _around(face: Box) -> Box:
    """The face's box grown to its ears, hair and neck: skin there isn't the hand."""
    x0, y0, x1, y1 = face
    bw, bh = x1 - x0, y1 - y0
    return x0 - 0.2 * bw, y0 - 0.2 * bh, x1 + 0.2 * bw, y1 + 0.45 * bh


def _clear(mask: bytearray, w: int, h: int, box: Box) -> None:
    c0, r0, c1, r1 = _cells(box, w, h)
    if c1 > c0:
        for row in range(r0, r1):
            mask[row * w + c0:row * w + c1] = bytes(c1 - c0)


def _patch(mask: bytearray, start: int, w: int, n: int) -> list[int]:
    """The cells joined to `start` (side or corner), cleared from the mask as they are taken."""
    mask[start] = 0
    stack, cells = [start], []
    while stack:
        j = stack.pop()
        cells.append(j)
        x = j % w
        for k in (j - w, j + w):
            if 0 <= k < n and mask[k]:
                mask[k] = 0
                stack.append(k)
        if x > 0:
            for k in (j - 1, j - w - 1, j + w - 1):
                if 0 <= k < n and mask[k]:
                    mask[k] = 0
                    stack.append(k)
        if x < w - 1:
            for k in (j + 1, j - w + 1, j + w + 1):
                if 0 <= k < n and mask[k]:
                    mask[k] = 0
                    stack.append(k)
    return cells


def _near(cells: list[int], w: int, point: tuple[float, float], reach: float) -> bool:
    px, py = point
    reach *= reach
    return any((c % w + 0.5 - px) ** 2 + (c // w + 0.5 - py) ** 2 <= reach for c in cells)


def _palm(cells: list[int], w: int, h: int, face: Box | None) -> tuple[float, float, float]:
    """The palm's centre: the patch's far end from the body (below the face, or below the
    picture without one), as long as the patch is wide, so an arm in the patch pulls it little."""
    if face is not None:
        bx, by = (face[0] + face[2]) / 2 * w, (face[3] + 0.5 * (face[3] - face[1])) * h
    else:
        bx, by = w / 2, 1.2 * h
    xs = [c % w + 0.5 for c in cells]
    ys = [c // w + 0.5 for c in cells]
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    ux, uy = cx - bx, cy - by
    norm = math.hypot(ux, uy) or 1.0
    ux, uy = ux / norm, uy / norm
    out = [x * ux + y * uy for x, y in zip(xs, ys)]
    far = max(out) - math.sqrt(len(cells))
    hand = [(x, y) for x, y, o in zip(xs, ys, out) if o >= far]
    px = sum(x for x, _ in hand) / len(hand)
    py = sum(y for _, y in hand) / len(hand)
    return round(px / w, 4), round(py / h, 4), round(math.sqrt(len(hand)) / w, 4)


class CameraHands(Feed):
    """The lamp's camera, `camera/jpeg`, with the hand found here: on a lamp, by the program
    itself. Tells the hand each frame it is found in, and `None` once it's gone.

    The pen goes by stillness: the hand is told open (pen up) until it has been held still for
    `still` seconds, so raising it into the picture draws nothing; then closed while it moves and
    open while it keeps still, and `Pen` ends the drawing once it's open for its `lift`. A hand
    missed in one frame isn't gone: only one missing for `lost_after` seconds is. With no hand
    for a while, a frame is read at most `idle_rate` times a second, to spare the lamp."""

    name = "the lamp's camera (the hand found on the lamp)"
    silent_means_gone = False  # a hand gone is told, once
    how = HOW
    hint = HINT
    lifted = LIFTED

    def __init__(self, finder: HandFinder | None = None, *, still: float = 0.6, still_within: float = 0.035,
                 lost_after: float = 0.4, idle_rate: float = 2.0, log: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, report_every: float = 30.0,
                 no_frames_after: float = 10.0) -> None:
        super().__init__()
        self.finder = finder or HandFinder()
        self.still = still  # seconds the hand keeps within `still_within` to count as still
        self.still_within = still_within  # a share of the picture's width
        self.lost_after = lost_after
        self.idle_rate = idle_rate
        self.frames = 0  # frames read
        self._log = log or (lambda line: None)
        self._clock = clock
        self._face: tuple[Box, float] | None = None
        self._path: deque[tuple[float, float, float]] = deque()  # (at, x, y) of the hand lately
        self._armed = False  # held still once since it came: moving now draws
        self._down = False
        self._rest: tuple[float, float] | None = None  # where it was last held still
        self._seen_at: float | None = None  # when the hand was last found
        self._told_gone = True
        self._read_at: float | None = None
        self._subscriptions: list[Any] = []
        self._timer: threading.Timer | None = None
        self._report_every = report_every
        self._no_frames_after = no_frames_after
        self._lock = threading.Lock()
        self._stats = {"frames": 0, "hands": 0, "seconds": 0.0, "late": 0.0, "since": clock()}
        self._said: set[str] = set()

    # The lamp ----------------------------------------------------------------------------------

    def start(self) -> None:
        # queue_size=1: a frame that comes while one is being read replaces the one waiting, so
        # the frame read next is always the newest.
        self._subscriptions = [pai.subscribe(FACES, self.faces, queue_size=1),
                               pai.subscribe(CAMERA, self.frame, queue_size=1)]
        if self._no_frames_after:
            self._timer = threading.Timer(self._no_frames_after, self._no_frames)
            self._timer.daemon = True
            self._timer.start()

    def close(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        for each in self._subscriptions:
            try:
                each.close()
            except pai.LampError:
                pass
        self._subscriptions = []

    def _no_frames(self) -> None:
        if not self.frames:
            self._log(f"camera: no frame on {CAMERA} in {self._no_frames_after:g} s: this lamp doesn't send its "
                      "camera's pictures to programs (yet), so no hand can be seen")

    # Messages ----------------------------------------------------------------------------------

    def faces(self, message: Any, at: float | None = None) -> None:
        """A `humans/faces/tracked` message: the surest face's box, kept for a few seconds."""
        at = self._clock() if at is None else at
        best = None
        faces = message.get("faces") if isinstance(message, dict) else None
        for face in faces if isinstance(faces, list) else []:
            try:
                box = (float(face["xmin"]), float(face["ymin"]), float(face["xmax"]), float(face["ymax"]))
                sure = float(face.get("confidence", 1.0))
            except (KeyError, TypeError, ValueError):
                continue
            if box[2] > box[0] and box[3] > box[1] and (best is None or sure > best[1]):
                best = (box, sure)
        if best is not None:
            self._face = (best[0], at)

    def face(self, at: float, fresh: float = 3.0) -> Box | None:
        """The face's box, if one came in the last `fresh` seconds."""
        if self._face is None or at - self._face[1] > fresh:
            return None
        return self._face[0]

    def frame(self, message: Any, at: float | None = None) -> Found | None:
        """A `camera/jpeg` message: the hand in it, told to the game. Returns what was found."""
        at = self._clock() if at is None else at
        idle = self._seen_at is None or at - self._seen_at > 5.0
        if idle and self.idle_rate and self._read_at is not None and at - self._read_at < 1 / self.idle_rate:
            return None
        jpeg = jpeg_of(message)
        if jpeg is None:
            self._once("format", f"camera: a {CAMERA} message that isn't a JPEG: skipped")
            return None
        started = time.perf_counter()
        try:
            small = jpegdc.decode(jpeg)
        except jpegdc.JpegError as error:
            self._once(str(error), f"camera: a frame not read ({error})")
            return None
        with self._lock:  # one frame at a time
            self._read_at = at
            found = self.finder.find(shrink(small), at, self.face(at))
            self._tell(found, at)
        self.frames += 1
        self._count(found, time.perf_counter() - started, message)
        return found

    def _tell(self, found: Found | None, at: float) -> None:
        if found is None:
            if self._seen_at is not None and at - self._seen_at >= self.lost_after and not self._told_gone:
                self._told_gone = True
                self._armed = self._down = False
                self._path.clear()
                self._rest = None
                self.put(None, at)
            return
        self._seen_at, self._told_gone = at, False
        path = self._path
        path.append((at, found.x, found.y))
        while at - path[0][0] > self.still + 0.4:
            path.popleft()
        still = self._is_still(at, found)
        if still:
            self._armed = True
            self._rest = (found.x, found.y)
        down = self._armed and not still
        if down and not self._down and self._rest is not None:
            # The stroke starts where the hand was held still, not where it was first seen moving.
            self.put(HandTrack(*self._rest, open=False, confidence=found.confidence, size=found.size), at)
        self._down = down
        self.put(HandTrack(found.x, found.y, open=not down, confidence=found.confidence, size=found.size), at)

    def _is_still(self, at: float, found: Found) -> bool:
        """Whether the hand has kept within `still_within` of where it is for `still` seconds."""
        if at - self._path[0][0] < self.still * 0.8:
            return False  # not seen long enough to tell
        reach = self.still_within
        return all(math.hypot(x - found.x, (y - found.y) * 0.75) <= reach
                   for t, x, y in self._path if at - t <= self.still + 0.2)

    # What the log says ------------------------------------------------------------------------

    def _once(self, key: str, line: str) -> None:
        if key not in self._said:
            self._said.add(key)
            self._log(line)

    def _count(self, found: Found | None, took: float, message: Any) -> None:
        stats = self._stats
        stats["frames"] += 1
        stats["hands"] += found is not None
        stats["seconds"] += took
        stamp = _stamp(message)
        if stamp is not None:
            stats["late"] += max(0.0, time.time() - stamp)
        now = self._clock()
        if self._report_every and now - stats["since"] >= self._report_every:
            frames = stats["frames"]
            line = (f"camera: {frames / (now - stats['since']):.1f} frames/s read, {1000 * stats['seconds'] / frames:.0f} ms "
                    f"each, a hand in {100 * stats['hands'] / frames:.0f}%")
            if stamp is not None:
                line += f", {1000 * stats['late'] / frames:.0f} ms after the camera took it"
            self._log(line)
            self._stats = {"frames": 0, "hands": 0, "seconds": 0.0, "late": 0.0, "since": now}


def jpeg_of(message: Any) -> bytes | None:
    """A `camera/jpeg` message's JPEG, or None for a message that carries none."""
    if not isinstance(message, dict) or str(message.get("format", "jpeg")).lower() not in ("jpeg", "jpg"):
        return None
    data = message.get("data")
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    if isinstance(data, str):
        try:
            return base64.b64decode(data)
        except (binascii.Error, ValueError):
            return None
    return None


def _stamp(message: Any) -> float | None:
    """When the camera took the frame, in seconds since 1970, if the message says so sanely."""
    try:
        stamp = message["timestamp"]
        seconds = float(stamp["sec"]) + float(stamp.get("nsec", 0)) / 1e9
    except (KeyError, TypeError, ValueError):
        return None
    return seconds if abs(time.time() - seconds) < 60 else None
