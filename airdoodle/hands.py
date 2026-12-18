"""Where the hand is, and the pen it holds: a closed hand draws, an open hand lifts the pen.

Every feed gives the same thing the lamp gives, a palm centre as shares of the camera's picture
(x from its left, y from its top), whether the hand is open, and how sure the tracker is. The
pen turns those into strokes as the person sees them: the camera faces them, so their right is
the picture's left.
"""

from __future__ import annotations

import asyncio
import json
import math
import queue
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pai

from .drawing import Drawing, Point

TOPIC = "humans/hands/tracked"


@dataclass(frozen=True)
class HandTrack:
    x: float  # the palm's centre, a share of the picture from its left
    y: float  # and from its top
    open: bool
    confidence: float = 0.9
    size: float = 0.12


def track_from(message: Any) -> HandTrack | None:
    """A `humans/hands/tracked` message or a lampos `hand` event; None for no hand. As
    lamp-control does, a message under 0.5 confidence or with a share outside 0 to 1 is no hand."""
    if not isinstance(message, dict) or message.get("seen") is False:
        return None
    try:
        x, y = float(message["x"]), float(message["y"])
        confidence = float(message.get("confidence", 1.0))
        hand = HandTrack(x, y, bool(message["open"]), confidence, float(message.get("size", 0.12)))
    except (KeyError, TypeError, ValueError):
        return None
    if hand.confidence < 0.5 or not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    return hand


@dataclass
class Gaze:
    """Picture shares to directions, in degrees, as the person sees them (x to their right, y down).

    The lamp's eyes look for a hand only while a computer has the head follow it, so on a real
    lamp the head turns as the hand moves, and a still palm in the middle of the picture can be
    drawing a long line. With `follow`, the head's own turn is added back from body/joint_states:
    base_yaw (positive: to the lamp's right) and head_pitch (positive: down), both signs measured
    on `pai sim`. The shoulder and elbow are not added, and the field of view is the docs' figure,
    not one measured on the product's lens."""

    across: float = 62.0  # degrees across the picture
    aspect: float = 4 / 3  # 1280 by 960
    follow: bool = False

    @property
    def down(self) -> float:
        return math.degrees(2 * math.atan(math.tan(math.radians(self.across) / 2) / self.aspect))

    def point(self, hand: HandTrack, joints: dict[str, float] | None = None) -> Point:
        right = (hand.x - 0.5) * self.across  # of the camera's axis, to the lamp's right
        up = -(hand.y - 0.5) * self.down
        if self.follow and joints:
            right += math.degrees(joints.get("base_yaw", 0.0))
            up -= math.degrees(joints.get("head_pitch", 0.0))
        return (-right, -up)


def joints_now() -> dict[str, float] | None:
    try:
        state = pai.latest("body/joint_states", timeout=0.5) or {}
    except pai.LampError:
        return None
    return dict(zip(state.get("name") or [], state.get("position") or []))


@dataclass
class Pen:
    """Strokes from a hand: closed, the pen is down; open, it is up. The drawing is done once the
    hand is held open for `lift` seconds after some ink, or once it is gone for `gone` seconds."""

    lift: float = 1.5
    gone: float = 1.0
    longest: float = 60.0
    strokes: list[list[Point]] = field(default_factory=list)
    down: bool = False
    _seen: float | None = None
    _opened: float | None = None
    _left: float | None = None
    _first_ink: float | None = None

    def hand(self, now: float, point: Point, open_hand: bool) -> str | None:
        """Returns "down" or "up" when the pen changes."""
        self._seen, self._left = now, None
        if not open_hand:
            self._opened = None
            if not self.down:
                self.down = True
                self.strokes.append([point])
                if self._first_ink is None:
                    self._first_ink = now
                return "down"
            if point != self.strokes[-1][-1]:
                self.strokes[-1].append(point)
            return None
        if self._opened is None:
            self._opened = now
        if self.down:
            self.down = False
            return "up"
        return None

    def lost(self, now: float) -> str | None:
        """The hand is gone from the picture."""
        if self._left is None:
            self._left = now
        self._opened = None
        if self.down:
            self.down = False
            return "up"
        return None

    def has_ink(self) -> bool:
        return sum(len(s) for s in self.strokes) >= 3

    def done(self, now: float, silent_means_gone: bool = True) -> bool:
        if not self.has_ink():
            return False
        if self._first_ink is not None and now - self._first_ink > self.longest:
            return True
        if self._left is not None and now - self._left >= self.gone:
            return True
        if silent_means_gone and self._seen is not None and now - self._seen >= self.gone:
            return True
        return not self.down and self._opened is not None and now - self._opened >= self.lift

    def drawing(self) -> Drawing:
        return Drawing([list(s) for s in self.strokes])


