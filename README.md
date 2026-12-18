# Air Doodle for Lamp

[![tests](https://github.com/mrnhuttrinh/lamp-air-doodle/actions/workflows/test.yml/badge.svg)](https://github.com/mrnhuttrinh/lamp-air-doodle/actions/workflows/test.yml)

**Draw something in the air in front of your lamp. It watches, thinks, and says what you drew.**

An entry for the [#1 Lamp Hackathon](https://www.autonomous.ai/lamp-hackathon) (theme: *Lamp at Work*):
a two-minute game for a break at your desk, or to warm up a room before a meeting.

<p align="center"><img src="docs/demo.gif" alt="Air Doodle on the Lamp simulator: a fish, then a cat, drawn on the live page while the lamp's ring glows blue, turns purple as it thinks, and the lamp nods and guesses" width="800"></p>
<p align="center"><sub>Recorded on the Lamp simulator: Mirror (left) and Air Doodle's live page (right). The simulator has no
hand to see, so the hand is a recorded drawing replayed into it (<code>demo/run_demo.py</code>), shown at 3× speed while
it draws. The guesses come from the offline recognizer, because the simulator runs no chat model, and the
recordings are shaky copies of its own doodles, so it does well on them: a real hand will be harder.<br>
With the lamp's lines spoken: <a href="docs/demo.mp4">docs/demo.mp4</a> · square, for social:
<a href="docs/airdoodle-x.mp4">docs/airdoodle-x.mp4</a> (the voice is a text-to-speech stand-in).</sub></p>

| When | The lamp |
|---|---|
| **The game starts** | Says how to play: *"Make a fist and draw something in the air in front of me. Open your hand when you're done."* |
| **Your hand is closed** | The pen is down: the ring glows blue while you draw. Open your hand to lift the pen between strokes (a cat's ears, a house's roof). |
| **You hold your hand open** | After 1.5 seconds, or once your hand leaves the picture, the drawing is done. The ring turns purple and the lamp looks up to one side, then the other: *hmm*. |
| **It has a guess** | Nods and says it: *"I think it's a fish!"*, or *"I think it's a cat... or maybe a house?"* when it isn't sure. |
| **It can't tell** | Shakes its head: *"Hmm. I can't tell what that is. Draw it bigger and slower, and try again!"* |

## Who guesses, and why the default needs no key

| Guesser | Needs | Guesses |
|---|---|---|
| **The lamp's own chat model** (default) | nothing: the lamp's `think/fast`, with the lamp's own credential | anything it can make out from the drawing told as **text** |
| **The offline recognizer** (always last) | nothing, not even a network | only its 12 doodles: ball, sun, house, heart, star, fish, tree, cat, cup, arrow, smiley face, moon |
| **Claude** (`--guesser claude`, opt-in) | your own Anthropic credentials, billed to you | anything it can make out from the drawing as a **picture** |

The lamp's chat model reads text only (`think/fast` takes a prompt and a system message, no
picture), so Air Doodle draws your strokes as a grid of characters and adds a line about each
stroke:

```
......######................
...####....#####............
..###...........##........#.
.##..............###....###.
.#..#..............#...#.##.
.#.................#..##..##
##..................###....#
...

3 strokes, in the order drawn:
1. a closed loop, big, at the top centre
2. a closed loop, medium, at the top right
3. a dot, small, at the top left
```

It asks for JSON (a guess, a runner-up, sure or not) and reads the answer defensively. If the
answer can't be read, the model isn't there, or the lamp says it runs no model, the next guesser
answers, and the log says which one did. **On `pai sim` the chat model answers with a stand-in
sentence** ("This is a stand-in answer: no model runs on the simulated robot."), so there the
offline recognizer always gives the guess. How well the lamp's real model reads a character grid
hasn't been tried: we had no lamp to try it on.

Claude sees the drawing as a picture (black lines on white) and should guess more, but it is
optional and off unless you ask for it: `ant auth login` (or set `ANTHROPIC_API_KEY`), install
the extra (`uv pip install -e '.[claude]'`), and play with `--guesser claude` (default model
`claude-opus-5-5`, `--model` to change it). It was tested only with a stand-in client, never
against the API.

## Try it on the simulator (no lamp needed)

```sh
git clone https://github.com/mrnhuttrinh/lamp-air-doodle && cd lamp-air-doodle
uv venv && . .venv/bin/activate
uv pip install -e .
pai sim                       # terminal 1: the simulated lamp; it prints an `export ROBOT=...` line
```

Then two more terminals, each in the same folder:

```sh
. .venv/bin/activate
export ROBOT=127.0.0.1:8765   # the line pai sim printed
airdoodle play                # terminal 2: the game; open the live page it prints
python demo/run_demo.py fish  # terminal 3: a recorded hand draws a fish for the lamp
```

Port 8765 taken? `pai sim --port PORT`, and export that. In a hurry, the second terminal is enough:
`airdoodle play --hands replay --replay fish` plays the recording itself, one round.
`pai mirror` shows the lamp in 3D.

The simulator has no hand to see, so `demo/run_demo.py` puts a recorded one on the lamp's
`humans/hands/tracked` topic, as the lamp's eyes would. The game reads that topic and can't tell
the difference. Recordings: `cat`, `cup`, `fish`, `heart`, `house`, `star`, `sun`.

To draw yourself, use the live page as the hand: `airdoodle play --hands pad`, open
http://127.0.0.1:8770/, then press and drag (pressed is a closed hand, released an open one).
Let go and wait 1.5 seconds for the guess.

On the simulator, one round of the fish logs this (the lines starting `sim:` come from `pai sim`):

```
[17:47:33] said: "Let's play Air Doodle! Make a fist and draw ..." (spoken)
[17:47:33] pen down: ring blue                        sim: light blue, level 3
[17:47:40] pen up                                     sim: light warm, level 1
           ... two more strokes ...
[17:47:47] drew: 3 stroke(s), 57 points
[17:47:47] thinks: tilts its head                     sim: light purple, level 2
                                                      sim: plays the move "air-doodle-think" (2.4 s)
[17:47:47] guess: the lamp's chat model has none (think/fast has no model here: ...); next
[17:47:50] guess: fish, by offline recognizer         (once the "hmm" has played)
[17:47:50] gesture: nod                               sim: nods (3.1 s)
[17:47:52] said: "I think it's a fish!" (spoken)      sim: says: I think it's a fish!
```

The guess is made while the lamp plays its "hmm", and the nod waits for the "hmm" to end: a nod
sent while a move plays cuts it short, and on `pai sim` a nod sent just as a move ends isn't played.

## On a real lamp

**Read this first:** the lamp's own docs list `humans/hands/tracked` as published by *"Eyes (when
built)"*. lamp-control, `lampos` and the simulator already carry hand tracks, but we found no hand
tracker in the eyes' code, and lamp-control's own docs (control.md) say lamp-body doesn't know
`follow` yet. Until both are built, `--hands lamp` either stops at once, saying the lamp doesn't
follow a hand yet, or waits and nothing is drawn. Everything below follows the docs and was tested
only against `lampos`'s fake lamp.

The lamp's eyes look for a hand only while a paired computer has the head **follow** one (a
`look` at `hand`), so Air Doodle pairs with `lampos` and asks for that:

