"""Draw for the lamp on `pai sim`: a recorded doodle, put on humans/hands/tracked as the lamp's
eyes would put a hand there, while `airdoodle play` runs in another terminal.

    pai sim                                   # terminal 1
    export ROBOT=127.0.0.1:8765
    airdoodle play                            # terminal 2: the game, waiting for a hand
    python demo/run_demo.py fish              # terminal 3: the hand draws a fish

The game can't tell this hand from the eyes' own: it reads the same topic either way.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import pai

from airdoodle.hands import TOPIC, load_track

RECORDINGS = Path(__file__).resolve().parent.parent / "airdoodle" / "drawings"


def main() -> None:
    names = sorted(p.stem for p in RECORDINGS.glob("*.json"))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("drawing", nargs="?", default="fish", help=f"one of: {', '.join(names)}; or a path")
    parser.add_argument("--countdown", type=float, default=3.0, help="seconds before the hand starts")
    parser.add_argument("--speed", type=float, default=1.0, help="faster (2) or slower (0.5) than recorded")
    args = parser.parse_args()
    path = Path(args.drawing) if Path(args.drawing).exists() else RECORDINGS / f"{args.drawing}.json"
    track = load_track(path)
    with pai.connect():
        print(f"a hand will draw {path.stem} ({track[-1]['t'] / args.speed:.0f} s) in {args.countdown:g} s")
        time.sleep(args.countdown)
        started = time.monotonic()
        for sample in track:
            time.sleep(max(0.0, started + sample["t"] / args.speed - time.monotonic()))
            pai.publish(TOPIC, {k: sample[k] for k in ("x", "y", "size", "open", "confidence")})
        pai.flush()
        print("the hand is gone; listen for the guess")


if __name__ == "__main__":
    main()
