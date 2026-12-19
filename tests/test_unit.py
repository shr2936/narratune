"""Fast tests with a fake engine and classifier: no models needed."""
import http.client
import json
import threading

import numpy as np
import pytest
import soundfile as sf

from narratune import emotion, extract
from narratune.engines import Delivery, Engine
from narratune.server import App, make_server
from narratune.textproc import pronounce, split_sentences
from tests import fixtures


class Tone(Engine):
    id = "tone"
    name = "Tone"
    licence = "none"

    def __init__(self):
        self.spoken = []

    def available(self):
        return True

    def voices(self):
        return [{"id": "a", "name": "A"}]

    def load(self):
        pass

    def synth(self, text, voice, delivery):
        self.spoken.append((text, delivery))
        return np.full(2400, 0.1, np.float32)


class AlwaysSad:
    def score(self, sentences):
        rows = np.zeros((len(sentences), len(emotion.GROUPS)), np.float32)
        rows[:, list(emotion.GROUPS).index("sadness")] = 0.6
        return rows


# --- text and documents ------------------------------------------------------------------
def test_sentences_respect_abbreviations_and_quotes():
    got = split_sentences('Dr. Rao met J. K. Lee. "Are you sure?" she asked. Yes[3].')
    assert got == ["Dr. Rao met J. K. Lee.", '"Are you sure?" she asked.', "Yes."]


def test_long_sentences_are_split():
    parts = split_sentences("alpha beta gamma, " * 60)
    assert max(map(len, parts)) <= 261 and "".join(parts).count("alpha") == 60


def test_pronunciation_is_whole_word_and_case_insensitive():
    assert pronounce("SQL and sql, not MySQL.", {"sql": "sequel"}) == "sequel and sequel, not MySQL."


@pytest.mark.parametrize("name,data,title,needle", [
    ("notes.md", fixtures.MARKDOWN.encode(), "Harbour Notes", "small boat"),
    ("story.txt", fixtures.TEXT.encode(), "story", "happiest day"),
    ("page.html", fixtures.HTML.encode(), "The Lighthouse Keeper", "small boat"),
    ("log.docx", fixtures.docx_bytes(), "log", "small boat"),
    ("book.epub", fixtures.epub_bytes(), "Tiny Book", "happiest day"),
    ("paper.pdf", fixtures.pdf_bytes(), "paper", "happiest day"),
])
def test_every_format_extracts(name, data, title, needle):
    document = extract.from_bytes(data, name)
    text = " ".join(p for c in document["chapters"] for p in c["paragraphs"])
    assert needle in text and "Subscribe" not in text and "http://" not in text
    if name != "log.docx":  # python-docx fills in its own default core title
        assert document["title"] == title
    assert len(document["chapters"]) >= 2


@pytest.mark.parametrize("url", ["file:///c:/windows/win.ini", "ftp://host/x", "javascript:alert(1)", "data:text/html,x"])
def test_only_web_addresses_are_accepted(url):
    with pytest.raises(extract.ExtractError):
        extract.check_url(url)


def test_bare_domain_gets_https():
    assert extract.check_url("example.com/a") == "https://example.com/a"


def test_unsupported_and_empty_files_are_explained():
    with pytest.raises(extract.ExtractError, match="Unsupported"):
        extract.from_bytes(b"x", "run.exe")
    with pytest.raises(extract.ExtractError, match="No readable text"):
        extract.from_bytes(b"   ", "blank.txt")


# --- emotion -----------------------------------------------------------------------------
def test_context_smoothing_keeps_one_odd_sentence_from_flipping_the_mood():
    joy, anger = 0, list(emotion.GROUPS).index("anger")
    sentence = np.zeros((1, len(emotion.GROUPS)))
    sentence[0, anger] = 0.3
    paragraph = np.zeros((5, len(emotion.GROUPS)))
    paragraph[:, joy] = 0.9
    assert emotion.smooth(sentence, paragraph, paragraph.mean(axis=0))[0].mood == "joy"


