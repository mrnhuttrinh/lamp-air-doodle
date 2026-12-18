"""A page that shows the drawing as it's made, and what the lamp guessed.

With `--hands pad` the same page is the hand: press and drag on it to draw (pressed is a closed
hand, released an open one), for trying the game on `pai sim`, where there is no hand to see, or
on a phone. By default only on 127.0.0.1, this computer. With `lan` (opt-in) on every network
of the computer it runs on, so a phone on the same Wi-Fi can draw; then each request must carry
the page's key, a random `t=` in its link, and is refused without it. The page keeps nothing.
"""

from __future__ import annotations

import hmac
import json
import math
import socket
import socketserver
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .drawing import Point
from .hands import Feed, Gaze, HandTrack


class PadHands(Feed):
    """The viewer page as the hand: what's drawn on it, as the lamp's eyes would tell it."""

    name = "the drawing pad in the viewer"
    # The page tells a press only as the pointer moves, so a pause with the button held is
    # silence, not a hand gone; it tells a release, and `gone` when the page goes away.
    silent_means_gone = False

    def __init__(self, gaze: Gaze | None = None) -> None:
        super().__init__()
        self.gaze = gaze or Gaze()

    def pressed(self, x: float, y: float, down: bool) -> None:
        # The page is as the person sees it; the camera's picture is its mirror. The page is
        # square and the picture wider than tall, so the page sits in the middle of the picture,
        # as many degrees across as down: a circle drawn on it stays round.
        x, y = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
        self.put(HandTrack(0.5 - (x - 0.5) * self.gaze.down / self.gaze.across, y, open=not down))

    def on_page(self, point: Point) -> list[float]:
        """Where on the page a point of the drawing (as `gaze` places it) was pressed."""
        return [round(point[0] / self.gaze.down + 0.5, 4), round(point[1] / self.gaze.down + 0.5, 4)]

    def left(self) -> None:
        self.put(None)


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        # HTTPServer's own looks up this computer's name, which can hang for seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def lan_hosts() -> list[str]:
    """This computer's addresses as a phone on its network would reach it: its address on the
    way out, then its name on the network (`lamp-0c89.local`)."""
    hosts = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # no packet goes out: this only picks the way out
            address = probe.getsockname()[0]
        if address and not address.startswith("127."):
            hosts.append(address)
    except OSError:
        pass
    name = socket.gethostname()
    if name and name != "localhost":
        hosts.append(name if "." in name else f"{name}.local")
    return hosts or ["127.0.0.1"]


