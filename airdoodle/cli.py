"""airdoodle: draw in the air in front of the lamp; it guesses what you drew and says it."""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import signal
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

import pai
import pai.client

from . import __version__, jpegdc, qr
from .camhands import CAMERA, CameraHands, jpeg_of
from .game import Game, LampGone
from .guess import AgentGuesser, ClaudeGuesser, Guessers, LampGuesser, ShapeGuesser
from .hands import BusHands, Feed, Gaze, LamposHands, ReplayHands, TOPIC
from .viewer import PadHands, Viewer

RECORDINGS = Path(__file__).parent / "drawings"


def log(line: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {line}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="airdoodle", description=__doc__)
    parser.add_argument("--version", action="version", version=f"airdoodle {__version__}")
    commands = parser.add_subparsers(dest="command")

    play = commands.add_parser("play", help="play: draw, and the lamp guesses")
    play.add_argument("--hands", choices=["topic", "pad", "camera", "lamp", "replay"], default="topic",
                      help="where the hand comes from: the lamp's humans/hands/tracked topic (default; on pai sim, "
                           "what demo/run_demo.py puts there), the viewer page as a drawing pad, the lamp's camera "
                           "(camera/jpeg, the hand found here in plain Python), a real lamp paired with lampos (its "
                           "head follows your hand), or a recording")
    play.add_argument("--replay", type=Path, help="with --hands replay: a recording (a name in airdoodle/drawings, or a path)")
    play.add_argument("--guesser", choices=["auto", "lamp", "agent", "offline", "claude"], default="auto",
                      help="auto (default): the lamp's own chat model, else the lamp's agent (slower), else the "
                           "offline recognizer; lamp: only the chat model, then offline; agent: only the agent, then "
                           "offline; claude: Claude looks at the drawing (your own credentials), else offline")
    play.add_argument("--agent-timeout", type=_at_least(5), default=60.0,
                      help="how long the lamp's agent may take to answer, in seconds")
    play.add_argument("--model", default="claude-opus-5-5", help="with --guesser claude: the model")
    play.add_argument("--rounds", type=_at_least(0, int), help="how many drawings (0: until stopped, the default; "
                                                              "with --hands replay, one: a recording holds one drawing)")
    play.add_argument("--no-intro", action="store_true", help="skip the spoken how-to")
    play.add_argument("--save", type=Path, help="keep each drawing as a PNG in this folder")
    play.add_argument("--no-viewer", action="store_true", help="don't serve the live page")
    play.add_argument("--port", type=_at_least(0, int, below=65536), default=8770, help="the live page's port")
    play.add_argument("--lan", action="store_true",
                      help="serve the page on this computer's network too, so a phone on the same Wi-Fi can draw; "
                           "its link carries a random key, and a request without it is refused")
    play.add_argument("--token", help="with --lan: the page's key, instead of a random one")
    play.add_argument("--wait", type=_at_least(0), default=120.0,
                      help="end the game after this many seconds without a drawing (0: wait as long as it takes)")
    play.add_argument("--fov", type=_at_least(1, below=180), default=62.0, help="the camera's field of view across, in degrees")
    play.add_argument("--lamp", help="with --hands lamp: the paired lamp's id")
    play.add_argument("--host", help="with --hands lamp: the lamp's address")

    commands.add_parser("doctor", help="what this computer and the lamp offer the game")

    put = commands.add_parser("deploy", help="put the game on the lamp ($ROBOT) to run there by itself, "
                                             "the drawing pad for phones on its network")
    put.add_argument("--name", default="air-doodle", help="its name on the lamp (pai apps, pai logs NAME)")
    put.add_argument("--port", type=_at_least(1024, int, below=65536), default=8770, help="the page's port on the lamp")
    put.add_argument("--hands", choices=["pad", "camera", "topic"], default="pad",
                     help="pad (default): the page is the hand; camera: the lamp's camera, the hand found on the "
                          "lamp by the program itself (the page shows the drawing); topic: the lamp's "
                          "humans/hands/tracked")
    put.add_argument("--guesser", choices=["auto", "lamp", "agent", "offline"], default="auto", help="as play's")
    put.add_argument("--token", help="the page's key, instead of a random one")

    args = parser.parse_args(argv)
    if args.command == "doctor":
        return doctor()
    if args.command == "deploy":
        return deploy(args)
    if args.command == "play":
        return pai.run(lambda: _play(args))
    parser.print_help()
    return 0