def test_listener_switches_override_detection():
    auto = Delivery("sadness", 0.8)
    assert emotion.resolve(auto, False, "auto", 1) == Delivery()
    assert emotion.resolve(auto, True, "auto", 0.5) == Delivery("sadness", 0.4)
    assert emotion.resolve(auto, True, "joy", 1) == Delivery("joy", 0.7)
    assert emotion.resolve(auto, True, "neutral", 1) == Delivery()


# --- server ------------------------------------------------------------------------------
@pytest.fixture
def server(tmp_path):
    app = App(tmp_path, engines={"tone": Tone()}, classifier=AlwaysSad())
    httpd = make_server(app, 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    connection.request(method, path, body, headers or {})
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response.status, dict(response.headers), data


def test_outsiders_are_rejected(server):
    app, port = server
    auth = {"X-Narratune-Token": app.token}
    assert call(port, "GET", "/api/state", headers=auth)[0] == 200
    assert call(port, "GET", "/api/state")[0] == 403
    assert call(port, "GET", "/api/state", headers={**auth, "Host": "evil.example"})[0] == 403
    assert call(port, "POST", "/api/remove", b'{"ids":[]}', {**auth, "Origin": "http://evil.example"})[0] == 403
    assert call(port, "POST", "/api/add", b'{"url":"file:///etc/passwd"}', auth)[0] == 400
    assert call(port, "GET", "/api/item?id=../../x", headers=auth)[0] == 404
    status, _, page = call(port, "GET", "/")
    assert status == 200 and app.token.encode() in page


def test_add_listen_reorder_bookmark_export(server):
    app, port = server
    auth = {"X-Narratune-Token": app.token}

    def post(path, value):
        status, _, data = call(port, "POST", path, json.dumps(value).encode(), auth)
        assert status == 200, data
        return json.loads(data)

    ids = []
    for name in ("one.md", "two.txt"):
        body = (fixtures.MARKDOWN if name.endswith("md") else fixtures.TEXT).encode()
        status, _, data = call(port, "POST", "/api/upload", body, {**auth, "X-Filename": name})
        assert status == 200
        ids.append(json.loads(data)["id"])

    post("/api/dictionary", {"dictionary": {"lighthouse": "light house"}})
    status, headers, wav = call(port, "GET", f"/api/audio?item={ids[0]}&i=1&engine=tone&emotions=1", headers=auth)
    assert status == 200 and wav[:4] == b"RIFF" and headers["X-Mood"] == "sadness"
    assert "light house" in app.synth.engines["tone"].spoken[-1][0]
    status, headers, _ = call(port, "GET", f"/api/audio?item={ids[0]}&i=1&engine=tone&emotions=0", headers=auth)
    assert headers["X-Mood"] == "neutral"

    post("/api/order", {"ids": ids[::-1]})
    post("/api/position", {"id": ids[0], "sentence": 2, "offset": 1.5})
    assert post("/api/bookmark", {"id": ids[0], "sentence": 2})["bookmarks"] == [2]
    reloaded = App(app.library.folder, engines={}).library  # survives a restart
    assert [i["id"] for i in reloaded.data["items"]] == ids[::-1]
    assert reloaded.get(ids[0])["position"] == {"sentence": 2, "offset": 1.5}

    job = post("/api/export", {"id": ids[0], "options": {"engine": "tone"}})["job"]
    for _ in range(100):
        if app.synth.jobs[job]["state"] != "running":
            break
        threading.Event().wait(0.1)
    status, headers, mp3 = call(port, "GET", f"/api/export-file?id={job}", headers=auth)
    assert status == 200 and headers["Content-Type"] == "audio/mpeg" and len(mp3) > 1000
    assert sf.info(app.synth.exports / f"{job}.mp3").duration > 0.3
    post("/api/remove", {"ids": ids})
    assert app.library.data["items"] == []
