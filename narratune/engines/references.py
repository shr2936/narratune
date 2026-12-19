"""Acted emotional reference clips for voice-conditioned engines.

The EARS dataset has the same speaker performing many emotions. A voice-conditioned model copies the
delivery of its reference, so switching the clip per mood changes *how* the line is said while the
speaker stays the same. Licence of the clips: CC BY-NC 4.0 (personal, non-commercial use).
"""
from pathlib import Path

from .base import MODELS, Delivery

FOLDER = MODELS / "emotion-voices" / "tts-voices" / "ears"
ACTORS = {"actor_f": ("p003", "Actor, female (emotional)"), "actor_m": ("p031", "Actor, male (emotional)")}
CLIP_FOR_MOOD = {
    "neutral": "neutral", "joy": "amusement", "excitement": "amazement", "warmth": "contentment",
    "calm": "serenity", "curiosity": "interest", "sadness": "sadness", "fear": "fear", "anger": "anger",
    "surprise": "amazement", "seriousness": "disappointment",
}
# Below this intensity the neutral clip is used; there is no continuous dial on a reference clip.
THRESHOLD = 0.35


def available() -> bool:
    return (FOLDER / "p003" / "emo_neutral_freeform_enhanced.wav").exists()


def voices() -> list[dict]:
    return [{"id": k, "name": v[1]} for k, v in ACTORS.items()] if available() else []


def clip(voice: str, delivery: Delivery) -> Path:
    emotion = CLIP_FOR_MOOD.get(delivery.mood, "neutral") if delivery.intensity >= THRESHOLD else "neutral"
    return FOLDER / ACTORS[voice][0] / f"emo_{emotion}_freeform_enhanced.wav"