def _at_least(least: float, kind: type = float, below: float | None = None):
    def read(text: str):
        value = kind(text)
        if not value >= least:
            raise argparse.ArgumentTypeError(f"{text}: {least:g} at least")
        if below is not None and not value < below:
            raise argparse.ArgumentTypeError(f"{text}: under {below:g}")
        return value

    read.__name__ = kind.__name__  # argparse names the type in its "invalid int value" message
    return read


def _stop(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)  # so a kill lets the ring go, as Ctrl-C does


def _feed(args: argparse.Namespace, gaze: Gaze) -> Feed:
    if args.hands == "pad":
        return PadHands(gaze)
    if args.hands == "camera":
        return CameraHands(log=log)
    if args.hands == "lamp":
        try:
            return LamposHands.paired(args.lamp, args.host)
        except RuntimeError as missing:
            raise SystemExit(f"airdoodle: {missing}") from None
    if args.hands == "replay":
        if args.replay is None:
            raise SystemExit(f"--hands replay needs --replay NAME (one of: {', '.join(_recordings())})")
        path = args.replay if args.replay.exists() else RECORDINGS / f"{args.replay}.json"
        if not path.exists():
            raise SystemExit(f"--replay: no recording {str(args.replay)!r} (one of: {', '.join(_recordings())}, or a path)")
        return ReplayHands(path)
    return BusHands()


def _recordings() -> list[str]:
    return sorted(p.stem for p in RECORDINGS.glob("*.json"))


def guessers(choice: str, model: str = "claude-opus-5-5", agent_timeout: float = 60.0) -> Guessers:
    chosen = {
        "auto": lambda: [LampGuesser(), AgentGuesser(timeout=agent_timeout), ShapeGuesser()],
        "lamp": lambda: [LampGuesser(), ShapeGuesser()],
        "agent": lambda: [AgentGuesser(timeout=agent_timeout), ShapeGuesser()],
        "offline": lambda: [ShapeGuesser()],
        "claude": lambda: [ClaudeGuesser(model), ShapeGuesser()],
    }[choice]()
    return Guessers(chosen, log=log)


def _rounds(args: argparse.Namespace) -> int:
    if args.rounds is not None:
        return args.rounds
    return 1 if args.hands == "replay" else 0  # a recording holds one drawing; no use asking for another


