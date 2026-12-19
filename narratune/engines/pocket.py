"""Kyutai Pocket TTS, int8 ONNX (weights CC BY 4.0). Conditions on a voice clip, so it can act."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import references
from ._pocket_onnx import PocketTTSOnnx
from .base import MODELS, THREADS, Delivery, Engine

DIR = MODELS / "pocket"
BUNDLE = DIR / "pocket-tts-onnx" / "onnx"
EMBEDDINGS = DIR / "pocket-tts-without-voice-cloning" / "languages" / "english_2026-04" / "embeddings"
VOICES = ["alba", "anna", "charles", "george", "jane", "marius", "michael", "vera"]


class _LocalPocket(PocketTTSOnnx):
    """Same model, but voice states come from disk, never from the network."""

    def _make_session_options(self):
        options = super()._make_session_options()
        options.intra_op_num_threads = min(2, THREADS)  # measured: 4 threads is ~50% slower here
        return options

    def _load_audio(self, path):
        # Ten seconds is plenty of reference; the full clips cost gigabytes of RAM to encode.
        return super()._load_audio(path)[..., : 10 * self.sample_rate]

    def encode_voice(self, audio_path):
        # Encoding a clip is slow and memory hungry, so do it once per machine.
        source = Path(audio_path)
        cached = DIR / "clip-cache" / f"{source.parent.name}_{source.stem}.npy"
        if not cached.exists():
            cached.parent.mkdir(exist_ok=True)
            np.save(cached, super().encode_voice(audio_path))
        return np.load(cached)

    def _hf_model_state(self, filename: str):
        return self._import_model_state_file(EMBEDDINGS / filename.rsplit("/", 1)[1])


class Pocket(Engine):
    id = "pocket"
    name = "Pocket TTS"
    licence = "CC BY 4.0 (actor clips: CC BY-NC 4.0)"
    emotion_support = ("Real vocal change with the two Actor voices: each mood uses an acted recording as the "
                       "voice prompt. How strongly it carries over varies. Other voices: pauses only.")

    def available(self) -> bool:
        return (BUNDLE / "english_2026-04" / "flow_lm_main_int8.onnx").exists() and EMBEDDINGS.exists()

    def voices(self) -> list[dict]:
        return references.voices() + [{"id": v, "name": v.title()} for v in VOICES
                                      if (EMBEDDINGS / f"{v}.safetensors").exists()]

    def load(self) -> None:
        self._model = _LocalPocket(models_dir=str(BUNDLE), precision="int8", device="cpu", temperature=0.6)
        self._model.predefined_voices = tuple(VOICES)
        self._states: dict[str, dict] = {}

    def _state(self, voice: str, delivery: Delivery) -> str:
        """Key of the voice state to use; encodes an actor clip the first time it is needed."""
        if voice not in references.ACTORS:
            return voice
        path = str(references.clip(voice, delivery))
        if path not in self._model._voice_state_cache:
            self._model._voice_state_cache[path] = self._model.prepare_voice_state(path)
        return path

    def synth(self, text: str, voice: str, delivery: Delivery) -> np.ndarray:
        np.random.seed(abs(hash(text)) % (2**32))
        return np.asarray(self._model.generate(text, voice=self._state(voice, delivery)), dtype=np.float32)
