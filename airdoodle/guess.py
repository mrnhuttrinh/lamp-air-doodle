"""Who guesses what the drawing is: the lamp's own chat model or its agent, the offline
recognizer, or Claude."""

from __future__ import annotations

import base64
import json
import re
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

import pai

from .drawing import Drawing
from .shapes import Recognizer

# The offline recognizer's bars, from its distances (tests/test_airdoodle.py holds them to it): a
# shaky copy of a doodle it knows comes within 1.6, random scribbles stay past 1.5 and mostly
# past 2.2.
CANT_TELL = 1.9
UNSURE_DISTANCE = 1.3
UNSURE_MARGIN = 0.25  # the runner-up within 25% of the best


@dataclass(frozen=True)
class Guess:
    best: str | None  # None: it can't tell
    runner_up: str | None = None
    sure: bool = True
    by: str = ""

    def line(self) -> str:
        if not self.best:
            return "Hmm. I can't tell what that is. Draw it bigger and slower, and try again!"
        if self.sure or not self.runner_up:
            return f"I think it's {_a(self.best)}!"
        return f"I think it's {_a(self.best)}... or maybe {_a(self.runner_up)}?"


class GuessError(Exception):
    """This guesser has no answer; the next one tries."""


class Guesser(Protocol):
    name: str

    def guess(self, drawing: Drawing) -> Guess: ...


class ShapeGuesser:
    """Offline, no key: the doodles in shapes.py, and only those."""

    name = "offline recognizer"

    def __init__(self, recognizer: Recognizer | None = None) -> None:
        self.recognizer = recognizer or Recognizer()

    def guess(self, drawing: Drawing) -> Guess:
        matches = self.recognizer.matches(drawing)
        best, second = matches[0], matches[1]
        if best.distance > CANT_TELL:
            return Guess(None, by=self.name)
        margin = (second.distance - best.distance) / max(best.distance, 1e-9)
        sure = best.distance <= UNSURE_DISTANCE and margin >= UNSURE_MARGIN
        return Guess(best.name, second.name, sure, by=self.name)


_GAME = "You play a drawing game. Someone drew a simple doodle in the air with their hand, and a camera followed it. "
_ANSWER = (
    "Guess the everyday object it shows. "
    'Answer with JSON only, no other words: {"guess": "<noun>", "runner_up": "<noun>", "sure": true|false}. '
    'Each noun is singular, one to three plain words, like "fish" or "coffee cup". If it is only scribbles, '
    'answer {"guess": null, "runner_up": null, "sure": false}.'
)
SYSTEM = (
    _GAME + "You get the doodle as a grid of characters, '#' for the line and '.' for empty space, "
    "top row first, plus a note on each stroke. " + _ANSWER
)
SYSTEM_PICTURE = _GAME + "You get the doodle as a picture, black lines on white. " + _ANSWER


class LampGuesser:
    """The lamp's own chat model (think/fast), which needs no key of yours. It reads text only,
    so the drawing goes as a grid of characters and a line about each stroke."""

    name = "the lamp's chat model"

    def __init__(self, width: int = 28, timeout: float = 15.0) -> None:
        self.width = width
        self.timeout = timeout
        self._none_here: str | None = None  # a simulator's stand-in: no model will come this run

    def prompt(self, drawing: Drawing) -> str:
        return f"The doodle:\n{drawing.ascii(self.width)}\n\n{drawing.summary()}\n\nWhat is it?"

    def guess(self, drawing: Drawing) -> Guess:
        if self._none_here:
            raise GuessError(self._none_here)
        try:
            text = pai.think_fast(self.prompt(drawing), SYSTEM, persona=False, timeout=self.timeout)
        except pai.LampError as error:
            raise GuessError(f"think/fast: {error}") from error
        if "stand-in answer" in text:  # the simulator answers this way: it runs no model
            self._none_here = "think/fast has no model here (a stand-in answer); not asked again"
            raise GuessError(f"think/fast has no model here: {text.strip()!r}")
        return parse(text, by=self.name)


TASK_MOST = 3000  # think/slow takes a task of at most 3,000 bytes
AGENT_TASK = (
    "A quick drawing game; answer at once, without tools, searches or files. "
    "Someone drew a simple doodle for me, your lamp, and I need one guess of what it shows. "
    "Below it is as a grid of characters, '#' for the line and '.' for empty space, top row first, "
    "then a note on each stroke. Reply with one line of JSON and nothing else: "
    '{"guess": "<noun>", "runner_up": "<noun>", "sure": true|false}. Each noun is a singular everyday '
    'object, one to three plain words, like "fish" or "coffee cup". If it is only scribbles, reply '
    '{"guess": null, "runner_up": null, "sure": false}.'
)


