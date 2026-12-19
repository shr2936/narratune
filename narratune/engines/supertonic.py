"""Supertonic 3 (weights: OpenRAIL-M; inference code adapted from Supertone's MIT sample).

Very fast on CPU. Its <laugh>/<breath>/<sigh> tags are not used: they sounded out of place in narration of articles.
"""
from __future__ import annotations

import json
import os
import re
from unicodedata import normalize

import numpy as np

from .base import MODELS, Delivery, Engine, pacing, session

DIR = MODELS / "supertonic" / "supertonic-3"
# Flow-matching steps: more is slightly cleaner but slower. 8 left too little headroom on a 4-core laptop.
STEPS = int(os.environ.get("NARRATUNE_STEPS", "6"))


class Supertonic(Engine):
    id = "supertonic"
    name = "Supertonic 3"
    licence = "OpenRAIL-M (use restrictions)"
    emotion_support = "Pacing only: gentle changes of speed and pauses."
    sample_rate = 44_100

    def available(self) -> bool:
        return (DIR / "onnx" / "vector_estimator.onnx").exists()

    def voices(self) -> list[dict]:
        return [{"id": f"{g}{i}", "name": f"{'Female' if g == 'F' else 'Male'} {i}"}
                for g in "FM" for i in range(1, 6)]

    def load(self) -> None:
        onnx = DIR / "onnx"
        cfg = json.loads((onnx / "tts.json").read_text())
        self.sample_rate = cfg["ae"]["sample_rate"]
        self._chunk = cfg["ae"]["base_chunk_size"] * cfg["ttl"]["chunk_compress_factor"]
        self._latent = cfg["ttl"]["latent_dim"] * cfg["ttl"]["chunk_compress_factor"]
        self._indexer = json.loads((onnx / "unicode_indexer.json").read_text())
        self._duration, self._encoder, self._estimator, self._vocoder = (
            session(onnx / f"{n}.onnx")
            for n in ("duration_predictor", "text_encoder", "vector_estimator", "vocoder"))
        self._styles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._rng = np.random.default_rng(7)

    def _style(self, voice: str) -> tuple[np.ndarray, np.ndarray]:
        if voice not in self._styles:
            data = json.loads((DIR / "voice_styles" / f"{voice}.json").read_text())
            self._styles[voice] = tuple(
                np.array(data[k]["data"], np.float32).reshape(1, *data[k]["dims"][1:])
                for k in ("style_ttl", "style_dp"))
        return self._styles[voice]

    def _encode(self, text: str) -> np.ndarray:
        text = normalize("NFKD", text).translate(str.maketrans("“”‘’—–_[]|/#", "\"\"''--      "))
        text = re.sub(r"\s+", " ", text).strip()
        if not re.search(r"[.!?;:,'\")\]}>…]$", text):
            text += "."
        text = f"<en>{text}</en>"
        ids = [self._indexer[ord(c)] if ord(c) < len(self._indexer) else -1 for c in text]
        return np.array([[i for i in ids if i >= 0]], np.int64)

    def synth(self, text: str, voice: str, delivery: Delivery) -> np.ndarray:
        speed, _ = pacing(delivery)
        text = text.replace("<", " ").replace(">", " ")  # document text must not inject tags
        ttl, dp = self._style(voice)
        ids = self._encode(text)
        mask = np.ones((1, 1, ids.shape[1]), np.float32)
        duration = self._duration.run(None, {"text_ids": ids, "style_dp": dp, "text_mask": mask})[0]
        duration = duration / (1.05 * speed)
        emb = self._encoder.run(None, {"text_ids": ids, "style_ttl": ttl, "text_mask": mask})[0]
        samples = int(duration[0] * self.sample_rate)
        length = -(-samples // self._chunk)
        latent = self._rng.standard_normal((1, self._latent, length)).astype(np.float32)
        latent_mask = np.ones((1, 1, length), np.float32)
        for step in range(STEPS):
            latent = self._estimator.run(None, {
                "noisy_latent": latent, "text_emb": emb, "style_ttl": ttl, "text_mask": mask,
                "latent_mask": latent_mask, "current_step": np.array([step], np.float32),
                "total_step": np.array([STEPS], np.float32)})[0]
        audio = self._vocoder.run(None, {"latent": latent})[0]
        return audio[0, :samples].astype(np.float32)