1. In the Autonomous app, open the lamp, tap `</>` and turn on **Connect SDK**.
2. Install `lampos` and pair with a code that grants `body`, `look`, `light` and `speak`:

   ```sh
   GIT_LFS_SKIP_SMUDGE=1 uv pip install "git+https://github.com/autonomous-ai/physical-ai@main#subdirectory=os/crates/tasks/script-helper"
   lamp pair CODE --pin PIN --host lamp-1a2b.local
   ```

3. Play: `export ROBOT=lamp-1a2b.local && airdoodle play --hands lamp`. Run `airdoodle doctor`
   first to check what's there.

Because the head follows your hand, a palm held in the middle of the picture can still be drawing
a long line. Air Doodle adds the head's own turn back from `body/joint_states`: `base_yaw` (positive
to the lamp's right) and `head_pitch` (positive down), both signs measured on `pai sim`. The lamp
tells a hand at most four times a second, and only once it has moved by 5% of the picture, so
draw big and slowly.

## Privacy by design

- **No pictures, ever.** The lamp tells this computer where a palm is (two numbers, open or not),
  never the camera's picture. Air Doodle keeps only those points, and only for the round.
- **Your drawings stay on your computer.** A drawing is saved only with `--save DIR`. The live page
  is served on 127.0.0.1 and keeps nothing.
- **No key by default.** The default guesser is the lamp's own chat model: the character grid
  goes wherever the lamp's voice already sends its questions, under the lamp's own credential. A
  drawing goes to Anthropic only with `--guesser claude`, as a picture of the strokes, never a
  camera frame. `--guesser offline` keeps everything on this computer.
- **The head is yours.** A hand on the lamp's head, or a conversation, takes the body back from
  the follow at once (lampos leases).

## How it works

