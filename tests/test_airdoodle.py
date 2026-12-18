import base64
import hashlib
import json
import math
import random
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pai
import pytest
from pai.testing import FakeBody, FakeRing, lamp_bridge

from airdoodle import __version__, cli
from airdoodle.cli import RECORDINGS, main
from airdoodle.drawing import Drawing
from airdoodle.game import Game
from airdoodle.guess import AgentGuesser, ClaudeGuesser, Guess, GuessError, Guessers, LampGuesser, ShapeGuesser, parse
from airdoodle.hands import Gaze, HandTrack, Pen, ReplayHands, load_track, record, track_from
from airdoodle.shapes import TEMPLATES, Recognizer, wobble
from airdoodle.viewer import PadHands, Viewer

STAND_IN = "This is a stand-in answer: no model runs on the simulated robot."


def drawn(name: str) -> Drawing:
    """A recording, through the pen, as the game would see it."""
    pen, gaze = Pen(), Gaze()
    for i, sample in enumerate(load_track(RECORDINGS / f"{name}.json")):
        hand = track_from(sample)
        pen.hand(i * 0.2, gaze.point(hand), hand.open)
    return pen.drawing()


@pytest.fixture
def bridge():
    fake = lamp_bridge(fast=True)
    FakeBody(fake)
    FakeRing(fake)
    fake.add_topic("humans/hands/tracked", "lamp_msgs/HandTrack", kind="event")
    try:
        with pai.connect(f"127.0.0.1:{fake.port}"):
            yield fake
    finally:
        fake.close()


def calls(bridge, service: str) -> list:
    return [request for name, request in list(bridge.calls) if name == service]


def think_fast_answers(bridge, text: str) -> list:
    asked = []

    def answer(request):
        asked.append(request)
        return {"text": text}

    # The answer is swapped in place: taking the service away and adding it again raced with the
    # client hearing both, so a call could still go to the one taken away ("went away").
    with bridge.lock:
        services = [service for service in bridge.services.values() if service["name"] == "think/fast"]
        for service in services:
            service["handler"] = answer
    if not services:
        bridge.add_service("think/fast", answer)
    return asked


# The command


def test_version(capsys):
    with pytest.raises(SystemExit):
        main(["--version"])
    assert capsys.readouterr().out.strip() == f"airdoodle {__version__}"


def test_a_replay_plays_its_one_drawing_and_ends(monkeypatch):
    # A recording holds one drawing: asking for another meant two minutes of waiting for nothing.
    rounds = []
    monkeypatch.setattr(cli, "_play", lambda args: rounds.append(cli._rounds(args)) or 0)
    monkeypatch.setattr(pai, "run", lambda play: play())
    main(["play", "--hands", "replay", "--replay", "fish"])
    main(["play", "--hands", "replay", "--replay", "fish", "--rounds", "3"])
    main(["play", "--hands", "pad"])
    assert rounds == [1, 3, 0]


def test_a_mistake_is_said_in_one_line_not_a_traceback(monkeypatch, capsys):
    monkeypatch.setattr(pai, "run", lambda play: play())
    with pytest.raises(SystemExit) as stopped:
        main(["play", "--hands", "replay", "--replay", "fsh"])
    assert "no recording 'fsh'" in str(stopped.value.code) and "fish" in str(stopped.value.code)
    for wrong in (["--port", "99999"], ["--fov", "0"], ["--rounds", "-1"]):
        with pytest.raises(SystemExit):
            main(["play", *wrong])
        assert f"argument {wrong[0]}" in capsys.readouterr().err
    with socket.socket() as taken:  # the live page's port, already someone's
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(SystemExit) as stopped:
            main(["play", "--hands", "pad", "--port", str(taken.getsockname()[1])])
    assert "can't have port" in str(stopped.value.code) and "--no-viewer" in str(stopped.value.code)
    monkeypatch.setenv("ROBOT", f"127.0.0.1:{_free_port()}")  # no lamp there
    with pytest.raises(SystemExit) as stopped:
        main(["play", "--no-viewer"])
    assert str(stopped.value.code).startswith("airdoodle: could not connect")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


# Hands and the pen


def test_a_hand_is_taken_as_the_lamp_takes_it():
    assert track_from({"x": 0.4, "y": 0.6, "open": False, "confidence": 0.9}) == HandTrack(0.4, 0.6, False, 0.9)
    assert track_from({"x": 0.4, "y": 0.6, "open": False, "confidence": 0.3}) is None  # unsure
    assert track_from({"x": 1.2, "y": 0.6, "open": False, "confidence": 0.9}) is None  # off the picture
    assert track_from({"seen": False}) is None
    assert track_from({"seen": True, "x": 0.5, "y": 0.5, "open": True, "confidence": 0.8, "size": 0.1}).open


def test_the_drawing_is_as_the_person_sees_it():
    gaze = Gaze(across=60)
    # The camera faces the person: a palm on the picture's right is on their left.
    left, _ = gaze.point(HandTrack(0.8, 0.5, False))
    right, _ = gaze.point(HandTrack(0.2, 0.5, False))
    assert left < 0 < right
    _, low = gaze.point(HandTrack(0.5, 0.9, False))
    assert low > 0  # y down


def test_a_following_head_is_added_back():
    centre = HandTrack(0.5, 0.5, False)
    still = Gaze(follow=False).point(centre, {"base_yaw": math.radians(10), "head_pitch": math.radians(5)})
    assert still == (0, 0)
    # The head turned 10 degrees to the lamp's right (the person's left) and 5 down to keep the
    # palm in the middle: the palm is there, not in the middle.
    x, y = Gaze(follow=True).point(centre, {"base_yaw": math.radians(10), "head_pitch": math.radians(5)})
    assert (round(x, 6), round(y, 6)) == (-10, 5)


def test_a_closed_hand_draws_and_an_open_hand_lifts_the_pen():
    pen = Pen(lift=1.5)
    assert pen.hand(0.0, (0, 0), open_hand=True) is None
    assert pen.hand(0.2, (0, 0), open_hand=False) == "down"
    pen.hand(0.4, (1, 0), open_hand=False)
    pen.hand(0.6, (1, 1), open_hand=False)
    assert pen.hand(0.8, (1, 1), open_hand=True) == "up"
    assert pen.strokes == [[(0, 0), (1, 0), (1, 1)]]
    assert not pen.done(1.0, silent_means_gone=False)
    assert pen.done(2.4, silent_means_gone=False)  # held open 1.6 s


def test_a_hand_gone_ends_the_drawing():
    pen = Pen(gone=1.0)
    for i in range(4):
        pen.hand(i * 0.2, (i, 0), open_hand=False)
    assert pen.lost(1.0) == "up"
    assert not pen.done(1.5, silent_means_gone=False)
    assert pen.done(2.0, silent_means_gone=False)
    # A feed that says a hand each look: silence is a hand gone.
    quiet = Pen(gone=1.0)
    for i in range(4):
        quiet.hand(i * 0.2, (i, 0), open_hand=False)
    assert quiet.done(1.7) and not quiet.done(1.3)


