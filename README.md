# Air Doodle for Lamp

[![tests](https://github.com/mrnhuttrinh/lamp-air-doodle/actions/workflows/test.yml/badge.svg)](https://github.com/mrnhuttrinh/lamp-air-doodle/actions/workflows/test.yml)

**Draw something in the air in front of your lamp. It watches, thinks, and says what you drew.**

An entry for the [#1 Lamp Hackathon](https://www.autonomous.ai/lamp-hackathon) (theme: *Lamp at Work*):
a two-minute game for a break at your desk, or to warm up a room before a meeting.

<p align="center"><img src="docs/demo.gif" alt="Air Doodle on the Lamp simulator: a fish, then a cat, drawn on the live page while the lamp's ring glows blue, turns purple as it thinks, and the lamp nods and guesses" width="800"></p>
<p align="center"><sub>On the Lamp simulator: Mirror (left) and Air Doodle's live page (right), a recorded hand
(<a href="#about-the-demo-video">about the video</a>). With the lamp's lines spoken: <a href="docs/demo.mp4">docs/demo.mp4</a> ·
square, for social: <a href="docs/airdoodle-x.mp4">docs/airdoodle-x.mp4</a>.</sub></p>

## Play in 60 seconds

No lamp needed: the simulator, and the live page as your pad.

```sh
git clone https://github.com/mrnhuttrinh/lamp-air-doodle && cd lamp-air-doodle
uv venv && . .venv/bin/activate && uv pip install -e .
pai sim --background          # the simulated lamp; it prints an `export ROBOT=...` line: run it
airdoodle play --hands pad    # then open http://127.0.0.1:8770/ and draw
pai sim stop                  # when you're done
```

Press and drag to draw, let go, and wait a moment: the lamp thinks, nods and says its guess
(`pai mirror` shows it in 3D). **New drawing** starts over. On your phone instead: add `--lan`
([below](#on-your-phone)). On your own lamp: `airdoodle deploy` ([below](#put-it-on-your-lamp)), or with
its own camera as the hand, no phone: `airdoodle deploy --hands camera` ([below](#draw-in-the-air-the-lamp-alone)).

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
| **The lamp's own chat model** (default, first) | nothing: the lamp's `think/fast`, with the lamp's own credential | anything it can make out from the drawing told as **text** |
| **The lamp's agent** (default, second) | nothing: the lamp's `think/slow` (OpenClaw or Hermes on the lamp) | the same text; slower, seconds to a minute, while the ring stays purple |
| **The offline recognizer** (always last) | nothing, not even a network | only its 12 doodles: ball, sun, house, heart, star, fish, tree, cat, cup, arrow (any way it points), smiley face, moon |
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
answers, and the log says which one did. Some lamps have `think/fast` off (`pai doctor` says
"think fast is off"); then the lamp's agent answers, from the same grid, asked to keep its answer
unsaid so the game says it (a lamp from before that `say` setting reads every answer aloud: Air
Doodle then stops asking it). **On `pai sim` both answer with stand-in sentences** ("This is a
stand-in answer: no model runs on the simulated robot."), so after asking each once, the offline
recognizer gives every guess there. How well a lamp's real model or agent reads a character grid
hasn't been tried yet.

Claude sees the drawing as a picture (black lines on white) and should guess more, but it is
optional and off unless you ask for it: `ant auth login` (or set `ANTHROPIC_API_KEY`), install
the extra (`uv pip install -e '.[claude]'`), and play with `--guesser claude` (default model
`claude-opus-5-5`, `--model` to change it). It was tested only with a stand-in client, never
against the API.

## On your phone

```sh
airdoodle play --hands pad --lan
```

`--lan` serves the page on this computer's network too, and prints its link and a QR code to
scan. The link carries a random key (`?t=...`, or your own with `--token`); a request without it
is refused. Draw with a finger: the page doesn't scroll or zoom while you draw.

## Put it on your lamp

```sh
export ROBOT=lamp-1a2b.local  # Connect SDK on in the app (see "On a real lamp")
airdoodle deploy              # prints the pad's link and a QR code
```

`airdoodle deploy` puts the game on the lamp with `pai deploy`, to run there with no computer: the
`airdoodle` package, a `main.py` that plays round after round with the drawing pad, and the lamp
library with the websockets it runs on (a lamp may carry none for its programs). The page is on
the lamp's network behind a random key; scan the QR code with a phone on the same Wi-Fi.
`pai logs air-doodle -f` shows the game as it plays, `pai stop air-doodle` stops it and
`pai rm air-doodle` removes it. Deployed to `pai sim` on this computer, the page stays on
127.0.0.1.

Tried on `pai sim` only, with touch in Chrome emulating a phone (390 by 844):

```
[12:03:12] hands: the drawing pad in the viewer; guesses: the lamp's chat model then the lamp's agent then offline recognizer
[12:03:19] said: "Let's play Air Doodle! Draw something on the page, and let go when you're done. ..." (spoken)
[12:03:56] new drawing (from the page)
[12:04:06] drew: 2 stroke(s), 79 points
[12:04:06] guess: the lamp's chat model has none (think/fast has no model here: ...); next
[12:04:10] guess: the lamp's agent has none (think/slow has no agent here: a stand-in answer); next
[12:04:10] guess: house, by offline recognizer           sim: says: I think it's a house!
```

The program runs as the lamp's bridge's own user, with the network as the bridge has it (its
source, `apps.rs`, gives it a user, mount and PID namespace but not a network one). Whether a lamp
lets a program take a port on its Wi-Fi hasn't been checked on a lamp yet: if the link doesn't
open from a phone, play from a computer instead (`airdoodle play --hands pad --lan` with `ROBOT`
set to the lamp).

## Draw in the air, the lamp alone

```sh
export ROBOT=lamp-1a2b.local
airdoodle doctor                  # says whether the lamp sends its camera's pictures to programs
airdoodle deploy --hands camera   # the game on the lamp, its own camera as the hand
```

No phone, no pairing, no computer once it is deployed: the program on the lamp reads the lamp's
camera (`camera/jpeg`) and finds your hand itself. **Raise your hand beside your face and hold it
still** for a moment (the pen gets ready), **draw something big and slow** in the air, then **hold
still for about 2 seconds** (or drop your hand out of view): the lamp thinks and says its guess.
Pausing while you draw lifts the pen. The page in the deploy's link shows the drawing as it's
made. `airdoodle play --hands camera` plays the same way from a computer, the frames coming to it
over the network.

**How it works: a simple tracker in plain Python, no model.** A lamp's program may bring no numpy,
Pillow, compiled code or model files, so:

1. **The frame at an eighth of its size.** In a baseline JPEG each 8 x 8 block's first (DC)
   coefficient is the block's average, so decoding only those gives the picture at 160 x 120, in
   colour (`airdoodle/jpegdc.py`). The rest of each block must still be read to find the next one,
   but only skipped: its Huffman codes are looked up several at a time in a table over the next 16
   bits. It reads 4:2:0, 4:2:2 and 4:4:4 colour, grey, restart markers and frames without Huffman
   tables (as a camera's motion JPEG has); it refuses a progressive or broken JPEG with a clear error.
2. **The hand is moving skin.** Shrunk to 80 x 60, a cell is skin when its colour is in a YCbCr
   skin range, narrowed to your face's own colour when the lamp's eyes give a face
   (`humans/faces/tracked`), whose box is left out. Of the skin-coloured patches, the hand is the
   one that moves (with none moving, the biggest), its palm the patch's far end from your body;
   then it is followed from frame to frame (mean shift). Skin that keeps still for 8 seconds (a
   wooden desk, an arm on it) stops counting until it moves (`airdoodle/camhands.py`).
3. **The pen goes by stillness**, as nothing tells an open hand from a fist: up until the hand has
   been held still for 0.6 s, so raising it into view draws nothing; down while it moves; up while
   it keeps still, and held still 1.5 s more, the drawing is done. A hand missing for under 0.4 s
   isn't gone. Strokes come out as you see them: the camera's left is your right.

**How fast.** On a Mac (Apple M4, Python 3.11 `-I`), a 1280 x 960 frame of 105 to 134 kB takes
13 to 15 ms to decode and 16 ms in all with finding the hand; the tables are built once, in 45 ms.
On a real lamp (lamp-0c89: aarch64, 8 cores, Python 3.11.2, measured 18 Dec 2026 with the
decoder alone, deployed as a program), 1280 x 960 frames of 94, 130 and 167 kB took 85, 125 and
134 ms (median of 5), about 5 times the Mac's; the tables took 315 ms, once. So the lamp keeps up
with the camera's 5 frames a second with one process, and the hand is placed well under a second
after the camera saw it. Two processes taking frames in turn read 1.9 times as many on the Mac;
Air Doodle doesn't need them.
With no hand for 5 seconds, it reads at most 2 frames a second, to spare the lamp.

**Its limits.**

- **It needs the lamp to send `camera/jpeg` to programs.** The lamp we tried sends none yet (its
  software may be older): then the log says `camera: no frame on camera/jpeg in 10 s` and nothing
  is drawn. `airdoodle doctor` says what yours does.
- **It has not been run on a real lamp.** It was tried on pictures made on a computer, as JPEGs
  like the camera's: a photo of a person with the hand cut out and moved along each doodle's path,
  and drawn scenes. On those, a ball, a house, a star, a heart and a fish were guessed right at 2 to 4
  frames a second. The simulator's camera is a still test picture: it shows only that the frames
  are read.
- **Slow updates: draw big and slow.** At 3 to 5 places a second, a quick flick is a straight line.
  Draw shapes wider than your head, taking a few seconds each.
- **Skin colour and light.** Warm light, wooden furniture, beige walls and brown hair can look like
  skin; a face, once seen, narrows the colour, and still things fade, but a skin-coloured thing
  that moves can still be taken for your hand. Very dim light, coloured light and gloves don't
  work. One hand at a time; keep it away from your face (the face's box is left out) and in the
  picture (the head doesn't follow it).
- **A palm, not a fingertip.** The point is the middle of the hand's far end, so a bare forearm can
  pull it a little; the drawing's shape is what counts, not where it is.
- **Unmeasured on a lamp:** the camera's colours, and whether `camera/jpeg` is mirrored (Air
  Doodle takes it as the camera sees, like the face boxes). Its speed was measured (above).

## More ways to try it on the simulator

```sh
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

On the simulator, one round of a recorded fish logs this (the lines starting `sim:` come from `pai sim`):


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

- **No pictures leave the lamp.** The lamp tells this computer where a palm is (two numbers, open or
  not), never the camera's picture. Air Doodle keeps only those points, and only for the round.
  With `--hands camera` the program reads the camera's frames itself: deployed, on the lamp, in
  memory, at an eighth of their size, and nothing of them is kept, saved or sent but the palm's
  place. Played from a computer, the frames come to that computer over your network.
- **Your drawings stay on your computer.** A drawing is saved only with `--save DIR`. The live page
  is served on 127.0.0.1 and keeps nothing. With `--lan`, or deployed on the lamp, it is on your
  Wi-Fi too, behind a random key in its link: whoever has the link can draw and see the drawing,
  and no one else.
- **No key by default.** The default guesser is the lamp's own chat model: the character grid
  goes wherever the lamp's voice already sends its questions, under the lamp's own credential. A
  drawing goes to Anthropic only with `--guesser claude`, as a picture of the strokes, never a
  camera frame. `--guesser offline` keeps everything on this computer.
- **The head is yours.** A hand on the lamp's head, or a conversation, takes the body back from
  the follow at once (lampos leases).

## How it works

```
hand (lamp's topic, lampos, the lamp's camera read on the lamp, the pad, or a recording)
  └─ pen: closed = down, open = up (the camera: moving = down, still = up); held open 1.5 s,
     gone 1 s, or a minute of drawing = done
       └─ drawing (as you see it: mirrored from the camera, the head's turn added back)
            └─ guessers in turn: the lamp's think/fast (text grid) → its think/slow → offline recognizer
                 └─ the lamp: blue while drawing, purple + "hmm" move, nod + the guess
```

| File | |
|---|---|
| `airdoodle/hands.py` | hand tracks, the pen, the head-follow correction, and the feeds: the lamp's topic, `lampos`, recordings |
| `airdoodle/jpegdc.py` | a camera frame at an eighth of its size, colour and all: each JPEG block's average, in plain Python |
| `airdoodle/camhands.py` | the lamp's camera as the hand: moving skin outside the face, followed, and the pen by stillness |
| `airdoodle/drawing.py` | a drawing as strokes, as a character grid with a line per stroke, and as a PNG |
| `airdoodle/shapes.py` | the offline recognizer ($P point clouds) and its 12 doodles, drawn in code |
| `airdoodle/guess.py` | the guessers (the lamp's model, offline, Claude) and the defensive reading of answers |
| `airdoodle/game.py` | the lamp's part: the how-to, the ring, the thinking move, the nod or head shake, the line |
| `airdoodle/viewer.py` | the live page, which is also the drawing pad, on this computer or (with a key) its network |
| `airdoodle/qr.py` | the page's link as a QR code in text, with Python's standard library only |
| `airdoodle/cli.py` | `airdoodle play`, `airdoodle doctor` and `airdoodle deploy` |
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
| `airdoodle doctor` | the lamp, its hand topic, its camera's frames, its chat model, `lampos`, and Claude's setup |
| `airdoodle deploy` | put the game on the lamp (`--name`, `--port`, `--hands pad\|camera\|topic`, `--guesser`, `--token`) |

| Option | Default | |
|---|---|---|
| `--hands topic\|pad\|camera\|lamp\|replay` | `topic` | the lamp's hand topic; the live page as a pad; the lamp's camera, the hand found by Air Doodle; a real lamp through `lampos`; a recording |
| `--replay NAME` | | with `--hands replay`: `fish`, `cat`, ... or a path |
| `--guesser auto\|lamp\|agent\|offline\|claude` | `auto` | `auto`: the lamp's model, its agent, then offline; `lamp` or `agent`: that one, then offline; `claude`: Claude, then offline |
| `--agent-timeout` | `60` | seconds the lamp's agent may take |
| `--model` | `claude-opus-5-5` | with `--guesser claude` |
| `--rounds N` | `0` (until stopped) | with `--hands replay`, `1`: a recording holds one drawing |
| `--save DIR` | off | keep each drawing as a PNG |
| `--no-viewer`, `--port` | page on, `8770` | the live page on 127.0.0.1 |
| `--lan`, `--token` | off | the page on this computer's network too, behind a key in its link |
| `--wait` | `120` | end after this many seconds without a drawing (`0`: never) |
| `--fov` | `62` | the camera's field of view across, in degrees |
| `--lamp`, `--host` | | with `--hands lamp`: which paired lamp |
| `--no-intro` | off | skip the spoken how-to |

## Tests

```sh
uv pip install -e '.[test]'
pytest -q
```

64 tests, all on fakes: no lamp, no simulator, no network. They use `pai.testing`'s fake bridge
(with `think/fast` answering JSON, the simulator's stand-in sentence, or nothing, and its fake
agent for `think/slow`), `lampos`'s `FakeLamp` for the follow and the hand events (skipped
without `lampos`), and a stand-in Claude client. A few skip without their tool: `zxing-cpp` reads
the QR code back, and a Python 3.11 found by `uv` runs the deployed program as the lamp's would.
They cover:

- the pen, mirroring and the head-follow correction;
- the character grid and the stroke notes;
- the recognizer on shaky copies of its doodles (at least 95% right) and on scribbles (mostly
  "can't tell");
- every recording;
- the defensive reading of answers and the fallbacks;
- two whole rounds;
- the live page and the pad (a pause with the button held, a circle staying round, bad presses);
- the page's key on the network, **New drawing**, and the QR code;
- the lamp's agent (asked once on the simulator, once on a lamp that would say its answer aloud);
- the game ending at once when the lamp is gone, and one missed joint reading;
- `airdoodle deploy`: what it puts on the lamp, and that it imports nothing a lamp lacks;
- the camera: the DC picture against Pillow's whole decode (4:2:0, 4:2:2, 4:4:4, grey), restart
  markers, a frame without Huffman tables, a progressive or broken JPEG refused; the hand finder on
  drawn pictures (the face left out, moving skin first, still skin fading, the face's colour,
  following); camera frames made with Pillow, through the feed, the pen and a whole round (a
  circle is a ball), mirroring, a hand gone, a frame missed; `doctor`'s camera line; the camera's
  code on Python 3.11 `-I` with the standard library only;
- the command's one-line answers to common mistakes.

## Known limits

- **No real lamp sends hands yet**, as far as its docs and code show. The real-lamp path follows
  the docs and passed against `lampos`'s fake lamp only. `--hands camera` finds the hand itself, but
  needs a lamp that sends `camera/jpeg`, and hasn't run on one (see
  [Draw in the air, the lamp alone](#draw-in-the-air-the-lamp-alone)).
- **The head-follow correction is unmeasured.** It adds back `base_yaw` and `head_pitch` only. If
  the lamp also bends its shoulder or elbow to follow, vertical lines come out short. The 62° field
  of view comes from the docs (they give 60° to 78°), not from a measurement of the lens.
- **Untried: the lamp's real chat model or agent reading a character grid.** The simulator runs
  neither.
- **`airdoodle deploy` was tried on `pai sim` only.** The program carries its own lamp library and
  sets `ROBOT` from the `LAMP` a lamp gives it, and runs on Python 3.11 as a lamp's does, but
  whether a lamp lets it serve the page on its Wi-Fi is unchecked.
- **The offline recognizer knows 12 doodles.** Anything else is "can't tell" or a wrong guess
  from those 12.
- **The demo hands are recordings** of the recognizer's own doodles made shaky, so the offline
  recognizer does well on them. A real hand will be harder: on 56 doodles drawn apart from its
  templates (arrows at any angle, suns of 8 to 16 rays, a house in one line, ...), it got 45 right,
  8 "can't tell" and 3 wrong; on 64 drawings of things it doesn't know, it guessed 18 times
  (mostly unsure: a square as a ball, a wide ellipse as a fish).

### About the demo video

Recorded on the Lamp simulator: Mirror (left) and Air Doodle's live page (right). The simulator has
no hand to see, so the hand is a recorded drawing replayed into it (`demo/run_demo.py`), shown at
3× speed while it draws. The guesses come from the offline recognizer, because the simulator runs
no chat model. The voice in the MP4s is a text-to-speech stand-in.

## What's next

- Run `--hands camera` on a lamp that sends its camera: measure its speed there, and tune the skin
  colour and the stillness on real frames.
- Measure the field of view and the follow on a real lamp, and add the shoulder and elbow.
- Rounds in turn for two people, with the lamp keeping score.

## License

MIT. See [LICENSE](LICENSE).