def _play(args: argparse.Namespace) -> int:
    # The head's own turn is added back when the head may move while you draw: following the hand
    # (lampos), or whatever the lamp does while its camera watches.
    gaze = Gaze(args.fov, follow=args.hands in ("lamp", "camera"))
    feed = _feed(args, gaze)
    token = (args.token or secrets.token_urlsafe(9)) if args.lan else args.token
    try:
        viewer = None if args.no_viewer else Viewer(
            args.port, feed if isinstance(feed, PadHands) else None, lan=args.lan, token=token, fresh=feed.fresh)
    except OSError as taken:
        raise SystemExit(f"airdoodle: the live page can't have port {args.port} ({taken.strerror}): "
                         "choose another with --port, or play with --no-viewer") from None
    try:
        lamp = pai.connect()
    except pai.NotConnected as error:  # most often: pai sim isn't running, or ROBOT isn't its address
        if viewer:
            viewer.close()
        raise SystemExit(f"airdoodle: {error}") from None
    signal.signal(signal.SIGTERM, _stop)
    code = 0
    with lamp:
        game = Game(feed, guessers(args.guesser, args.model, args.agent_timeout), gaze, log, viewer, args.save,
                    wait_for_ink=args.wait, alive=lambda: not lamp.closed)
        log(f"hands: {feed.name}; guesses: {' then '.join(game.guessers.names)}")
        if viewer:
            for url in viewer.urls:
                log(f"live page: {url}")
            if args.lan:
                print("\n".join(qr.text_lines(viewer.urls[0])), flush=True)
        if args.hands == "topic":
            log(f"waiting for a hand on {TOPIC} (on pai sim: run demo/run_demo.py, or play with --hands pad)")
        if args.hands == "camera":
            log(f"watching {CAMERA} for a hand: raise it and hold it still, then draw big and slow; hold still to finish")
        try:
            if not args.no_intro:
                game.intro()  # before the hands: a hand during the how-to isn't a drawing
            try:
                feed.start()
            except RuntimeError as why:  # a real lamp not paired, or one that can't follow a hand yet
                raise SystemExit(f"airdoodle: {why}") from None
            played = game.play(_rounds(args), intro=False)
            log(f"played {played} round(s)")
        except KeyboardInterrupt:
            log("stopped")
        except (LampGone, pai.NotConnected) as gone:
            # Ends now, not after the wait for a drawing: a program deployed on the lamp is started
            # again by the lamp, and on a computer, start it again once the lamp is back.
            log(f"the lamp is gone ({gone}); stopping")
            code = 1
        finally:
            game.close()
            feed.close()
            if viewer:
                viewer.close()
    return code


MAIN = '''"""Air Doodle, as `airdoodle deploy` put it on the lamp: it runs here by itself. Its log
(`pai logs {name}`) has the page's link."""

import os
import sys

# A lamp's bridge gives its programs LAMP (lamp-0c89: 127.0.0.1:8765), not the ROBOT the lamp
# library reads; pai sim gives ROBOT. Before the library is imported.
os.environ.setdefault("ROBOT", os.environ.get("LAMP", "127.0.0.1:8765"))

from airdoodle.cli import main  # noqa: E402

sys.exit(main({args!r}))
'''


MOST_BYTES = 5 * 1024 * 1024  # a deployed program, all its files