def test_nothing_drawn_is_never_done():
    pen = Pen()
    pen.hand(0.0, (0, 0), open_hand=True)
    assert not pen.done(100.0)


def test_a_recording_round_trips_through_the_lamps_picture():
    drawing = Drawing([[(0.0, 0.0), (1.0, 0.0)], [(0.5, 0.5)]])
    track = record(drawing, hz=5, hold=1.0)
    assert [s["open"] for s in track] == [False, False, True, True, False, False, True, True, True, True, True]
    assert track[0]["x"] > track[1]["x"]  # mirrored: the person's right is the picture's left
    pen, gaze = Pen(), Gaze()
    for sample in track:
        hand = track_from(sample)
        pen.hand(sample["t"], gaze.point(hand), hand.open)
    assert len(pen.strokes) == 2 and pen.strokes[0][0][0] < pen.strokes[0][1][0]


# The drawing as text, and as a picture


def test_the_drawing_as_a_grid_of_characters():
    square = Drawing([[(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]])
    grid = square.ascii(10).splitlines()
    assert len(grid) == 10 and all(len(row) == 10 for row in grid)
    assert grid[0] == "#" * 10 and grid[-1] == "#" * 10
    assert all(row[0] == "#" and row[-1] == "#" and set(row[1:-1]) == {"."} for row in grid[1:-1])
    wide = Drawing([[(0, 0), (4, 1)]]).ascii(20).splitlines()
    assert len(wide[0]) == 20 and len(wide) == 5  # its shape kept


def test_each_stroke_is_described():
    circle = [(0.5 + 0.5 * math.cos(a / 10), 0.5 + 0.5 * math.sin(a / 10)) for a in range(64)]
    summary = Drawing([circle, [(0.0, 1.2), (1.0, 1.2)], [(0.5, 0.5)]]).summary()
    assert summary.splitlines() == [
        "3 strokes, in the order drawn:",
        "1. a closed loop, big, at the middle centre",
        "2. an open line, big, at the bottom centre",
        "3. a dot, small, at the middle centre",
    ]


def test_the_drawing_as_a_picture():
    png = drawn("fish").png(256)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


# The offline recognizer


def test_the_recognizer_knows_its_doodles_drawn_shakily():
    recognizer, rng = Recognizer(), random.Random(3)
    tried = right = 0
    for name, drawings in TEMPLATES.items():
        for drawing in drawings:
            for _ in range(3):
                tried += 1
                right += recognizer.matches(wobble(drawing, rng))[0].name == name
    assert right / tried >= 0.95, f"{right} of {tried}"


def test_the_recordings_are_guessed():
    guesser = ShapeGuesser()
    for path in sorted(RECORDINGS.glob("*.json")):
        guess = guesser.guess(drawn(path.stem))
        assert guess.best == path.stem, f"{path.stem}: {guess}"


def test_scribbles_are_mostly_not_guessed():
    guesser, rng = ShapeGuesser(), random.Random(5)
    told = 0
    for _ in range(20):
        strokes = [[(rng.random(), rng.random()) for _ in range(rng.randint(4, 9))] for _ in range(rng.randint(1, 3))]
        told += guesser.guess(Drawing(strokes)).best is not None
    assert told <= 3


# Reading a model's answer


def test_an_answer_is_read_defensively():
    assert parse('{"guess": "Fish", "runner_up": "a whale", "sure": false}', "m") == Guess("fish", "whale", False, "m")
    assert parse('Sure! {"guess": "coffee cup", "runner_up": null, "sure": true} Hope that helps', "m").best == "coffee cup"
    assert parse('{"guess": null, "runner_up": null, "sure": false}', "m") == Guess(None, None, False, "m")
    assert parse("A house.", "m") == Guess("house", None, True, "m")
    for bad in (STAND_IN, "", '{"guess": "a very long winded description of things"}', '{"oops": 1}', "{not json}"):
        with pytest.raises(GuessError):
            parse(bad, "m")


def test_the_lines_the_lamp_says():
    assert Guess("fish").line() == "I think it's a fish!"
    assert Guess("owl", "egg", sure=False).line() == "I think it's an owl... or maybe an egg?"
    assert "can't tell" in Guess(None).line()


# The lamp's own chat model, on the fake bridge


def test_the_lamps_model_gets_the_drawing_as_text(bridge):
    asked = think_fast_answers(bridge, '{"guess": "fish", "runner_up": "leaf", "sure": true}')
    guess = LampGuesser().guess(drawn("fish"))
    assert guess == Guess("fish", "leaf", True, "the lamp's chat model")
    (request,) = asked
    assert request["persona"] is False and "JSON" in request["system"]
    assert "#" in request["prompt"] and "3 strokes" in request["prompt"]
    assert len(request["prompt"].encode()) <= 8192 and len(request["system"].encode()) <= 4096


def test_the_simulators_stand_in_answer_falls_back_to_the_recognizer(bridge):
    said = []
    guess = Guessers([LampGuesser(), ShapeGuesser()], log=said.append).guess(drawn("house"))
    assert guess == Guess("house", guess.runner_up, guess.sure, "offline recognizer")
    assert "has no model here" in said[0]


def test_no_chat_model_at_all_falls_back_too(bridge):
    bridge.remove_service("think/fast")
    said = []
    guess = Guessers([LampGuesser(timeout=2), ShapeGuesser()], log=said.append).guess(drawn("star"))
    assert guess.best == "star" and guess.by == "offline recognizer"
    assert said and said[0].startswith("guess: the lamp's chat model has none")


# Claude, with a stand-in client (no network)


class FakeClaude:
    def __init__(self, text: str, stop_reason: str = "end_turn") -> None:
        self.text, self.stop_reason, self.asked = text, stop_reason, []
        self.beta = self
        self.messages = self

    def create(self, **request):
        self.asked.append(request)
        block = type("Block", (), {"type": "text", "text": self.text})()
        return type("Response", (), {"stop_reason": self.stop_reason, "content": [block]})()


def test_claude_sees_the_drawing_as_a_picture():
    pytest.importorskip("anthropic")
    client = FakeClaude('{"guess": "cat", "runner_up": "owl", "sure": true}')
    guess = ClaudeGuesser(client=client).guess(drawn("cat"))
    assert guess == Guess("cat", "owl", True, "Claude")
    (request,) = client.asked
    assert request["model"] == "claude-opus-5-5" and request["fallbacks"] == "default"
    image, question = request["messages"][0]["content"]
    assert image["type"] == "image" and image["source"]["media_type"] == "image/png"
    assert request["output_config"]["format"]["type"] == "json_schema"


def test_a_refusal_falls_back_to_the_recognizer():
    pytest.importorskip("anthropic")
    said = []
    claude = ClaudeGuesser(client=FakeClaude("", stop_reason="refusal"))
    guess = Guessers([claude, ShapeGuesser()], log=said.append).guess(drawn("cup"))
    assert guess.best == "cup" and "declined" in said[0]


class NoCredentials(FakeClaude):
    def create(self, **request):  # what anthropic's client raises when it finds no key, token or sign-in
        raise TypeError(
            '"Could not resolve authentication method. Expected one of api_key, auth_token, or credentials to be '
            'set. Or for the `Authorization` header to be explicitly omitted"'
        )


def test_claude_without_credentials_falls_back_to_the_recognizer():
    pytest.importorskip("anthropic")
    said = []
    claude = ClaudeGuesser(client=NoCredentials(""))
    guess = Guessers([claude, ShapeGuesser()], log=said.append).guess(drawn("cup"))
    assert guess.best == "cup" and guess.by == "offline recognizer"
    assert "no working credentials" in said[0] and "ant auth login" in said[0]


# The game, on the fake bridge


def test_a_round_from_hand_to_guess(bridge):
    think_fast_answers(bridge, '{"guess": "fish", "runner_up": "leaf", "sure": true}')
    feed = ReplayHands(RECORDINGS / "fish.json", speed=20)
    said: list[str] = []
    game = Game(feed, Guessers([LampGuesser(), ShapeGuesser()], log=said.append), log=said.append)
    feed.start()
    try:
        guess = game.round()
    finally:
        feed.close()
        game.close()
    assert guess == Guess("fish", "leaf", True, "the lamp's chat model")
    assert calls(bridge, "voice/say")[-1]["text"] == "I think it's a fish!"
    moods = calls(bridge, "body/mood")
    assert any(r.get("gesture") == "nod" for r in moods)
    assert "pen down: ring blue" in said and "pen up" in said
    assert any(line.startswith("drew: 3 stroke(s)") for line in said)


def test_a_scribble_gets_a_head_shake(bridge, tmp_path):
    think_fast_answers(bridge, '{"guess": null, "runner_up": null, "sure": false}')
    rng = random.Random(1)
    scribble = Drawing([[(rng.random(), rng.random()) for _ in range(8)]])
    path = tmp_path / "scribble.json"
    path.write_text(json.dumps({"track": record(scribble, hz=20, hold=1.8)}))
    feed = ReplayHands(path, speed=1)
    game = Game(feed, Guessers([LampGuesser(), ShapeGuesser()], log=lambda _: None), log=lambda _: None, save=tmp_path)
    feed.start()
    try:
        guess = game.round()
    finally:
        feed.close()
    assert guess.best is None
    assert "can't tell" in calls(bridge, "voice/say")[-1]["text"]
    assert any(r.get("gesture") == "headshake" for r in calls(bridge, "body/mood"))
    assert list(tmp_path.glob("doodle-*.png"))


# The live page, and the page as a pad


def test_the_page_shows_the_drawing_and_is_a_pad():
    pad = PadHands()
    viewer = Viewer(port=0, pad=pad)
    try:
        page = urllib.request.urlopen(viewer.url, timeout=5).read().decode()
        assert "Air <span>Doodle</span>" in page
        # Posts sent together could arrive swapped (a release before its press: 7 in 100 in Chrome),
        # leaving the pen down; the page sends each once the one before is answered.
        assert "posted = posted.then(() => fetch(" in page
        post = urllib.request.Request(viewer.url + "pad", data=json.dumps({"x": 0.2, "y": 0.7, "down": True}).encode(), method="POST")
        assert urllib.request.urlopen(post, timeout=5).status == 204
        ((_, hand),) = pad.take(1.0)
        assert hand.x > 0.5 and hand.y == 0.7 and not hand.open  # mirrored into the camera's picture
        viewer.show(status="I think it's a fish!")
        with urllib.request.urlopen(viewer.url + "events", timeout=5) as events:
            line = events.readline().decode()
        assert line.startswith("data: ") and json.loads(line[6:])["status"] == "I think it's a fish!"
    finally:
        viewer.close()


def test_the_pad_refuses_a_press_it_cant_place():
    # json takes NaN, and a NaN press ended the game in a traceback once it reached the drawing.
    pad = PadHands()
    viewer = Viewer(port=0, pad=pad)
    try:
        for body in (b'{"x": NaN, "y": 0.5, "down": true}', b'{"x": 0.5, "y": Infinity, "down": true}', b"[]", b"not json", b'{"x": 1}'):
            post = urllib.request.Request(viewer.url + "pad", data=body, method="POST")
            with pytest.raises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(post, timeout=5)
            assert refused.value.code == 400, body
        assert pad.take(0.2) == []
    finally:
        viewer.close()


def test_a_circle_drawn_on_the_pad_stays_round():
    # The page is square, the camera's picture 4:3: a circle mustn't reach the guessers as an
    # ellipse (it came out 1.28 times as wide as tall, and a house drawn in one line was "a ball").
    gaze = Gaze(across=62)
    pad = PadHands(gaze)
    pressed = [(0.5 + 0.4 * math.cos(a / 8), 0.5 + 0.4 * math.sin(a / 8)) for a in range(51)]
    for x, y in pressed:
        pad.pressed(x, y, down=True)
    drawing = Drawing([[gaze.point(hand) for _, hand in pad.take(1.0)]])
    x0, y0, x1, y1 = drawing.bounds()
    assert (x1 - x0) / (y1 - y0) == pytest.approx(1.0, abs=0.02)
    # and the page draws it back where it was pressed
    page = [pad.on_page(p) for p in drawing.strokes[0]]
    assert all(math.dist(a, b) < 1e-3 for a, b in zip(page, pressed))


def test_a_still_press_on_the_pad_is_still_drawing(bridge):
    # The page tells a press only as the pointer moves: a pause at a corner, the button held, is
    # silence, and silence mustn't end the drawing as a hand gone from the picture would.
    pad, said = PadHands(), []
    game = Game(pad, Guessers([ShapeGuesser()], log=said.append), log=said.append)
    playing = threading.Thread(target=game.round)
    playing.start()
    time.sleep(0.3)
    for i in range(11):
        pad.pressed(0.2 + 0.06 * i, 0.5, down=True)
        time.sleep(1.3 if i == 5 else 0.05)
    pad.pressed(0.8, 0.5, down=False)
    playing.join(15)
    game.close()
    assert "drew: 1 stroke(s), 11 points" in said


# A real lamp's hands, through lampos's fake lamp


def test_a_real_lamps_hand_events_and_follow():
    testing = pytest.importorskip("lampos.testing")
    from airdoodle.hands import LamposHands

    lamp = {}

    async def connect():  # a fake lamp on the feed's own loop
        lamp["fake"] = testing.FakeLamp(grants=("body", "look", "light", "speak"))
        await lamp["fake"].__aenter__()
        return await lamp["fake"].connect()

    feed = LamposHands(connect)
    feed.start()
    fake = lamp["fake"]
    try:
        assert any(asked.get("at") == "hand" for asked in fake.asked("look"))
        track = testing.hand_track("circle", seconds=2.0, hz=15, open=False)
        feed.run(fake.emit_hand_track(track))
        hands = []
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and (not hands or hands[-1] is not None):
            hands += [hand for _, hand in feed.take(0.2)]
        assert sum(h is not None and not h.open for h in hands) >= 4
        assert hands[-1] is None  # `seen: false` once it's gone
    finally:
        feed.run(feed._stop())
        feed.run(fake.__aexit__(None, None, None))
        feed._lamp = None
        feed.close()


def test_a_lamp_that_cant_follow_a_hand_is_said_plainly():
    # control.md: today's lamp-body doesn't know `follow` yet, so this is what a real lamp says now.
    testing = pytest.importorskip("lampos.testing")
    from airdoodle.hands import LamposHands

    lamp = {}

    async def connect():
        lamp["fake"] = testing.FakeLamp(grants=("body", "look", "light", "speak"), follows_hand=False)
        await lamp["fake"].__aenter__()
        return await lamp["fake"].connect()

    feed = LamposHands(connect)
    try:
        with pytest.raises(RuntimeError, match="--hands lamp: .*doesn't follow a hand yet"):
            feed.start()
    finally:
        feed.run(feed._stop())
        feed.run(lamp["fake"].__aexit__(None, None, None))
        feed._lamp = None
        feed.close()


# The lamp's agent (think/slow), for a lamp whose think/fast is off


def agent_answers(bridge, text: str, agent=None):
    from pai.testing import FakeAgent

    return (agent or FakeAgent)(bridge, answer=text, fast=True)


def test_the_lamps_agent_gets_the_drawing_as_text_and_keeps_quiet(bridge):
    agent = agent_answers(bridge, '{"guess": "fish", "runner_up": "leaf", "sure": true}')
    guess = AgentGuesser(timeout=10).guess(drawn("fish"))
    assert guess == Guess("fish", "leaf", True, "the lamp's agent")
    (request,) = calls(bridge, "think/slow")
    assert request["say"] is False  # the answer is the game's to say, not the lamp's
    assert len(request["task"].encode()) <= 3000 and "#" in request["task"] and "JSON" in request["task"]
    assert agent.says == [False]


def test_a_big_drawing_still_fits_the_agents_task():
    rng = random.Random(3)
    drawing = Drawing([[(rng.random(), rng.random()) for _ in range(30)] for _ in range(40)])
    task = AgentGuesser(width=40).task(drawing)
    assert len(task.encode()) <= 3000 and "more strokes" in task


def test_the_simulators_agent_is_asked_once(bridge):
    agent_answers(bridge, "Here is a stand-in plan, as no agent runs here. Tomorrow looks sunny.")
    guesser, said = AgentGuesser(timeout=10), []
    guessers = Guessers([guesser, ShapeGuesser()], log=said.append)
    assert guessers.guess(drawn("star")).by == "offline recognizer"
    assert guessers.guess(drawn("star")).by == "offline recognizer"
    assert len(calls(bridge, "think/slow")) == 1  # the stand-in says no agent will come
    assert "not asked again" in said[-1]


def test_a_lamp_that_would_say_the_answer_aloud_is_asked_once(bridge):
    from pai.testing import FakeAgent

    class Older(FakeAgent):  # a bridge from before `say`: refuses it, then says every answer
        def _start(self, request):
            if "say" in request:
                raise RuntimeError("expected {task: string}")
            return super()._start(request)

    agent_answers(bridge, '{"guess": "cup", "runner_up": null, "sure": true}', agent=Older)
    guesser = AgentGuesser(timeout=10)
    assert guesser.guess(drawn("cup")).best == "cup"
    with pytest.raises(GuessError, match="aloud"):
        guesser.guess(drawn("cup"))


def test_auto_asks_the_chat_model_then_the_agent_then_the_recognizer(bridge):
    think_fast_answers(bridge, STAND_IN)
    agent_answers(bridge, '{"guess": "house", "runner_up": "tent", "sure": false}')
    chosen = cli.guessers("auto", agent_timeout=10)
    assert chosen.names == ["the lamp's chat model", "the lamp's agent", "offline recognizer"]
    assert chosen.guess(drawn("house")) == Guess("house", "tent", False, "the lamp's agent")


# The page on the network, and a new drawing from it


def test_the_page_on_the_network_needs_its_key():
    pad = PadHands()
    viewer = Viewer(port=0, pad=pad, token="s3cret")
    try:
        base = f"http://127.0.0.1:{viewer.port}/"
        for path, data in (("", None), ("events", None), ("pad", b'{"x": 0.5, "y": 0.5, "down": true}'), ("new", b"")):
            for key in ("", "?t=wrong"):
                with pytest.raises(urllib.error.HTTPError) as refused:
                    urllib.request.urlopen(urllib.request.Request(base + path + key, data=data), timeout=5)
                assert refused.value.code == 403, path + key
        assert pad.take(0.2) == [] and not pad.fresh.is_set()
        page = urllib.request.urlopen(base + "?t=s3cret", timeout=5).read().decode()
        assert '"/pad" + key' in page and '"/events" + key' in page  # the page sends its key on
        post = urllib.request.Request(base + "pad?t=s3cret", data=b'{"x": 0.5, "y": 0.5, "down": true}')
        assert urllib.request.urlopen(post, timeout=5).status == 204
        assert len(pad.take(1.0)) == 1
        assert urllib.request.urlopen(urllib.request.Request(base + "new?t=s3cret", data=b""), timeout=5).status == 204
        assert pad.fresh.is_set()
    finally:
        viewer.close()


def test_a_page_on_the_network_always_has_a_key():
    with pytest.raises(ValueError):
        Viewer(port=0, lan=True)


def test_new_drawing_throws_the_ink_away_and_starts_again(bridge):
    pad, said = PadHands(), []
    game = Game(pad, Guessers([ShapeGuesser()], log=said.append), log=said.append)
    playing = threading.Thread(target=game.round)
    playing.start()
    time.sleep(0.3)
    for i in range(6):  # a line, then "New drawing"
        pad.pressed(0.2 + 0.1 * i, 0.2, down=True)
        time.sleep(0.05)
    pad.fresh.set()
    time.sleep(0.3)
    for i in range(9):  # and another
        pad.pressed(0.5, 0.2 + 0.07 * i, down=True)
        time.sleep(0.05)
    pad.pressed(0.5, 0.8, down=False)
    playing.join(15)
    game.close()
    assert "new drawing (from the page)" in said
    assert "drew: 1 stroke(s), 9 points" in said


def test_a_lamp_gone_ends_the_round_at_once(bridge):
    from airdoodle.game import LampGone

    game = Game(PadHands(), Guessers([ShapeGuesser()]), log=lambda _: None, alive=lambda: False)
    started = time.monotonic()
    with pytest.raises(LampGone):
        game.round()
    assert time.monotonic() - started < 1


def test_one_missed_joint_reading_keeps_the_last(monkeypatch):
    from airdoodle import game as game_module

    readings = iter([{"base_yaw": 0.2, "head_pitch": 0.1}, None, {"base_yaw": 0.3, "head_pitch": 0.1}])
    monkeypatch.setattr(game_module, "joints_now", lambda: next(readings))
    game = Game(PadHands(), Guessers([ShapeGuesser()]), log=lambda _: None)
    assert game._joints_now()["base_yaw"] == 0.2
    assert game._joints_now()["base_yaw"] == 0.2  # not None: no spike to the picture's middle
    assert game._joints_now()["base_yaw"] == 0.3


# The link as a QR code, and the game deployed on the lamp


def test_the_link_as_a_qr_code():
    from airdoodle import qr

    url = "http://lamp-0c89.local:8770/?t=Zk3pQ9xLm2aB"
    modules = qr.matrix(url)
    assert len(modules) == 29  # version 3
    # Read back right by zxing-cpp when it was made (all eight masks, versions 1 to 10 too).
    bits = "".join("1" if dark else "0" for row in modules for dark in row)
    assert hashlib.sha256(bits.encode()).hexdigest() == "d0e674bd5cad8c6f6e7881db8547461ccdfda0a2ba1e7fd6caa79d063b58c436"
    lines = qr.text_lines(url)
    assert len(lines) == (29 + 8 + 1) // 2 and {len(line) for line in lines} == {29 + 8}
    with pytest.raises(ValueError):
        qr.matrix("x" * 400)


def test_a_qr_code_reads_back_when_a_reader_is_installed():
    zxing = pytest.importorskip("zxingcpp")
    image_module = pytest.importorskip("PIL.Image")
    from airdoodle import qr

    for url in ("http://192.168.1.20:8770/?t=abc", "http://lamp-0c89.local:8770/?t=" + "k" * 40):
        modules = qr.matrix(url)
        side = (len(modules) + 8) * 6
        picture = image_module.new("L", (side, side), 255)
        for y, row in enumerate(modules):
            for x, dark in enumerate(row):
                if dark:
                    picture.paste(0, ((x + 4) * 6, (y + 4) * 6, (x + 5) * 6, (y + 5) * 6))
        assert zxing.read_barcodes(picture)[0].text == url


def test_deploy_puts_the_game_and_a_main_on_the_lamp(monkeypatch, tmp_path, capsys):
    sent = {}

    class Lamp:
        url = "ws://172.168.20.128:8765"
        closed = False

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def deploy(path, name=None, **_):
        sent["files"] = sorted(str(p.relative_to(path)) for p in Path(path).rglob("*") if p.is_file())
        sent["main"] = (Path(path) / "main.py").read_text()
        sent["name"] = name
        sent["bytes"] = sum(p.stat().st_size for p in Path(path).rglob("*") if p.is_file())
        return {"files": len(sent["files"]), "bytes": sent["bytes"], "started": {"state": "running", "pid": 7}}

    monkeypatch.setattr(cli.pai, "connect", lambda *a, **k: Lamp())
    monkeypatch.setattr(cli.pai, "deploy", deploy)
    assert main(["deploy", "--token", "k3y"]) == 0
    out = capsys.readouterr().out
    assert sent["name"] == "air-doodle"
    assert "main.py" in sent["files"] and "airdoodle/cli.py" in sent["files"] and "airdoodle/drawings/fish.json" in sent["files"]
    # The lamp library goes with it: a lamp's bridge may carry no `pai` for programs.
    assert "pai/__init__.py" in sent["files"] and any(f.startswith("websockets/") for f in sent["files"])
    assert not any("__pycache__" in f or f.endswith(".pyc") for f in sent["files"])
    assert sent["bytes"] <= 5 * 1024 * 1024
    assert "'--lan'" in sent["main"] and "'--token', 'k3y'" in sent["main"] and "'--wait', '0'" in sent["main"]
    assert "'--no-intro'" in sent["main"]  # a lamp restarting its program mustn't start talking on its own
    # A lamp gives its programs LAMP, not ROBOT: set before the lamp library is imported.
    main_py = sent["main"]
    assert main_py.index('os.environ.setdefault("ROBOT", os.environ.get("LAMP"') < main_py.index("from airdoodle")
    assert "http://172.168.20.128:8770/?t=k3y" in out and "█" in out


def test_deploy_to_the_simulator_keeps_the_page_on_this_computer(monkeypatch, capsys):
    sent = {}

    class Lamp:
        url = "ws://127.0.0.1:18765"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def deploy(path, name=None, **_):
        sent["main"] = (Path(path) / "main.py").read_text()
        return {"files": 2, "bytes": 1, "started": {"state": "running", "pid": 7}}

    monkeypatch.setattr(cli.pai, "connect", lambda *a, **k: Lamp())
    monkeypatch.setattr(cli.pai, "deploy", deploy)
    assert main(["deploy"]) == 0
    assert "'--lan'" not in sent["main"]


def test_the_deployed_game_imports_nothing_the_lamp_lacks():
    # On the lamp a program has Python's standard library and the lamp library only.
    import subprocess
    import sys

    probe = (
        "import sys; import pai; before = set(sys.modules); import airdoodle.cli, airdoodle.qr; "
        "extra = {m.split('.')[0] for m in set(sys.modules) - before}; "
        "print(sorted(m for m in extra if m not in sys.stdlib_module_names and m != 'airdoodle'))"
    )
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


def test_an_arrow_any_way_and_a_sun_with_many_rays():
    # Seen in review: a diagonal arrow was never known (its doodles turned by quarter turns only),
    # and a sun of a dozen rays was "can't tell" or a star.
    guesser = ShapeGuesser()

    def turned(strokes, degrees):
        a = math.radians(degrees)
        return [[(0.5 + (x - .5) * math.cos(a) - (y - .5) * math.sin(a), 0.5 + (x - .5) * math.sin(a) + (y - .5) * math.cos(a))
                 for x, y in s] for s in strokes]

    arrow = [[(0.12, 0.5), (0.88, 0.5)], [(0.66, 0.3), (0.88, 0.5), (0.66, 0.7)]]
    for degrees in (45, 135, -45, -135):
        assert guesser.guess(Drawing(turned(arrow, degrees))).best == "arrow", degrees
    rays = [[(0.5 + 0.23 * math.cos(a), 0.5 + 0.23 * math.sin(a)), (0.5 + 0.41 * math.cos(a), 0.5 + 0.41 * math.sin(a))]
            for a in (2 * math.pi * k / 12 + 0.2 for k in range(12))]
    disc = [(0.5 + 0.16 * math.cos(2 * math.pi * i / 32), 0.5 + 0.16 * math.sin(2 * math.pi * i / 32)) for i in range(33)]
    assert guesser.guess(Drawing([disc, *rays])).best == "sun"


def test_the_deployed_program_runs_on_the_lamps_python(tmp_path):
    # lamp-0c89 runs Python 3.11.2, with only the program's folder and the bridge's library on its
    # path, and LAMP set but not ROBOT. The staged folder must compile and start there.
    import os
    import shutil
    import subprocess

    uv = shutil.which("uv")
    found = subprocess.run([uv, "python", "find", "3.11"], capture_output=True, text=True) if uv else None
    if not found or found.returncode != 0:
        pytest.skip("no Python 3.11 here (uv python install 3.11)")
    python = found.stdout.strip()
    folder = tmp_path / "air-doodle"
    cli.stage(folder, ["--version"], "air-doodle")
    subprocess.run([python, "-m", "compileall", "-q", str(folder)], check=True)
    env = {k: v for k, v in os.environ.items() if k not in ("ROBOT", "PYTHONPATH")} | {"LAMP": "127.0.0.1:1"}
    run = subprocess.run([python, "-I", "-c", "import runpy, sys; sys.path.insert(0, '.'); runpy.run_path('main.py', run_name='__main__')"],
                         cwd=folder, env=env, capture_output=True, text=True)
    assert run.returncode == 0 and run.stdout.strip() == f"airdoodle {__version__}", run.stderr


# The lamp's camera: a frame an eighth of its size, and the hand found in it, on the lamp itself

SKIN = (224, 172, 140)  # in JPEG's YCbCr about (184, 103, 157): skin
FACE_BOX = (0.42, 0.12, 0.58, 0.45)


def _jpeg(image, **options) -> bytes:
    import io

    out = io.BytesIO()
    image.save(out, "JPEG", **({"quality": 85} | options))
    return out.getvalue()


def _scene(w=640, h=480, hand=None, face=True):
    """A desk scene: a blue-grey wall, a plant, a sheet of paper, a dark desk, a person in a blue
    shirt (a skin-coloured face) and, at `hand` (shares of the picture), a skin-coloured palm;
    with camera-like noise, so the JPEG's blocks have detail to skip."""
    image_module = pytest.importorskip("PIL.Image")
    from PIL import ImageChops, ImageDraw

    image = image_module.new("RGB", (w, h), (70, 90, 120))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, int(h * 0.82), w, h], fill=(60, 60, 60))
    draw.rectangle([int(w * 0.05), int(h * 0.1), int(w * 0.2), int(h * 0.5)], fill=(40, 120, 60))
    draw.rectangle([int(w * 0.8), int(h * 0.15), int(w * 0.95), int(h * 0.4)], fill=(230, 230, 225))
    if face:
        x0, y0, x1, y1 = FACE_BOX
        draw.rectangle([w * 0.33, h * 0.5, w * 0.67, h], fill=(40, 50, 140))
        draw.ellipse([w * x0, h * y0, w * x1, h * y1], fill=SKIN)
    if hand is not None:
        cx, cy = hand[0] * w, hand[1] * h
        r = 0.055 * w
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=SKIN)
        for k in range(4):  # fingers
            fx = cx - r * 0.75 + k * r * 0.5
            draw.rectangle([fx - r * 0.18, cy - 1.9 * r, fx + r * 0.18, cy - 0.5 * r], fill=SKIN)
    noise = image_module.effect_noise((w, h), 10).convert("RGB")
    return ImageChops.add(image, noise, scale=1.0, offset=-128)


