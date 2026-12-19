"""The contract every speech engine implements, so the rest of the app never cares which one is active."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "models"
# Physical cores, not logical: hyper-threads slow these small autoregressive models down.
THREADS = int(os.environ.get("NARRATUNE_THREADS", "0")) or max(1, (os.cpu_count() or 4) // 2)


@dataclass(frozen=True)
class Delivery:
    """How one sentence should be spoken. Each engine uses only what it truly supports."""
    mood: str = "neutral"      # one of emotion.MOODS
    intensity: float = 0.0     # 0 = flat reading, 1 = strongest

    @property
    def active(self) -> bool:
        return self.mood != "neutral" and self.intensity > 0.05


# speed, extra pause after the sentence (seconds) at full intensity
PACING = {
    "neutral": (1.00, 0.00), "joy": (1.08, -0.05), "excitement": (1.12, -0.08),
    "warmth": (0.95, 0.10), "calm": (0.92, 0.15), "curiosity": (1.02, 0.05),
    "sadness": (0.84, 0.40), "fear": (1.08, 0.10), "anger": (1.06, -0.03),
    "surprise": (1.07, 0.05), "seriousness": (0.91, 0.20),
}


def pacing(delivery: Delivery) -> tuple[float, float]:
    """Speed factor and extra pause for a mood, scaled by intensity."""
    speed, pause = PACING.get(delivery.mood, (1.0, 0.0))
    return 1.0 + (speed - 1.0) * delivery.intensity * 0.5, pause * delivery.intensity * 0.5


class Engine:
    id = ""
    name = ""
    licence = ""
    # What "play with emotions" really does on this engine. Shown verbatim in the UI.
    emotion_support = "Pacing only: speed and pauses. The voice itself does not change."
    sample_rate = 24_000

    def available(self) -> bool:
        """True when the model files are on disk."""
        raise NotImplementedError

    def voices(self) -> list[dict]:
        raise NotImplementedError

    def load(self) -> None:
        raise NotImplementedError

    def synth(self, text: str, voice: str, delivery: Delivery) -> np.ndarray:
        """Return mono float32 audio at self.sample_rate for one sentence."""
        raise NotImplementedError

    def unload(self) -> None:
        for key, value in list(vars(self).items()):
            if key.startswith("_"):
                delattr(self, key)

    def default_voice(self) -> str:
        return self.voices()[0]["id"]


def session(path: Path, threads: int = THREADS) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    opts.log_severity_level = 3
    return ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])
