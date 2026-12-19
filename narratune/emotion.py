"""Which mood should each sentence be read in?

A GoEmotions classifier scores every sentence; the scores are then blended with the sentence's
paragraph and the document as a whole, so one stray word does not flip the delivery.
"""
from __future__ import annotations

import json

import numpy as np

from .engines.base import MODELS, Delivery, session

DIR = MODELS / "emotion" / "roberta-base-go_emotions-onnx"
# GoEmotions' 28 labels folded into the moods a narrator can plausibly perform.
GROUPS = {
    "joy": ["joy", "amusement"], "excitement": ["excitement", "pride"],
    "warmth": ["love", "caring", "gratitude", "admiration", "approval", "optimism"],
    "calm": ["relief"], "curiosity": ["curiosity", "confusion"],
    "sadness": ["sadness", "grief", "disappointment", "remorse", "embarrassment"],
    "fear": ["fear", "nervousness"], "anger": ["anger", "annoyance", "disgust", "disapproval"],
    "surprise": ["surprise", "realization"], "seriousness": [],
}
MOODS = ["neutral", *GROUPS]
WEIGHTS = (0.65, 0.22, 0.13)  # sentence, paragraph, document
THRESHOLD = 0.2


class Classifier:
    def __init__(self):
        from tokenizers import Tokenizer
        self.tokenizer = Tokenizer.from_file(str(DIR / "tokenizer.json"))
        self.tokenizer.no_padding()  # the file pads to 128, which drowns the signal
        self.tokenizer.enable_truncation(128)
        self.model = session(DIR / "onnx" / "model_quantized.onnx")
        labels = json.loads((DIR / "config.json").read_text())["id2label"]
        index = {name: int(i) for i, name in labels.items()}
        self.columns = [[index[label] for label in group] for group in GROUPS.values()]

    def score(self, sentences: list[str]) -> np.ndarray:
        """(n, len(GROUPS)) matrix of mood scores in 0..1."""
        rows = []
        for text in sentences:  # one at a time: padding costs more than batching saves on this CPU
            ids = np.array([self.tokenizer.encode(text).ids], np.int64)
            logits = self.model.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0]
            probs = 1 / (1 + np.exp(-logits))
            rows.append([max((probs[c] for c in cols), default=0.0) for cols in self.columns])
        return np.array(rows, np.float32)

    @staticmethod
    def available() -> bool:
        return (DIR / "onnx" / "model_quantized.onnx").exists()


def smooth(sentence: np.ndarray, paragraph: np.ndarray, document: np.ndarray) -> list[Delivery]:
    """Blend each sentence's scores with its paragraph mean and the document mean."""
    ws, wp, wd = WEIGHTS
    blended = ws * sentence + wp * paragraph.mean(axis=0) + wd * document
    out = []
    for row in blended:
        best = int(row.argmax())
        if row[best] < THRESHOLD:
            out.append(Delivery("neutral", 0.0))
        else:
            out.append(Delivery(list(GROUPS)[best], round(float(min(1.0, row[best] * 1.4)), 2)))
    return out


def resolve(auto: Delivery, enabled: bool, override: str, strength: float) -> Delivery:
    """Apply the listener's switches. strength is 0..2, with 1 meaning 'as detected'."""
    if not enabled:
        return Delivery()
    mood, intensity = (auto.mood, auto.intensity) if override == "auto" else (override, 0.7)
    if mood not in MOODS or mood == "neutral":
        return Delivery()
    return Delivery(mood, round(min(1.0, intensity * max(0.0, min(2.0, strength))), 1))
