"""Remake the recordings in airdoodle/drawings: doodles drawn the way a hand in the air would draw
them (shaky, a little stretched and tilted), told as the lamp's eyes would tell the palm.

    python demo/make_recordings.py
"""

import json
import random
from pathlib import Path

from airdoodle.hands import record
from airdoodle.shapes import TEMPLATES, wobble

OUT = Path(__file__).resolve().parent.parent / "airdoodle" / "drawings"
PICKS = {"fish": 0, "house": 1, "star": 0, "cat": 0, "sun": 0, "heart": 0, "cup": 0}

for seed, (name, variant) in enumerate(PICKS.items(), 1):
    drawing = wobble(TEMPLATES[name][variant], random.Random(seed))
    track = record(drawing, hz=5.0)
    (OUT / f"{name}.json").write_text(json.dumps({"name": name, "hz": 5.0, "track": track}) + "\n")
    print(f"{name}: {len(track)} samples, {track[-1]['t']:.1f} s")