def _block_means(image, step=8):
    """Each step x step block's mean of each YCbCr channel, by Pillow's full decode."""
    ycc = image.convert("YCbCr")
    w, h = ycc.size
    bands = [band.load() for band in ycc.split()]
    out = []
    for band in bands:
        out.append([sum(band[x, y] for y in range(by, by + step) for x in range(bx, bx + step)) / step ** 2
                    for by in range(0, h - h % step, step) for bx in range(0, w - w % step, step)])
    return out


def test_the_dc_picture_is_the_blocks_averages():
    # Against Pillow's whole decode: each 8 x 8 block's average brightness, and the colour's
    # average over the block it is kept for (16 x 16 at 4:2:0, 16 x 8 at 4:2:2, 8 x 8 at 4:4:4).
    from airdoodle import jpegdc

    image_module = pytest.importorskip("PIL.Image")
    import io

    scene = _scene(256, 192, hand=(0.7, 0.5))
    for subsampling, (cw, ch) in ((2, (16, 16)), (1, (16, 8)), (0, (8, 8))):
        data = _jpeg(scene, subsampling=subsampling)
        small = jpegdc.decode(data)
        assert (small.width, small.height, small.pixels) == (32, 24, (256, 192))
        decoded = image_module.open(io.BytesIO(data))
        y, _, _ = _block_means(decoded)
        assert max(abs(a - b) for a, b in zip(small.y, y)) <= 3
        assert sum(abs(a - b) for a, b in zip(small.y, y)) / len(y) < 1
        # The colour, at the blocks it is kept for: Pillow's smooths it as it fills the picture.
        ycc = decoded.convert("YCbCr")
        for band, ours in zip(ycc.split()[1:], (small.cb, small.cr)):
            pixels = band.load()
            for by in range(0, 192, ch):
                for bx in range(0, 256, cw):
                    mean = sum(pixels[x, yy] for yy in range(by, by + ch) for x in range(bx, bx + cw)) / (cw * ch)
                    assert abs(ours[(by // 8) * 32 + bx // 8] - mean) <= 12
    data = _jpeg(scene.convert("L"))
    grey = jpegdc.decode(data)
    assert set(grey.cb) == set(grey.cr) == {128}
    y, _, _ = _block_means(image_module.open(io.BytesIO(data)))
    assert max(abs(a - b) for a, b in zip(grey.y, y)) <= 3


def test_restart_markers_and_missing_huffman_tables_are_read():
    from airdoodle import jpegdc

    scene = _scene(320, 240, hand=(0.3, 0.6))
    plain = _jpeg(scene)
    expected = jpegdc.decode(plain)
    restarted = _jpeg(scene, restart_marker_rows=1)
    if b"\xff\xdd" not in restarted:
        pytest.skip("this Pillow writes no restart markers")
    got = jpegdc.decode(restarted)
    assert (got.y, got.cb, got.cr) == (expected.y, expected.cb, expected.cr)
    blocks = jpegdc.decode(_jpeg(scene, restart_marker_blocks=3))
    assert blocks.y == expected.y
    # A camera's motion-JPEG frame carries no Huffman tables: the standard's are used, as libjpeg does.
    out, i = bytearray(plain[:2]), 2
    while plain[i + 1] != 0xDA:
        length = plain[i + 2] << 8 | plain[i + 3]
        if plain[i + 1] != 0xC4:
            out += plain[i:i + 2 + length]
        i += 2 + length
    out += plain[i:]
    assert jpegdc.decode(bytes(out)).y == expected.y


def test_what_it_cant_read_is_said_never_a_wrong_picture():
    from airdoodle import jpegdc

    scene = _scene(160, 120, hand=(0.5, 0.5))
    with pytest.raises(jpegdc.JpegError, match="progressive"):
        jpegdc.decode(_jpeg(scene, progressive=True))
    good = _jpeg(scene)
    scan = good.index(b"\xff\xda")
    no_frame = good[:good.index(b"\xff\xc0")] + good[scan:]
    for broken in (b"", b"not a jpeg", good[:200], good[:len(good) // 2], good[:-300] + b"\xff\xd9", no_frame):
        with pytest.raises(jpegdc.JpegError):
            jpegdc.decode(broken)
    with pytest.raises(TypeError):
        jpegdc.decode("a string")
    # Flipped bytes in the coded data: a picture, or a JpegError; never another error.
    rng = random.Random(3)
    start = good.index(b"\xff\xda") + 14
    for _ in range(60):
        data = bytearray(good)
        for _ in range(rng.randint(1, 4)):
            data[rng.randrange(start, len(data) - 2)] = rng.randrange(256)
        try:
            small = jpegdc.decode(bytes(data))
        except jpegdc.JpegError:
            continue
        assert len(small.y) == len(small.cb) == small.width * small.height == 20 * 15


def _picture(w=80, h=60, patches=()):
    """A camhands Picture: a background that isn't skin, and patches (x0, y0, x1, y1 in cells,
    colour (Y, Cb, Cr))."""
    from airdoodle.camhands import Picture

    y, cb, cr = [110] * (w * h), [140] * (w * h), [120] * (w * h)
    for x0, y0, x1, y1, (Y, B, R) in patches:
        for row in range(y0, y1):
            for col in range(x0, x1):
                y[row * w + col], cb[row * w + col], cr[row * w + col] = Y, B, R
    return Picture(w, h, y, cb, cr)


SKIN_YCC = (184, 103, 157)


def test_the_hand_is_the_skin_outside_the_face():
    from airdoodle.camhands import HandFinder

    face = (34, 7, 46, 27, SKIN_YCC)  # the face: a bigger patch of skin
    hand = (60, 20, 68, 30, (170, 106, 153))
    found = HandFinder().find(_picture(patches=[face, hand]), 0.0, face=(34 / 80, 7 / 60, 46 / 80, 27 / 60))
    assert found is not None and abs(found.x - 64 / 80) < 0.04 and abs(found.y - 25 / 60) < 0.06
    assert HandFinder().find(_picture(), 0.0) is None  # no skin, no hand


def test_moving_skin_is_the_hand_and_skin_that_keeps_still_is_the_room():
    from airdoodle.camhands import HandFinder

    finder = HandFinder()
    box = (20, 10, 34, 30, SKIN_YCC)  # a skin-coloured box on a shelf: bigger than the hand
    assert finder.find(_picture(patches=[box, (60, 30, 66, 36, SKIN_YCC)]), 0.0).x < 0.5
    found = finder.find(_picture(patches=[box, (62, 31, 68, 37, SKIN_YCC)]), 0.25)
    assert found.x > 0.7 and found.moving > 0  # the hand moved: it wins
    finder = HandFinder(static_after=3)
    for t in range(6):
        found = finder.find(_picture(patches=[box]), float(t))
    assert found is None  # still for 3 s: the room
    assert finder.find(_picture(patches=[(22, 12, 36, 32, SKIN_YCC)]), 6.25) is not None  # it moved


def test_the_face_colour_tells_a_hand_from_a_skin_coloured_thing():
    from airdoodle.camhands import HandFinder

    face = (34, 7, 46, 27, SKIN_YCC)
    cardboard = (2, 30, 22, 50, (150, 120, 140))  # skin to the wide range, far from this face's colour
    hand = (60, 20, 67, 28, (176, 105, 155))
    picture = _picture(patches=[face, cardboard, hand])
    assert HandFinder().find(picture, 0.0).x < 0.3  # no face: the biggest skin-coloured patch
    finder = HandFinder()
    found = finder.find(picture, 0.0, face=(34 / 80, 7 / 60, 46 / 80, 27 / 60))
    assert found.x > 0.7 and finder.face_colour == (103, 157)


def test_the_hand_is_followed_as_it_moves():
    from airdoodle.camhands import HandFinder

    finder, xs = HandFinder(), []
    other = (2, 40, 14, 52, SKIN_YCC)  # a bigger patch, still
    for k in range(12):
        x = 40 + 2 * k
        found = finder.find(_picture(patches=[other, (x, 10, x + 7, 18, SKIN_YCC)]), 0.25 * k)
        xs.append(found.x)
    assert xs[0] < 0.2  # first, before anything moves, the biggest
    assert all(abs(x - (43.5 + 2 * k) / 80) < 0.03 for k, x in enumerate(xs) if k >= 2)


def _frames(path, hz=4.0, size=(640, 480)):
    """camera/jpeg messages of the scene with the hand at each point of `path` (None: no hand)."""
    messages = []
    for k, point in enumerate(path):
        data = _jpeg(_scene(*size, hand=point))
        messages.append((k / hz, {"timestamp": {"sec": 0, "nsec": 0}, "frame_id": "camera",
                                  "data": base64.b64encode(data).decode(), "format": "jpeg"}))
    return messages


def _circle(centre=(0.72, 0.55), radius=0.13, n=16):
    return [(centre[0] + radius * math.sin(2 * math.pi * i / n), centre[1] - radius * 4 / 3 * math.cos(2 * math.pi * i / n))
            for i in range(n + 1)]


def _play_frames(feed, messages, face=FACE_BOX):
    pen, gaze, told = Pen(), Gaze(), []
    for at, message in messages:
        feed.faces({"faces": [{"xmin": face[0], "ymin": face[1], "xmax": face[2], "ymax": face[3], "confidence": 0.9}]}, at=at)
        feed.frame(message, at=at)
        for when, hand in feed.take(0):
            told.append(hand)
            if hand is None:
                pen.lost(when)
            else:
                pen.hand(when, gaze.point(hand), hand.open)
    return pen, told


def test_a_hand_drawn_in_front_of_the_camera_is_guessed():
    # Raised into the picture from below (not drawn), held still (the pen is ready), a circle,
    # then held still: done, and the recognizer says ball.
    from airdoodle.camhands import CameraHands

    circle = _circle()
    path = [(0.72, 0.95), (0.72, 0.75), circle[0], *[circle[0]] * 4, *circle, *[circle[-1]] * 10]
    feed = CameraHands(report_every=0, no_frames_after=0)
    pen, told = _play_frames(feed, _frames(path))
    assert feed.frames == len(path) and None not in told
    assert told[0].open and told[1].open  # raised into the picture: the pen stays up
    drawing = pen.drawing()
    assert len(drawing.strokes) == 1 and len(drawing.points) >= 14
    assert drawing.bounds()[3] < 15  # degrees below the middle: the way up from the picture's bottom isn't drawn
    assert pen.done(len(path) / 4.0, feed.silent_means_gone)
    x0, y0, x1, y1 = drawing.bounds()
    assert abs((x1 - x0) / (y1 - y0) - 1) < 0.35  # round, as drawn
    assert ShapeGuesser().guess(drawing).best == "ball"


def test_strokes_come_out_as_the_person_sees_them_and_a_hand_gone_ends_the_drawing():
    from airdoodle.camhands import CameraHands

    # To the picture's right is to the person's left: the camera faces them.
    path = [(0.65, 0.5)] * 4 + [(0.65 + 0.03 * k, 0.5) for k in range(1, 8)] + [None] * 4
    feed = CameraHands(report_every=0, no_frames_after=0)
    pen, told = _play_frames(feed, _frames(path))
    stroke = pen.drawing().strokes[0]
    assert stroke[-1][0] < stroke[0][0] - 10  # degrees, to the person's left
    assert told.count(None) == 1  # gone, told once
    assert pen.done(len(path) / 4.0 + 1.0, feed.silent_means_gone)


def test_one_frame_without_the_hand_isnt_the_hand_gone():
    from airdoodle.camhands import CameraHands

    path = [(0.65, 0.5)] * 4 + [(0.65 + 0.03 * k, 0.5) for k in range(1, 5)] + [None] + [(0.8 + 0.03 * k, 0.5) for k in range(4)]
    feed = CameraHands(report_every=0, no_frames_after=0)
    pen, told = _play_frames(feed, _frames(path))
    assert None not in told and len(pen.drawing().strokes) == 1 and pen.down


def test_the_camera_feed_reads_the_lamps_topics(bridge):
    from airdoodle.camhands import CAMERA, FACES, CameraHands

    bridge.add_topic(CAMERA, "foxglove.CompressedImage", kind="event")
    bridge.add_topic(FACES, "lamp_msgs/Faces", kind="latest")
    said = []
    feed = CameraHands(log=said.append, report_every=0, no_frames_after=0.5)
    feed.start()
    try:
        bridge.wait_for(lambda: CAMERA in bridge.subscribed() and FACES in bridge.subscribed())
        bridge.emit(FACES, {"faces": [{"xmin": 0.42, "ymin": 0.12, "xmax": 0.58, "ymax": 0.45, "confidence": 0.9}]})
        time.sleep(0.8)
        assert any("no frame on camera/jpeg" in line for line in said)  # this lamp sends none yet
        for _, message in _frames([(0.7, 0.5)] * 3):
            bridge.emit(CAMERA, message)
            time.sleep(0.1)
        bridge.wait_for(lambda: feed.frames >= 1)
        assert feed.face(time.monotonic()) == (0.42, 0.12, 0.58, 0.45)
        hands = [hand for _, hand in feed.take(1)]
        assert hands and abs(hands[-1].x - 0.7) < 0.06 and hands[-1].open  # not held still yet: pen up
    finally:
        feed.close()


def test_a_round_with_the_lamps_camera(bridge):
    from airdoodle.camhands import CameraHands

    circle = _circle()
    path = [circle[0]] * 4 + circle + [circle[-1]] * 12
    messages = _frames(path)
    feed, said = CameraHands(report_every=0, no_frames_after=0), []
    game = Game(feed, Guessers([ShapeGuesser()], log=said.append), log=said.append)

    def camera():
        time.sleep(0.3)
        back = time.monotonic() - len(path) / 4.0 - 0.5  # as if it all happened just now
        for at, message in messages:
            feed.faces({"faces": [{"xmin": 0.42, "ymin": 0.12, "xmax": 0.58, "ymax": 0.45}]}, at=back + at)
            feed.frame(message, at=back + at)

    threading.Thread(target=camera, daemon=True).start()
    try:
        guess = game.round()
    finally:
        game.close()
    assert guess.best == "ball"
    assert "pen down: ring blue" in said
    game.intro()
    assert "Raise your hand" in calls(bridge, "voice/say")[-1]["text"]


def test_doctor_says_whether_the_lamp_sends_its_camera(bridge):
    from airdoodle.camhands import CAMERA

    assert "no frame in 0.3 s" in cli.camera_check(seconds=0.3)
    bridge.add_topic(CAMERA, "foxglove.CompressedImage", kind="event")
    messages = _frames([(0.7, 0.5)] * 2)
    stop = threading.Event()

    def send():
        while not stop.wait(0.1):
            bridge.emit(CAMERA, messages[0][1])

    threading.Thread(target=send, daemon=True).start()
    try:
        line = cli.camera_check(seconds=0.6)
    finally:
        stop.set()
    assert "frames/s, 640 x 480" in line and "read here in" in line


def test_deploy_with_the_camera_as_the_hand(monkeypatch, capsys):
    sent = {}

    class Lamp:
        url = "ws://172.168.20.128:8765"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def deploy(path, name=None, **_):
        sent["main"] = (Path(path) / "main.py").read_text()
        sent["files"] = sorted(str(p.relative_to(path)) for p in Path(path).rglob("*") if p.is_file())
        sent["bytes"] = sum(p.stat().st_size for p in Path(path).rglob("*") if p.is_file())
        return {"files": 2, "bytes": 1, "started": {"state": "running", "pid": 7}}

    monkeypatch.setattr(cli.pai, "connect", lambda *a, **k: Lamp())
    monkeypatch.setattr(cli.pai, "deploy", deploy)
    assert main(["deploy", "--hands", "camera", "--token", "k3y"]) == 0
    assert "'--hands', 'camera'" in sent["main"]
    assert "airdoodle/jpegdc.py" in sent["files"] and "airdoodle/camhands.py" in sent["files"]
    assert not any(f.endswith((".so", ".pyd", ".dylib")) for f in sent["files"])
    assert sent["bytes"] <= 5 * 1024 * 1024
    assert "the drawing, as it's made: http://172.168.20.128:8770/?t=k3y" in capsys.readouterr().out


def test_the_camera_hand_runs_on_the_lamps_python(tmp_path):
    # The staged program, on Python 3.11 -I as a lamp runs it: decode the simulator's test
    # picture and look for a hand in it, with the standard library only.
    import shutil
    import subprocess

    uv = shutil.which("uv")
    found = subprocess.run([uv, "python", "find", "3.11"], capture_output=True, text=True) if uv else None
    if not found or found.returncode != 0:
        pytest.skip("no Python 3.11 here (uv python install 3.11)")
    folder = tmp_path / "air-doodle"
    cli.stage(folder, ["--version"], "air-doodle")
    probe = ("import sys; sys.path.insert(0, '.'); import base64, pai; from pai.sim_senses import CARD; before = set(sys.modules); "
             "from airdoodle import jpegdc, camhands; small = jpegdc.decode(base64.b64decode(CARD)); "
             "found = camhands.HandFinder().find(camhands.shrink(small), 0.0); "
             "print(small.width, small.height, sorted(m for m in set(sys.modules) - before "
             "if m.split('.')[0] not in sys.stdlib_module_names and m.split('.')[0] != 'airdoodle'))")
    run = subprocess.run([found.stdout.strip(), "-I", "-c", probe], cwd=folder, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    assert run.stdout.split()[:2] == ["40", "30"] and run.stdout.strip().endswith("[]")
