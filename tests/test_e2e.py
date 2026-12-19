"""Real browser, real models: add a page and files, then check that speech is synthesized and played.

Skipped when the models are not downloaded. Set NARRATUNE_SHOTS=1 to refresh docs/ screenshots.
"""
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from narratune.engines import ENGINES
from narratune.server import App, make_server
from tests import fixtures

sync_api = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.skipif(not ENGINES["supertonic"]().available(), reason="models not downloaded")
APP_PORT, PAGE_PORT = 8171, 8172
DOCS = Path(__file__).resolve().parents[1] / "docs"


class Article(BaseHTTPRequestHandler):
    def do_GET(self):
        body = fixtures.HTML.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# What the page is actually playing: the <audio> elements are not in the DOM, so record them.
SPY = """const Real = Audio; window.players = [];
window.Audio = function () { const a = new Real(); window.players.push(a); return a; };"""
NOW = "() => { const a = players.find(p => !p.paused); return a ? [a.currentTime, a.duration, a.playbackRate] : null }"


def until(page, expression, timeout=240):
    """wait_for_function needs eval, which our Content-Security-Policy (rightly) forbids."""
    deadline = time.monotonic() + timeout
    while not page.evaluate(expression):
        assert time.monotonic() < deadline, f"timed out waiting for {expression}"
        page.wait_for_timeout(100)


def shot(page, name):
    if os.environ.get("NARRATUNE_SHOTS"):
        DOCS.mkdir(exist_ok=True)
        page.screenshot(path=DOCS / name)


def test_add_listen_and_control(tmp_path):
    app = App(tmp_path)
    server = serve(make_server(app, APP_PORT))
    site = serve(ThreadingHTTPServer(("127.0.0.1", PAGE_PORT), Article))
    try:
        with sync_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors, foreign = [], []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: r.url.startswith(("http://127.0.0.1:", "blob:", "data:")) or foreign.append(r.url))
            page.add_init_script(SPY)
            page.goto(f"http://127.0.0.1:{APP_PORT}/")
            expect = sync_api.expect
            expect.set_options(timeout=240_000)

            # a web page and two files
            page.fill("#url", f"http://127.0.0.1:{PAGE_PORT}/article")
            page.press("#url", "Enter")
            expect(page.locator("#playlist li")).to_have_count(1)
            page.set_input_files("#files", [
                {"name": "harbour.md", "mimeType": "text/markdown", "buffer": fixtures.MARKDOWN.encode()},
                {"name": "tiny.epub", "mimeType": "application/epub+zip", "buffer": fixtures.epub_bytes()}])
            expect(page.locator("#playlist li")).to_have_count(3)
            expect(page.locator("#title")).to_have_text("The Lighthouse Keeper")
            expect(page.locator("#text .s")).not_to_have_count(0)
            assert "Subscribe" not in page.inner_text("#text")

            # synthesize and really play
            page.click("#play")
            until(page, "() => players.some(p => !p.paused && p.currentTime > 0.4)")
            _, duration, rate = page.evaluate(NOW)
            assert duration > 0.8 and rate == 1
            shot(page, "screenshot.png")

            # it moves on to the next sentence by itself, and the highlight follows
            expect(page.locator("#text .s.current")).to_have_attribute("data-i", "1")
            until(page, "() => players.some(p => !p.paused && p.currentTime > 0.2)")

            # speed (pitch preserved), pause, click-to-jump, keyboard
            page.select_option("#rate", "1.5")
            assert page.evaluate("() => players.every(p => p.playbackRate === 1.5 && p.preservesPitch)")
            page.click("#play")
            assert page.evaluate(NOW) is None
            page.locator("#text .s").nth(3).click()
            expect(page.locator("#text .s.current")).to_have_attribute("data-i", "3")
            until(page, "() => players.some(p => !p.paused && p.currentTime > 0.2)")
            page.locator("body").press("Shift+ArrowLeft")
            expect(page.locator("#text .s.current")).to_have_attribute("data-i", "2")
            page.locator("body").press("b")
            expect(page.locator("#text .s.marked")).to_have_count(1)
            page.locator("body").press("l")
            assert page.get_attribute("#loop", "aria-label") == "Loop: all"

            # playlist: next item, reorder, resume after reload
            page.click("#next")
            expect(page.locator("#title")).to_have_text("Harbour Notes")
            page.locator("#text .s").nth(2).click()
            until(page, "() => players.some(p => !p.paused && p.currentTime > 0.2)")
            page.click("#play")
            page.hover("#playlist li.selected")
            page.click('[aria-label="Move up: Harbour Notes"]')
            page.wait_for_timeout(600)
            page.reload()
            expect(page.locator("#title")).to_have_text("Harbour Notes")
            expect(page.locator("#playlist li").first).to_contain_text("Harbour Notes")
            expect(page.locator("#text .s.current")).to_have_attribute("data-i", "2")

            # export to MP3
            page.click("#export")
            expect(page.locator("#jobs")).to_contain_text("Save MP3")
            with page.expect_download() as download:
                page.click("text=Save MP3")
            saved = tmp_path / "out.mp3"
            download.value.save_as(saved)
            assert saved.stat().st_size > 10_000

            page.set_viewport_size({"width": 390, "height": 780})
            expect(page.locator("#play")).to_be_in_viewport()
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
            shot(page, "screenshot-phone.png")
            assert not errors, errors
            assert not foreign, f"the page talked to: {foreign}"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        site.shutdown()
        site.server_close()
