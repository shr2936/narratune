"""Chatterbox Nano, community ONNX conversion (MIT). The expressive "render ahead" engine.

Adapted from the reference runner in huggingface.co/owensong/chatterbox-nano-ONNX (MIT).
"""
from __future__ import annotations

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from tokenizers import Tokenizer

from . import references
from .base import MODELS, Delivery, Engine, session

DIR = MODELS / "chatterbox" / "chatterbox-nano-ONNX"
START, STOP, SILENCE = 6561, 6562, 4299
MAX_TOKENS = 600  # 25 speech tokens per second, so this caps one sentence at 24 s


class Chatterbox(Engine):
    id = "chatterbox"
    name = "Chatterbox Nano"
    licence = "MIT (actor clips: CC BY-NC 4.0)"
    emotion_support = ("Real vocal change: copies the delivery of an acted recording for each mood, "
                       "and can chuckle. Slow: renders ahead of playback.")

    def available(self) -> bool:
        return (DIR / "onnx" / "language_model_q4f16.onnx").exists() and references.available()

    def voices(self) -> list[dict]:
        return references.voices()

    def load(self) -> None:
        onnx = DIR / "onnx"
        self._embed = session(onnx / "embed_tokens_fp16.onnx")
        self._speech = session(onnx / "speech_encoder_q4f16.onnx")
        self._lm = session(onnx / "language_model_q4f16.onnx")
        self._decoder = session(onnx / "conditional_decoder_q4.onnx")
        self._tokenizer = Tokenizer.from_file(str(DIR / "tokenizer.json"))
        self._conds: dict[str, list[np.ndarray]] = {}
        self._rng = np.random.default_rng(1337)

    def _condition(self, voice: str, delivery: Delivery) -> list[np.ndarray]:
        path = references.clip(voice, delivery)
        if str(path) not in self._conds:
            audio, sr = sf.read(path, dtype="float32", always_2d=True)
            audio = audio.mean(axis=1)
            if sr != self.sample_rate:
                audio = resample_poly(audio, self.sample_rate, sr).astype(np.float32)
            audio = audio[: 10 * self.sample_rate]
            self._conds[str(path)] = self._speech.run(None, {"audio_values": audio[None, :]})
        return self._conds[str(path)]

    def synth(self, text: str, voice: str, delivery: Delivery) -> np.ndarray:
        text = text.replace("[", "(").replace("]", ")")  # document text must not inject tags
        if delivery.mood == "joy" and delivery.intensity >= 0.6:
            text = f"[chuckle] {text}"
        features, prompt_tokens, speaker_emb, speaker_features = self._condition(voice, delivery)
        ids = np.array([self._tokenizer.encode(text).ids], np.int64)
        generated = [START]
        cache = {}
        for node in self._lm.get_inputs():
            if node.name.startswith("past_key_values."):
                dtype = np.float16 if node.type == "tensor(float16)" else np.float32
                cache[node.name] = np.zeros((1, node.shape[1], 0, node.shape[3]), dtype)
        names = list(cache)
        mask = position = None
        for step in range(MAX_TOKENS):
            embeds = self._embed.run(None, {"input_ids": ids})[0]
            if step == 0:
                embeds = np.concatenate((features, embeds), axis=1)
                mask = np.ones((1, embeds.shape[1]), np.int64)
                position = np.arange(embeds.shape[1], dtype=np.int64)[None, :]
            out = self._lm.run(None, {"inputs_embeds": embeds, "attention_mask": mask,
                                      "position_ids": position, **cache})
            token = self._sample(out[0][0, -1, :], generated)
            generated.append(token)
            if token == STOP:
                break
            ids = np.array([[token]], np.int64)
            mask = np.concatenate((mask, np.ones((1, 1), np.int64)), axis=1)
            position = position[:, -1:] + 1
            cache = dict(zip(names, out[1:]))
        speech = generated[1:-1] if generated[-1] == STOP else generated[1:]
        tokens = np.concatenate((prompt_tokens, np.array([speech + [SILENCE] * 3], np.int64)), axis=1)
        wave = self._decoder.run(None, {"speech_tokens": tokens, "speaker_embeddings": speaker_emb,
                                        "speaker_features": speaker_features})[0]
        return wave.squeeze().astype(np.float32)

    def _sample(self, logits: np.ndarray, seen: list[int], temperature=0.8, top_p=0.95, penalty=1.2) -> int:
        logits = logits.astype(np.float64)
        used = np.unique(seen)
        logits[used] = np.where(logits[used] < 0, logits[used] * penalty, logits[used] / penalty)
        logits /= temperature
        order = np.argsort(logits)[::-1][:1000]
        probs = np.exp(logits[order] - logits[order[0]])
        probs /= probs.sum()
        probs[np.cumsum(probs) - probs >= top_p] = 0
        return int(self._rng.choice(order, p=probs / probs.sum()))