def stage(folder: Path, play: list[str], name: str) -> int:
    """The program's folder: main.py, the airdoodle package, and the lamp library with the
    websockets it runs on. A lamp's bridge may carry no `pai` for programs (lamp-0c89's says
    `library: lampos-kit`, and a deploy there crashed with "No module named 'pai'"), and the bridge
    puts the program's folder first on sys.path, so the program brings its own. Returns its bytes."""
    shutil.copytree(Path(__file__).parent, folder / "airdoodle", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for path, data in pai.client._own_library().items():  # pai/… and websockets/…: .py files only
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(data)
    (folder / "main.py").write_text(MAIN.format(name=name, args=play))
    size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
    if size > MOST_BYTES:
        raise SystemExit(f"airdoodle deploy: {size:,} bytes, over the lamp's 5 MiB for a program")
    return size


def deploy(args: argparse.Namespace) -> int:
    """Puts the game on the lamp: the airdoodle package, the lamp library, and a main.py that plays
    it there with no end, the page on the lamp's own network behind a key (on pai sim, on this
    computer only)."""
    token = args.token or secrets.token_urlsafe(9)
    try:
        lamp = pai.connect()
    except pai.NotConnected as error:
        raise SystemExit(f"airdoodle deploy: {error}") from None
    with lamp:
        host = urllib.parse.urlsplit(lamp.url).hostname or "127.0.0.1"
        here = host in ("localhost", "::1") or host.startswith("127.")  # pai sim, on this computer
        play = ["play", "--hands", args.hands, "--guesser", args.guesser, "--rounds", "0", "--wait", "0", "--no-intro",
                "--port", str(args.port), "--token", token, *([] if here else ["--lan"])]
        with tempfile.TemporaryDirectory(prefix="airdoodle-") as folder:
            program = Path(folder) / args.name
            stage(program, play, args.name)
            try:
                answer = pai.deploy(program, name=args.name)
            except (pai.LampError, ValueError) as error:
                raise SystemExit(f"airdoodle deploy: {error}") from None
    started = answer.get("started") or {}
    print(f"deployed {args.name} to {host}: {answer.get('files')} files, {answer.get('bytes')} bytes; "
          f"{started.get('state', 'state unknown')}" + (f", pid {started['pid']}" if started.get("pid") else ""))
    url = f"http://{host}:{args.port}/?t={token}"
    page = "the pad" if args.hands == "pad" else "the drawing, as it's made"
    print(f"{page}: {url}" + ("" if here else "  (from a phone or computer on the lamp's Wi-Fi)"))
    print("\n".join(qr.text_lines(url)))
    print(f"pai logs {args.name} -f    what the lamp is doing, and the page's other addresses")
    print(f"pai stop {args.name}       stops it (pai start {args.name} again); pai rm {args.name} removes it")
    return 0 if started.get("state") in ("running", "starting") else 1


def camera_check(seconds: float = 3.0) -> str:
    """Whether the lamp sends its camera's pictures to programs (--hands camera needs them), and
    how long one takes to read on this computer."""
    frames, last = 0, None
    try:
        with pai.listen(CAMERA, seconds=seconds, queue_size=1) as heard:
            for last in heard:
                frames += 1
    except pai.LampError as error:
        return f"camera ({CAMERA}): not heard ({error})"
    if not frames:
        return f"camera ({CAMERA}): no frame in {seconds:g} s: --hands camera can't see a hand on this lamp (yet)"
    jpeg = jpeg_of(last)
    if jpeg is None:
        return f"camera ({CAMERA}): {frames} message(s), but not a JPEG in them"
    try:
        jpegdc.decode(jpeg)  # the first builds the Huffman tables
        started = time.perf_counter()
        small = jpegdc.decode(jpeg)
        took = time.perf_counter() - started
    except jpegdc.JpegError as error:
        return f"camera ({CAMERA}): {frames} frame(s), but this can't read them: {error}"
    width, height = small.pixels
    return (f"camera ({CAMERA}): {frames / seconds:.1f} frames/s, {width} x {height}, {len(jpeg) // 1000} kB; "
            f"one read here in {1000 * took:.0f} ms (--hands camera)")


def doctor() -> int:
    print(f"airdoodle {__version__}")
    ok = True
    try:
        with pai.connect():
            topics = {t["topic"] for t in pai.topics()}
            print(f"lamp: answers; {TOPIC}: {'there' if TOPIC in topics else 'missing'}")
            print(camera_check())
            try:
                answer = pai.think_fast("Reply with the word ready.", "Answer with one word.", persona=False, timeout=15)
                stand_in = "stand-in answer" in answer
                print(f"lamp's chat model: {'none here (a stand-in answer): guesses fall back to the offline recognizer' if stand_in else 'answers: ' + repr(answer[:40])}")
            except pai.LampError as error:
                print(f"lamp's chat model: no ({error}); guesses fall back to the offline recognizer")
    except pai.LampError as error:
        ok = False
        print(f"lamp: no answer ({error}); is pai sim running, and ROBOT set?")
    try:
        import lampos  # noqa: F401

        print("real lamp (--hands lamp): lampos installed; pair with `lamp pair CODE --pin PIN --host lamp-xxxx.local` (grants: body, look, light, speak)")
    except ImportError:
        print("real lamp (--hands lamp): lampos not installed (see the README)")
    try:
        import anthropic  # noqa: F401

        credentials = "set" if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") else "not in the environment (or use `ant auth login`)"
        print(f"Claude (--guesser claude, optional): anthropic installed; credentials {credentials}")
    except ImportError:
        print("Claude (--guesser claude, optional): not installed; the default needs no key")
    print(f"recordings: {', '.join(_recordings())}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