class Feed:
    """Hands as they come, for the game to take. `silent_means_gone`: no message for a second
    is a hand gone (the lamp's topic says a hand every look it's seen); a feed that tells only
    changes says `seen: false` itself."""

    name = "hands"
    silent_means_gone = True
    how: str | None = None  # the spoken how-to, the hint on the page and the pen-up line, when this
    hint: str | None = None  # way of drawing has its own (the game's for a closed and open hand else)
    lifted: str | None = None

    def __init__(self) -> None:
        self._queue: queue.Queue[tuple[float, HandTrack | None]] = queue.Queue()
        self.fresh = threading.Event()  # set: throw the drawing so far away and start again

    def put(self, hand: HandTrack | None, at: float | None = None) -> None:
        self._queue.put((time.monotonic() if at is None else at, hand))

    def take(self, wait: float) -> list[tuple[float, HandTrack | None]]:
        try:
            got = [self._queue.get(timeout=wait)]
        except queue.Empty:
            return []
        while True:
            try:
                got.append(self._queue.get_nowait())
            except queue.Empty:
                return got

    def drain(self) -> None:
        self.take(0)

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass


class BusHands(Feed):
    """The lamp's own topic, humans/hands/tracked: on `pai sim` whatever is put there (the demo,
    or `lamp-sim hand`), and on a lamp what its eyes see while a hand is wanted."""

    name = "the lamp's hand topic"

    def start(self) -> None:
        pai.subscribe(TOPIC, self._heard)

    def _heard(self, message: Any) -> None:
        hand = track_from(message)
        if hand is not None:
            self.put(hand)


class ReplayHands(Feed):
    """A recorded drawing, played into the game in its own time (tests, and trying it anywhere)."""

    def __init__(self, path: Path, speed: float = 1.0) -> None:
        super().__init__()
        self.path = path
        self.speed = speed
        self.name = f"the recording {path.name}"
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        track = load_track(self.path)
        self._thread = threading.Thread(target=self._play, args=(track,), daemon=True, name="replay")
        self._thread.start()

    def _play(self, track: list[dict[str, Any]]) -> None:
        started = time.monotonic()
        for sample in track:
            if self._stop.wait(max(0.0, started + sample["t"] / self.speed - time.monotonic())):
                return
            self.put(track_from(sample))

    def close(self) -> None:
        self._stop.set()


class LamposHands(Feed):
    """A real lamp, paired with lampos: the head follows the hand (a `look` at `hand`, which is
    what has the eyes look for one), and the lamp tells this computer each change as a `hand`
    event. Needs the `body` and `look` grants."""

    name = "the lamp's eyes (lampos)"
    silent_means_gone = False  # lampos tells changes only, and `seen: false` once it's gone

    def __init__(self, connect: Callable[[], Awaitable[Any]], timeout: float = 10.0) -> None:
        super().__init__()
        self._connect = connect
        self._timeout = timeout
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="lampos", daemon=True)
        self._lamp: Any = None
        self._following: Any = None

    @classmethod
    def paired(cls, lamp: str | None = None, host: str | None = None) -> LamposHands:
        try:
            from lampos import Lamp
        except ImportError as missing:
            raise RuntimeError("--hands lamp needs the lampos SDK: see the README's 'On a real lamp'") from missing
        return cls(lambda: Lamp.connect(lamp, host=host))

    def run(self, coroutine: Awaitable[Any]) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(self._timeout)

    def start(self) -> None:
        self._thread.start()
        try:
            self.run(self._start())
        except Exception as error:  # not paired, a grant missing, no answer, a lamp that can't follow yet
            raise RuntimeError(f"--hands lamp: {error or type(error).__name__}") from error

    async def _start(self) -> None:
        self._lamp = await self._connect()
        await self._lamp.on("hand", lambda event: self.put(track_from(event)))
        self._following = self._lamp.follow_hand(for_ms=60_000, why="drawing in the air")
        await self._following.start()

    def close(self) -> None:
        try:
            if self._lamp is not None:
                self.run(self._stop())
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=2)

    async def _stop(self) -> None:
        try:
            if self._following is not None:
                await self._following.stop()
        finally:
            await self._lamp.close()


# Recordings ------------------------------------------------------------------------------------


def load_track(path: Path) -> list[dict[str, Any]]:
    return json.loads(Path(path).read_text())["track"]


def record(drawing: Drawing, hz: float = 5.0, hold: float = 2.0, fit: float = 0.5) -> list[dict[str, Any]]:
    """A drawing (unit square, as the person sees it) as the lamp's eyes would tell it: the palm
    in the middle `fit` of the picture, mirrored (the camera faces the person), closed along each
    stroke, open between strokes and held open at the end. `t` in seconds."""
    track: list[dict[str, Any]] = []
    t = 0.0

    def at(point: Point, open_hand: bool) -> None:
        nonlocal t
        x = 0.5 - (point[0] - 0.5) * fit
        y = 0.5 + (point[1] - 0.5) * fit
        track.append({"t": round(t, 3), "x": round(x, 3), "y": round(y, 3), "open": open_hand, "confidence": 0.9, "size": 0.12})
        t += 1 / hz

    for n, stroke in enumerate(drawing.strokes):
        if n:  # an open hand moves to where the next stroke starts
            before = drawing.strokes[n - 1][-1]
            for k in (1, 2):
                at((before[0] + (stroke[0][0] - before[0]) * k / 3, before[1] + (stroke[0][1] - before[1]) * k / 3), True)
        for point in stroke if len(stroke) > 1 else stroke * 2:
            at(point, False)
    last = drawing.strokes[-1][-1]
    for _ in range(round(hold * hz)):
        at(last, True)
    return track