class Viewer:
    def __init__(
        self,
        port: int = 8770,
        pad: PadHands | None = None,
        *,
        lan: bool = False,
        token: str | None = None,
        fresh: threading.Event | None = None,
    ) -> None:
        if lan and not token:
            raise ValueError("a page on the network needs a key (token)")
        self.pad = pad
        self.token = token
        self.fresh = fresh if fresh is not None else (pad.fresh if pad is not None else None)
        self._state: dict[str, Any] = {"strokes": [], "pen": False, "status": "Starting…", "guess": None,
                                       "pad": pad is not None, "fresh": self.fresh is not None}
        self._version = 0
        self._changed = threading.Condition()
        viewer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # quiet
                pass

            def _route(self) -> str | None:
                """The path asked for, or None (and a 403 sent) without the page's key."""
                url = urllib.parse.urlsplit(self.path)
                if viewer.token is not None:
                    given = (urllib.parse.parse_qs(url.query).get("t") or [""])[0]
                    if not hmac.compare_digest(given.encode(), viewer.token.encode()):
                        body = b"Air Doodle: open the page with its whole link, key and all, as airdoodle printed it.\n"
                        self.send_response(403)
                        self.send_header("Content-Type", "text/plain; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return None
                return url.path

            def do_GET(self) -> None:
                path = self._route()
                if path is None:
                    return
                if path == "/":
                    body = PAGE.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif path == "/events":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    viewer._stream(self.wfile)
                else:
                    self.send_error(404)

            def do_POST(self) -> None:
                path = self._route()
                if path is None:
                    return
                if path == "/new" and viewer.fresh is not None:
                    viewer.fresh.set()
                    self.send_response(204)
                    self.end_headers()
                    return
                if path != "/pad" or viewer.pad is None:
                    self.send_error(404)
                    return
                try:
                    data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0")) or 0) or b"{}")
                    if not isinstance(data, dict):
                        raise TypeError("not an object")
                    if data.get("gone"):
                        viewer.pad.left()
                    else:
                        x, y = float(data["x"]), float(data["y"])
                        if not (math.isfinite(x) and math.isfinite(y)):  # json takes NaN; a drawing can't
                            raise ValueError("not a place on the page")
                        viewer.pad.pressed(x, y, bool(data["down"]))
                except (ValueError, KeyError, TypeError):
                    self.send_error(400)
                    return
                self.send_response(204)
                self.end_headers()

        self.server = _Server(("0.0.0.0" if lan else "127.0.0.1", port), Handler)
        self.port = self.server.server_address[1]
        key = f"?t={token}" if token else ""
        self.url = f"http://127.0.0.1:{self.port}/{key}"
        # Where a phone opens it: this computer's network addresses (lan), else this computer.
        self.urls = [f"http://{host}:{self.port}/{key}" for host in lan_hosts()] if lan else [self.url]
        threading.Thread(target=self.server.serve_forever, name="viewer", daemon=True).start()

    def show(self, **changes: Any) -> None:
        with self._changed:
            self._state.update(changes)
            self._version += 1
            self._changed.notify_all()

    def _stream(self, out: Any) -> None:
        seen = -1
        try:
            while True:
                with self._changed:
                    self._changed.wait_for(lambda last=seen: self._version != last, timeout=15)
                    seen, state = self._version, json.dumps(self._state)
                out.write(f"data: {state}\n\n".encode())
                out.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Air Doodle</title>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<style>
  :root { color-scheme: dark; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; background: #101418;
         font: 18px/1.4 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; color: #e9eef2;
         overscroll-behavior: none; -webkit-user-select: none; user-select: none; -webkit-touch-callout: none; }
  header { display: flex; align-items: center; justify-content: space-between; margin: 0 0 12px; }
  button { font: inherit; font-size: 16px; font-weight: 650; color: #e9eef2; background: #26313c; border: 0;
           border-radius: 999px; padding: 8px 16px; touch-action: manipulation; }
  button:active { background: #34424f; }
  main { width: min(92vw, 620px); }
  h1 { font-size: 22px; font-weight: 700; margin: 0; letter-spacing: .2px; }
  h1 span { color: #7fb4ff; }
  canvas { width: 100%; aspect-ratio: 1; display: block; border-radius: 18px; background: #f6f3ec;
           touch-action: none; box-shadow: 0 0 0 4px #1e2730; transition: box-shadow .2s; }
  canvas.down { box-shadow: 0 0 0 4px #4d8dff, 0 0 32px #4d8dff66; }
  #status { margin-top: 14px; font-size: 22px; font-weight: 650; min-height: 31px; }
  #hint { margin-top: 6px; color: #8d99a6; font-size: 15px; }
</style></head>
<body><main>
  <header><h1>Air <span>Doodle</span></h1><button id="new" hidden>New drawing</button></header>
  <canvas id="c" width="1200" height="1200"></canvas>
  <div id="status">Starting…</div>
  <div id="hint"></div>
</main>
<script>
const canvas = document.getElementById("c"), ink = canvas.getContext("2d");
const status = document.getElementById("status"), hint = document.getElementById("hint");
const key = location.search;  // the page's key, on the network: every request carries it
let pad = false;
function draw(strokes) {
  ink.clearRect(0, 0, canvas.width, canvas.height);
  const points = strokes.flat();
  if (!points.length) return;
  const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
  let x0 = Math.min(...xs), y0 = Math.min(...ys), side = Math.max(Math.max(...xs) - x0, Math.max(...ys) - y0) || 1;
  let dx = (side - (Math.max(...xs) - x0)) / 2, dy = (side - (Math.max(...ys) - y0)) / 2, margin = canvas.width * 0.1;
  if (pad) { x0 = 0; y0 = 0; side = 1; dx = 0; dy = 0; margin = 0; }  // the pad draws where you press
  const span = canvas.width - 2 * margin;
  ink.lineWidth = 16; ink.lineCap = "round"; ink.lineJoin = "round"; ink.strokeStyle = "#1d2733"; ink.fillStyle = "#1d2733";
  for (const s of strokes) {
    const at = p => [margin + (p[0] - x0 + dx) / side * span, margin + (p[1] - y0 + dy) / side * span];
    ink.beginPath();
    if (s.length === 1) { const [x, y] = at(s[0]); ink.arc(x, y, 9, 0, 7); ink.fill(); continue; }
    s.forEach((p, i) => { const [x, y] = at(p); i ? ink.lineTo(x, y) : ink.moveTo(x, y); });
    ink.stroke();
  }
}
new EventSource("/events" + key).onmessage = e => {
  const state = JSON.parse(e.data);
  pad = state.pad;
  document.getElementById("new").hidden = !state.fresh;
  hint.textContent = state.hint || (pad ? "Press and drag to draw, as a closed hand would. Let go and wait to hear the guess. New drawing starts over."
                                       : "Close your hand to draw in the air; open it and hold still when you're done.");
  canvas.classList.toggle("down", state.pen);
  status.textContent = state.status;
  draw(state.pad_strokes || state.strokes);
};
let last = 0, posted = Promise.resolve();
function send(e, down, force) {
  if (!pad) return;
  const now = performance.now();
  if (!force && now - last < 60) return;
  last = now;
  const r = canvas.getBoundingClientRect();
  const body = JSON.stringify({x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height, down});
  // One at a time: sent together, a release could reach the game before the press it follows.
  posted = posted.then(() => fetch("/pad" + key, {method: "POST", body})).catch(() => {});
}
let pressed = false;
function gone() { if (pad && pressed) navigator.sendBeacon("/pad" + key, JSON.stringify({gone: true})); pressed = false; }
document.getElementById("new").addEventListener("click", () => {
  pressed = false;
  posted = posted.then(() => fetch("/new" + key, {method: "POST"})).catch(() => {});
});
canvas.addEventListener("pointerdown", e => { pressed = true; canvas.setPointerCapture(e.pointerId); send(e, true, true); });
canvas.addEventListener("pointermove", e => { if (pressed) send(e, true, false); });
canvas.addEventListener("pointerup", e => { pressed = false; send(e, false, true); });
canvas.addEventListener("pointercancel", gone);  // the hand left the picture
window.addEventListener("pagehide", gone);
</script>
</body></html>
"""
