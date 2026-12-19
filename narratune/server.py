"""Local web server. Listens on 127.0.0.1 only.

Three guards keep other web pages out: the Host header must be ours (stops DNS rebinding), any
Origin must be ours, and every /api call needs a random token that only our own page can read.
"""
from __future__ import annotations

import argparse
import hmac
import json
import re
import secrets
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import extract
from .emotion import MOODS
from .engines.base import ROOT
from .library import Library
from .synth import Synth

WEB = ROOT / "web"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/favicon.svg": ("favicon.svg", "image/svg+xml")}
CSP = "default-src 'self'; media-src 'self' blob:; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'"
MAX_JSON = 1024 * 1024


class App:
    def __init__(self, data: Path, engines: dict | None = None, classifier=None):
        self.library = Library(data)
        self.synth = Synth(self.library, engines, classifier)
        self.token = secrets.token_urlsafe(24)

    def state(self) -> dict:
        engines = [{"id": e.id, "name": e.name, "licence": e.licence, "emotionSupport": e.emotion_support,
                    "voices": e.voices()} for e in self.synth.engines.values() if e.available()]
        return {"items": self.library.data["items"], "dictionary": self.library.data["dictionary"],
                "engines": engines, "moods": MOODS, "jobs": list(self.synth.jobs.values())}


class Handler(BaseHTTPRequestHandler):
    server_version = "Narratune"
    protocol_version = "HTTP/1.1"
    app: App

    def log_message(self, *args) -> None:  # keep what you listen to out of the console
        pass

    def reply(self, status: int, body: bytes, content_type: str, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status: int = 200) -> None:
        self.reply(status, json.dumps(value).encode(), "application/json")

    def fail(self, status: int, message: str) -> None:
        self.close_connection = True  # the request body may not have been read
        self.json({"error": message}, status)

    def allowed(self) -> bool:
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host") not in hosts:
            return False
        return origin is None or origin in {f"http://{h}" for h in hosts}

    def authorised(self) -> bool:
        return hmac.compare_digest(self.headers.get("X-Narratune-Token", "").encode(), self.app.token.encode())

    def body(self, limit: int) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= limit:
            raise ValueError("That upload is too large.")
        return self.rfile.read(length)

    def do_GET(self) -> None:
        self.handle_request(self.get)

    def do_POST(self) -> None:
        self.handle_request(self.post)

    def handle_request(self, route) -> None:
        if not self.allowed():
            return self.fail(403, "Forbidden.")
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        if url.path.startswith("/api/") and not self.authorised():
            return self.fail(403, "Missing or wrong token. Reload the page.")
        try:
            route(url.path, query)
        except (ConnectionError, TimeoutError):
            pass  # the player moved on before the sentence was ready
        except KeyError as error:
            self.fail(404, str(error.args[0]))
        except (ValueError, TypeError) as error:
            self.fail(400, str(error))
        except Exception as error:
            print(f"error on {url.path}: {type(error).__name__}: {error}", file=sys.stderr)
            self.fail(500, f"{type(error).__name__}: {error}")

    def get(self, path: str, query: dict) -> None:
        app = self.app
        if path in STATIC:
            name, kind = STATIC[path]
            body = (WEB / name).read_bytes()
            if path == "/":
                body = body.replace(b"__TOKEN__", app.token.encode())
            self.reply(200, body, f"{kind}; charset=utf-8")
        elif path == "/api/state":
            self.json(app.state())
        elif path == "/api/item":
            self.json({**app.library.get(query["id"]), "sentences": app.library.sentences(query["id"])})
        elif path == "/api/audio":
            options = {**query, "emotions": query.get("emotions") == "1"}
            clip = app.synth.speak(query["item"], int(query["i"]), options)
            self.reply(200, clip["path"].read_bytes(), "audio/wav",
                       {"X-Mood": clip["mood"], "X-Intensity": str(clip["intensity"])})
        elif path == "/api/export-file":
            job = app.synth.jobs[query["id"]]
            if job["state"] != "done":
                raise ValueError("That export is not finished.")
            name = re.sub(r"[^\w \-]", "", job["title"])[:80].strip() or "narratune"
            self.reply(200, (app.synth.exports / f"{job['id']}.mp3").read_bytes(), "audio/mpeg",
                       {"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}.mp3"})
        else:
            self.fail(404, "Not found.")

    def post(self, path: str, query: dict) -> None:
        app, library = self.app, self.app.library
        if path == "/api/upload":
            filename = urllib.parse.unquote(self.headers.get("X-Filename", ""))
            filename = filename.replace("\\", "/").rsplit("/", 1)[-1][:200]
            document = extract.from_bytes(self.body(extract.MAX_BYTES), filename)
            return self.json(library.add(document, filename, Path(filename).suffix[1:].lower()))
        data = json.loads(self.body(MAX_JSON) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        if path == "/api/add":
            url = extract.check_url(str(data["url"]))
            return self.json(library.add(extract.from_url(url), url, "web"))
        if path == "/api/position":
            library.set_position(data["id"], data["sentence"], data["offset"])
        elif path == "/api/bookmark":
            return self.json({"bookmarks": library.toggle_bookmark(data["id"], data["sentence"])})
        elif path == "/api/order":
            library.reorder(data["ids"])
        elif path == "/api/remove":
            library.remove(data["ids"])
        elif path == "/api/dictionary":
            library.set_dictionary(dict(data["dictionary"]))
        elif path == "/api/export":
            return self.json({"job": app.synth.export(data["id"], data["options"])})
        elif path == "/api/cancel":
            app.synth.jobs[data["job"]]["state"] = "cancelled"
        else:
            return self.fail(404, "Not found.")
        self.json({"ok": True})


def make_server(app: App, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser(prog="narratune", description="Listen to web pages and files, locally.")
    parser.add_argument("--port", type=int, default=8170)
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    server = make_server(App(args.data), args.port)
    address = f"http://127.0.0.1:{args.port}/"
    print(f"Narratune is playing at {address}  (Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