class AgentGuesser:
    """The lamp's agent (think/slow, OpenClaw or Hermes on the lamp): slower than its chat model,
    a few seconds to a minute, but there on a lamp whose think/fast is off. It also reads text
    only, so it gets the same grid. Its answer is asked to stay unsaid (`say` false); a lamp from
    before that says every answer aloud, so once it would, it isn't asked again."""

    name = "the lamp's agent"

    def __init__(self, width: int = 28, timeout: float = 60.0) -> None:
        self.width = width
        self.timeout = timeout
        self._none_here: str | None = None

    def task(self, drawing: Drawing) -> str:
        summary = drawing.summary().splitlines()
        if len(summary) > 13:  # a dozen strokes say enough
            summary = [*summary[:13], f"(and {len(summary) - 13} more strokes)"]
        width = self.width
        while True:
            text = f"{AGENT_TASK}\n\nThe doodle:\n{drawing.ascii(width)}\n\n" + "\n".join(summary)
            if len(text.encode()) <= TASK_MOST or width <= 12:
                return text[:TASK_MOST]
            width -= 2

    def guess(self, drawing: Drawing) -> Guess:
        if self._none_here:
            raise GuessError(self._none_here)
        with warnings.catch_warnings(record=True) as warned:
            warnings.simplefilter("always", pai.LampWarning)
            try:
                answer = pai.think_slow(self.task(drawing), timeout=self.timeout, say=False)
            except pai.LampError as error:
                raise GuessError(f"think/slow: {error}") from error
        if any(issubclass(w.category, pai.LampWarning) for w in warned):
            # This lamp says each answer aloud (a build from before `say`): not asked again.
            self._none_here = "this lamp says its agent's answers aloud; not asked again"
        text = str(answer or "")
        if not text.strip():
            raise GuessError("think/slow finished without an answer")
        if "stand-in" in text and "no agent runs here" in text:  # pai sim's own plan
            self._none_here = "think/slow has no agent here (a stand-in answer); not asked again"
            raise GuessError("think/slow has no agent here: a stand-in answer")
        return parse(text, by=self.name)


NO_CREDENTIALS = "Claude: no working credentials (run `ant auth login`, or set ANTHROPIC_API_KEY)"


class ClaudeGuesser:
    """Claude looking at the drawing as a picture: the most it can guess, but it needs your own
    Anthropic credentials (ANTHROPIC_API_KEY, or `ant auth login`) and is billed to you."""

    name = "Claude"

    def __init__(self, model: str = "claude-opus-5-5", client: object | None = None) -> None:
        self.model = model
        self._client = client

    def client(self) -> object:
        if self._client is None:
            try:
                import anthropic
            except ImportError as error:
                raise GuessError("the anthropic package isn't installed: pip install 'lamp-air-doodle[claude]'") from error
            try:
                self._client = anthropic.Anthropic()
            except anthropic.AnthropicError as error:
                raise GuessError(f"Claude: {error}") from error
        return self._client

    def guess(self, drawing: Drawing) -> Guess:
        client = self.client()
        import anthropic

        picture = base64.standard_b64encode(drawing.png()).decode()
        schema = {
            "type": "object",
            "properties": {
                "guess": {"type": ["string", "null"]},
                "runner_up": {"type": ["string", "null"]},
                "sure": {"type": "boolean"},
            },
            "required": ["guess", "runner_up", "sure"],
            "additionalProperties": False,
        }
        try:
            response = client.beta.messages.create(
                model=self.model,
                max_tokens=2048,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
                system=SYSTEM_PICTURE,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": picture}},
                        {"type": "text", "text": "What is it?"},
                    ],
                }],
            )
        except anthropic.AuthenticationError as error:
            raise GuessError(NO_CREDENTIALS) from error
        except anthropic.RateLimitError as error:
            raise GuessError("Claude: rate limited") from error
        except anthropic.APIStatusError as error:
            raise GuessError(f"Claude: {error.status_code} {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise GuessError("Claude: can't reach the API") from error
        except anthropic.AnthropicError as error:
            raise GuessError(f"Claude: {error}") from error
        except TypeError as error:  # the SDK's word when it finds no key, token or sign-in at all
            if "authentication" not in str(error):
                raise
            raise GuessError(NO_CREDENTIALS) from error
        if response.stop_reason == "refusal":
            raise GuessError("Claude declined")
        text = next((block.text for block in response.content if block.type == "text"), "")
        return parse(text, by=self.name)


class Guessers:
    """Each in turn until one answers; the offline recognizer last, so there is always a guess."""

    def __init__(self, guessers: Sequence[Guesser], log: Callable[[str], None] = print) -> None:
        self.guessers = list(guessers)
        self.log = log
        self.asking: Callable[[str], None] = lambda name: None  # told before each one is asked

    @property
    def names(self) -> list[str]:
        return [g.name for g in self.guessers]

    def guess(self, drawing: Drawing) -> Guess:
        for guesser in self.guessers:
            self.asking(guesser.name)
            try:
                return guesser.guess(drawing)
            except GuessError as why:
                self.log(f"guess: {guesser.name} has none ({why}); next")
        return Guess(None, by="nobody")


def parse(text: str, by: str) -> Guess:
    """A model's answer, taken defensively: JSON if there is any, else one short line."""
    found = re.search(r"\{.*\}", text, re.S)
    if found:
        try:
            data = json.loads(found.group(0))
        except json.JSONDecodeError as error:
            raise GuessError(f"an answer that isn't JSON: {text[:80]!r}") from error
        if not isinstance(data, dict) or "guess" not in data:
            raise GuessError(f"an answer without a guess: {text[:80]!r}")
        best, second = _noun(data.get("guess")), _noun(data.get("runner_up"))
        if data.get("guess") not in (None, "", "null") and best is None:
            raise GuessError(f"a guess that isn't a short noun: {data.get('guess')!r}")
        sure = data.get("sure") is True and best is not None
        return Guess(best, second if second != best else None, sure, by=by)
    line = text.strip().splitlines()[0] if text.strip() else ""
    best = _noun(line)
    if best is None:
        raise GuessError(f"an answer that isn't a short noun: {text[:80]!r}")
    return Guess(best, None, True, by=by)


def _noun(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    words = re.sub(r"[^a-z\s-]", "", value.lower()).split()
    while words and words[0] in ("a", "an", "the", "it", "its", "is"):
        words = words[1:]
    if not words or len(words) > 3 or sum(len(w) for w in words) > 30 or words[0] in ("null", "none", "unknown"):
        return None
    return " ".join(words)


def _a(noun: str) -> str:
    return f"{'an' if noun[0] in 'aeiou' else 'a'} {noun}"
