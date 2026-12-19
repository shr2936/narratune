"""Kokoro-82M (Apache-2.0). Natural and dependable, but it has no emotion control at all."""
from __future__ import annotations

import os

import numpy as np

from .base import MODELS, Delivery, Engine, pacing, session

VOICES = {
    "af_heart": "Heart (US, female)", "af_bella": "Bella (US, female)", "af_nicole": "Nicole (US, soft female)",
    "af_sarah": "Sarah (US, female)", "am_michael": "Michael (US, male)", "am_fenrir": "Fenrir (US, male)",
    "am_puck": "Puck (US, male)", "bf_emma": "Emma (UK, female)", "bf_isabella": "Isabella (UK, female)",
    "bm_george": "George (UK, male)", "bm_fable": "Fable (UK, male)",
}


class Kokoro(Engine):
    id = "kokoro"
    name = "Kokoro 82M"
    licence = "Apache-2.0"
    # fp32 by default: on x86 CPUs without VNNI the int8 file is smaller but not faster.
    weights = os.environ.get("NARRATUNE_KOKORO_WEIGHTS", "kokoro-v1.0.onnx")

    def available(self) -> bool:
        return (MODELS / "kokoro" / self.weights).exists() and (MODELS / "kokoro" / "voices-v1.0.bin").exists()

    def voices(self) -> list[dict]:
        return [{"id": k, "name": v} for k, v in VOICES.items()]

    def load(self) -> None:
        from kokoro_onnx import Kokoro as Model
        folder = MODELS / "kokoro"
        self._model = Model.from_session(session(folder / self.weights), str(folder / "voices-v1.0.bin"))

    def synth(self, text: str, voice: str, delivery: Delivery) -> np.ndarray:
        speed, _ = pacing(delivery)
        lang = "en-gb" if voice.startswith("b") else "en-us"
        audio, self.sample_rate = self._model.create(text, voice=voice, speed=speed, lang=lang)
        return np.asarray(audio, dtype=np.float32)
