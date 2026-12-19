"""One worker thread that turns sentences into cached WAV files.

Models are not thread safe and this machine has no cores to spare, so everything is queued.
What the listener is waiting for always jumps ahead of background rendering.
"""
from __future__ import annotations

import hashlib
import itertools
import queue
import secrets
import threading
from concurrent.futures import Future
from pathlib import Path

import numpy as np
import soundfile as sf

from . import emotion, prosody
from .engines import ENGINES, Delivery
from .engines.base import pacing
from .library import Library
from .textproc import pronounce

PLAY, BACKGROUND = 0, 10
CACHE_LIMIT = 600 * 1024 * 1024


class Synth:
    def __init__(self, library: Library, engines: dict | None = None, classifier=None):
        self.library = library
        self.engines = engines or {k: cls() for k, cls in ENGINES.items()}
        self.cache = library.folder / "cache"
        self.exports = library.folder / "exports"
        self.cache.mkdir(exist_ok=True)
        self.exports.mkdir(exist_ok=True)
        self.jobs: dict[str, dict] = {}
        self._classifier = classifier
        self._loaded = None
        self._scores: dict[tuple, np.ndarray] = {}
        self._priors: dict[str, np.ndarray] = {}
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._order = itertools.count()
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        while True:
            _, _, future, function = self._queue.get()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(function())
            except BaseException as error:  # hand every failure back to the caller
                future.set_exception(error)

    def submit(self, priority: int, function) -> Future:
        future: Future = Future()
        self._queue.put((priority, next(self._order), future, function))
        return future

    # --- emotion -------------------------------------------------------------------------
    def _score(self, item_id: str, sentences: list[dict], indexes: list[int]) -> np.ndarray:
        missing = [i for i in indexes if (item_id, i) not in self._scores]
        if missing:
            for i, row in zip(missing, self._classifier.score([sentences[i]["t"] for i in missing])):
                self._scores[item_id, i] = row
        return np.array([self._scores[item_id, i] for i in indexes])

    def _detect(self, item_id: str, sentences: list[dict], i: int) -> Delivery:
        if self._classifier is None:
            if not emotion.Classifier.available():
                return Delivery()
            self._classifier = emotion.Classifier()
        if item_id not in self._priors:  # document mood from an even sample of up to 40 sentences
            step = max(1, len(sentences) // 40)
            self._priors[item_id] = self._score(item_id, sentences, list(range(0, len(sentences), step))[:40]).mean(axis=0)
        low, high = i, i + 1
        while low > 0 and i - low < 6 and sentences[low - 1]["p"] == sentences[i]["p"]:
            low -= 1
        while high < len(sentences) and high - i < 6 and sentences[high]["p"] == sentences[i]["p"]:
            high += 1
        paragraph = self._score(item_id, sentences, list(range(low, high)))
        return emotion.smooth(paragraph[i - low:i - low + 1], paragraph, self._priors[item_id])[0]

    # --- speech --------------------------------------------------------------------------
    def engine(self, engine_id: str):
        engine = self.engines.get(engine_id)
        if engine is None or not engine.available():
            raise ValueError("That engine is not installed. Run setup, or see the README.")
        return engine

    def render(self, item_id: str, i: int, options: dict) -> dict:
        """Runs on the worker thread. options: engine, voice, emotions, mood, strength."""
        engine = self.engine(options.get("engine", "supertonic"))
        voices = [v["id"] for v in engine.voices()]
        voice = options.get("voice") if options.get("voice") in voices else voices[0]
        sentences = self.library.sentences(item_id)
        if not 0 <= i < len(sentences):
            raise ValueError("No such sentence.")
        enabled = bool(options.get("emotions"))
        override = options.get("mood", "auto")
        # One passage gets one delivery, taken from its longest sentence, so the tone does not jump.
        span = prosody.passage(sentences, i)
        lead = max(span, key=lambda n: len(sentences[n]["t"]))
        auto = self._detect(item_id, sentences, lead) if enabled and override == "auto" else Delivery()
        delivery = emotion.resolve(auto, enabled, override, float(options.get("strength", 1.0)))
        texts = [pronounce(sentences[n]["t"], self.library.data["dictionary"]) for n in span]
        paragraph_end = span.stop == len(sentences) or sentences[span.stop]["p"] != sentences[i]["p"]
        base = prosody.PARAGRAPH_PAUSE if paragraph_end else prosody.SENTENCE_PAUSE
        pause = max(0.15, base + pacing(delivery)[1])
        key = hashlib.sha256("\x1f".join(
            ["v2", engine.id, voice, delivery.mood, str(delivery.intensity), f"{pause:.2f}", *texts]).encode()).hexdigest()
        paths = [self.cache / f"{key[:32]}-{n}.wav" for n in range(len(texts))]
        path = paths[i - span.start]
        if not path.exists():
            if self._loaded is not engine:
                if self._loaded is not None:
                    self._loaded.unload()  # one speech model in memory at a time (8 GB laptops)
                    self._loaded = None
                engine.load()
                self._loaded = engine
            audio = prosody.trim(engine.synth(" ".join(texts), voice, delivery), engine.sample_rate)
            audio = np.concatenate([audio, np.zeros(int(pause * engine.sample_rate), np.float32)])
            for target, piece in zip(paths, prosody.split(audio, engine.sample_rate, texts)):
                temp = target.with_suffix(".part")
                sf.write(temp, np.clip(piece, -1, 1), engine.sample_rate, format="WAV", subtype="PCM_16")
                temp.replace(target)
            self._trim_cache(keep=path)
        return {"path": path, "mood": delivery.mood, "intensity": delivery.intensity,
                "duration": sf.info(path).duration}

    def _trim_cache(self, keep: Path) -> None:
        files = sorted(self.cache.glob("*.wav"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        for path in files:
            if total <= CACHE_LIMIT:
                break
            if path != keep:
                total -= path.stat().st_size
                path.unlink(missing_ok=True)

    def speak(self, item_id: str, i: int, options: dict) -> dict:
        return self.submit(PLAY, lambda: self.render(item_id, i, options)).result(timeout=900)

    # --- export / render ahead -----------------------------------------------------------
    def export(self, item_id: str, options: dict) -> str:
        item = self.library.get(item_id)
        self.engine(options.get("engine", "supertonic"))
        job_id = secrets.token_hex(6)
        job = self.jobs[job_id] = {"id": job_id, "item": item_id, "title": item["title"], "done": 0,
                                   "total": item["count"], "state": "running", "error": ""}
        threading.Thread(target=self._export, args=(job, options), daemon=True).start()
        return job_id

    def _export(self, job: dict, options: dict) -> None:
        target = self.exports / f"{job['id']}.mp3"
        output = None
        try:
            for i in range(job["total"]):
                if job["state"] == "cancelled":
                    break
                # One sentence per queue entry, so playback can cut in between any two.
                clip = self.submit(BACKGROUND, lambda i=i: self.render(job["item"], i, options)).result()
                audio, rate = sf.read(clip["path"], dtype="float32")
                if output is None:
                    output = sf.SoundFile(target, "w", samplerate=rate, channels=1, format="MP3")
                output.write(audio)
                job["done"] = i + 1
            if job["state"] == "running":
                job["state"] = "done"
        except Exception as error:
            job["state"], job["error"] = "failed", str(error)
        finally:
            if output is not None:
                output.close()
            if job["state"] != "done":
                target.unlink(missing_ok=True)