```
hand (lamp's topic, lampos, the pad, or a recording)
  └─ pen: closed = down, open = up; held open 1.5 s, gone 1 s, or a minute of drawing = done
       └─ drawing (as you see it: mirrored from the camera, the head's turn added back)
            └─ guessers in turn: the lamp's think/fast (text grid) → offline recognizer
                 └─ the lamp: blue while drawing, purple + "hmm" move, nod + the guess
```

| File | |
|---|---|
| `airdoodle/hands.py` | hand tracks, the pen, the head-follow correction, and the feeds: the lamp's topic, `lampos`, recordings |
| `airdoodle/drawing.py` | a drawing as strokes, as a character grid with a line per stroke, and as a PNG |
| `airdoodle/shapes.py` | the offline recognizer ($P point clouds) and its 12 doodles, drawn in code |
| `airdoodle/guess.py` | the guessers (the lamp's model, offline, Claude) and the defensive reading of answers |
| `airdoodle/game.py` | the lamp's part: the how-to, the ring, the thinking move, the nod or head shake, the line |
| `airdoodle/viewer.py` | the live page, which is also the drawing pad |
| `airdoodle/cli.py` | `airdoodle play` and `airdoodle doctor` |
| `demo/run_demo.py` | a recorded hand, put on the simulator's hand topic |
| `demo/make_recordings.py` | remakes the recordings in `airdoodle/drawings` |

The offline recognizer is the $P point-cloud recognizer (Vatavu, Anthony and Wobbrock, *Gestures
as Point Clouds*, ICMI 2012). It ignores stroke order and direction, which suits a hand in the air,
since some people draw a house's roof first and others last. Its doodles are drawn in code from
circles, arcs and lines; no dataset is used.

## Commands and options

| Command | |
|---|---|
| `airdoodle play` | play rounds until stopped, or until nobody draws for 2 minutes |
| `airdoodle doctor` | the lamp, its hand topic, its chat model, `lampos`, and Claude's setup |

| Option | Default | |
|---|---|---|
| `--hands topic\|pad\|lamp\|replay` | `topic` | the lamp's hand topic; the live page as a pad; a real lamp through `lampos`; a recording |
| `--replay NAME` | | with `--hands replay`: `fish`, `cat`, ... or a path |
| `--guesser auto\|lamp\|offline\|claude` | `auto` | `auto` and `lamp`: the lamp's model, then offline; `claude`: Claude, then offline |
| `--model` | `claude-opus-5-5` | with `--guesser claude` |
| `--rounds N` | `0` (until stopped) | with `--hands replay`, `1`: a recording holds one drawing |
| `--save DIR` | off | keep each drawing as a PNG |
| `--no-viewer`, `--port` | page on, `8770` | the live page on 127.0.0.1 |
| `--fov` | `62` | the camera's field of view across, in degrees |
| `--lamp`, `--host` | | with `--hands lamp`: which paired lamp |
| `--no-intro` | off | skip the spoken how-to |

## Tests

```sh
uv pip install -e '.[test]'
pytest -q
```

32 tests, all on fakes: no lamp, no simulator, no network. They use `pai.testing`'s fake bridge
(with `think/fast` answering JSON, the simulator's stand-in sentence, or nothing), `lampos`'s
`FakeLamp` for the follow and the hand events (skipped without `lampos`), and a stand-in Claude
client. They cover:

- the pen, mirroring and the head-follow correction;
- the character grid and the stroke notes;
- the recognizer on shaky copies of its doodles (at least 95% right) and on scribbles (mostly
  "can't tell");
- every recording;
- the defensive reading of answers and the fallbacks;
- two whole rounds;
- the live page and the pad (a pause with the button held, a circle staying round, bad presses);
- the command's one-line answers to common mistakes.

## Known limits

- **No real lamp sends hands yet**, as far as its docs and code show. The real-lamp path follows
  the docs and passed against `lampos`'s fake lamp only.
- **The head-follow correction is unmeasured.** It adds back `base_yaw` and `head_pitch` only. If
  the lamp also bends its shoulder or elbow to follow, vertical lines come out short. The 62° field
  of view comes from the docs (they give 60° to 78°), not from a measurement of the lens.
- **Untried: the lamp's real chat model reading a character grid.** The simulator runs no model.
- **The offline recognizer knows 12 doodles.** Anything else is "can't tell" or a wrong guess
  from those 12.
- **The demo hands are recordings** of the recognizer's own doodles made shaky, so the offline
  recognizer does well on them. A real hand will be harder.

## What's next

- The camera's picture (`camera/jpeg`) with a hand-landmark model on the computer: a fingertip
  instead of a palm, and no need to follow.
- Measure the field of view and the follow on a real lamp, and add the shoulder and elbow.
- Rounds in turn for two people, with the lamp keeping score.

## License

MIT. See [LICENSE](LICENSE).
