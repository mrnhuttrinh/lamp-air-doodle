"""The lamp's part: it asks for a drawing, glows while the pen is down, thinks, and says its guess."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pai

from .guess import Guess, Guessers
from .hands import Feed, Gaze, Pen, joints_now
from .viewer import PadHands, Viewer

SOURCE = "skill:air-doodle"
INTRO = "Let's play Air Doodle! Make a fist and draw something in the air in front of me. Open your hand when you're done."
AGAIN = "Draw me another one!"
# A "hmm": the head looks up to one side, then the other. Degrees from standing: head pitch (up),
# head roll, base yaw (to the lamp's right), shoulder, elbow. pai sim's head rolls only 0.1
# degrees and pitches up 13, so the look turns the base instead.
THINK_MOVE = [[0, 0, 0, 0, 0], [8, 0, -12, 0, 0], [8, 0, -12, 0, 0], [8, 0, 12, 0, 0], [0, 0, 0, 0, 0]]
THINK_STEP_MS = 600
THINK_SECONDS = (len(THINK_MOVE) - 1) * THINK_STEP_MS / 1000  # the guess is made meanwhile


class Game:
    def __init__(
        self,
        feed: Feed,
        guessers: Guessers,
        gaze: Gaze | None = None,
        log: Callable[[str], None] = print,
        viewer: Viewer | None = None,
        save: Path | None = None,
        glow: tuple[str, int] = ("blue", 3),
        wait_for_ink: float = 120.0,
    ) -> None:
        self.feed = feed
        self.guessers = guessers
        self.gaze = gaze or Gaze()
        self.log = log
        self.viewer = viewer
        self.save = save
        self.glow = glow
        self.wait_for_ink = wait_for_ink
        self._light: Any = None  # the ring's claim while the pen is down
        self.drawings = 0

    # The game ----------------------------------------------------------------------------------

    def intro(self) -> None:
        self._show(status="Draw something…")
        self._say(INTRO)

    def round(self) -> Guess | None:
        """One drawing and one guess; None when nobody drew."""
        pen = Pen()
        self.feed.drain()
        self._show(status="Draw something…", strokes=[], pad_strokes=[], pen=False, guess=None)
        started = time.monotonic()
        while True:
            batch = self.feed.take(0.1)
            joints = joints_now() if batch and self.gaze.follow else None
            for at, hand in batch:
                if hand is None:
                    change = pen.lost(at)
                else:
                    change = pen.hand(at, self.gaze.point(hand, joints), hand.open)
                if change:
                    self._pen(change == "down")
            if batch:
                self._show_pen(pen)
            now = time.monotonic()
            if pen.done(now, self.feed.silent_means_gone):
                break
            if not pen.has_ink() and now - started > self.wait_for_ink:
                self.log(f"nobody drew for {self.wait_for_ink:g} s")
                return None
        self._pen(False)
        drawing = pen.drawing()
        self.drawings += 1
        self.log(f"drew: {len(drawing.strokes)} stroke(s), {len(drawing.points)} points")
        self._show(status="Hmm… let me think.", pen=False)
        thinking = self._think()
        guess = self.guessers.guess(drawing)
        # Let the "hmm" finish: a nod sent while it plays cuts it short, and on pai sim a nod sent
        # as it ends isn't played at all.
        thinking.join(THINK_SECONDS + 4)
        heard = f"{guess.best}" + (f" (or {guess.runner_up})" if guess.runner_up and not guess.sure else "")
        self.log(f"guess: {heard if guess.best else 'nothing'}, by {guess.by}")
        line = guess.line()
        self._show(status=line, guess=guess.best)
        self._gesture("nod" if guess.best else "headshake")
        self._say(line)
        if self.save:
            path = drawing.save(self.save, time.strftime("doodle-%Y%m%d-%H%M%S"))
            self.log(f"saved: {path}")
        return guess

    def play(self, rounds: int = 0, intro: bool = True) -> int:
        """Rounds until `rounds` (0: until stopped) or nobody draws. Returns the rounds played."""
        if intro:
            self.intro()
        played = 0
        while not rounds or played < rounds:
            if played:
                time.sleep(2.5)
                self._say(AGAIN)
            if self.round() is None:
                break
            played += 1
        return played

    def close(self) -> None:
        self._pen(False)

    # The lamp ----------------------------------------------------------------------------------

    def _pen(self, down: bool) -> None:
        if down and self._light is None:
            try:
                self._light = pai.light(self.glow[0], self.glow[1], priority="skill", wait=False)
                self.log(f"pen down: ring {self.glow[0]}")
            except pai.LampError as error:
                self.log(f"light: not shown ({error})")
        elif not down and self._light is not None:
            light, self._light = self._light, None
            try:
                light.release()
                self.log("pen up")
            except pai.LampError:
                pass

    def _think(self) -> threading.Thread:
        """Starts the "hmm" while the guess is made; the thread ends once the lamp has played it."""
        try:
            pai.light("purple", 2, seconds=3, priority="skill", wait=False)
        except pai.LampError as error:
            self.log(f"thinks: no purple ({error})")

        def hmm() -> None:
            try:
                pai.move(THINK_MOVE, step_ms=THINK_STEP_MS, name="air-doodle-think", wait=True,
                         timeout=THINK_SECONDS + 3, priority="skill", source=SOURCE)
            except (pai.LampError, ValueError) as error:
                self.log(f"thinks: without moving ({error})")

        self.log("thinks: tilts its head")
        thread = threading.Thread(target=hmm, name="air-doodle-think", daemon=True)
        thread.start()
        return thread

    def _gesture(self, name: str) -> None:
        try:
            pai.gesture(name, wait=False, priority="skill", source=SOURCE)
            self.log(f"gesture: {name}")
        except pai.LampError as error:
            self.log(f"gesture: no {name} ({error})")

    def _say(self, line: str) -> None:
        try:
            said = pai.say(line)
            outcome = said.get("outcome") if isinstance(said, dict) else said
            self.log(f"said: {line!r} ({outcome})")
        except pai.LampError as error:  # a line not said mustn't end the game
            self.log(f"said: nothing ({error}); it was {line!r}")

    # The viewer --------------------------------------------------------------------------------

    def _show(self, **state: object) -> None:
        if self.viewer is not None:
            self.viewer.show(**state)

    def _show_pen(self, pen: Pen) -> None:
        if self.viewer is None:
            return
        strokes = [[[round(x, 3), round(y, 3)] for x, y in s] for s in pen.strokes]
        pad = None
        if isinstance(self.feed, PadHands):  # back to where it was pressed on the page
            pad = [[[x / self.gaze.across + 0.5, y / self.gaze.down + 0.5] for x, y in s] for s in strokes]
        self.viewer.show(strokes=strokes, pad_strokes=pad, pen=pen.down, status="Drawing…" if pen.down else "Pen up. Hold your hand open to finish.")
