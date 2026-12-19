"""Making joined speech sound like reading rather than a list of separate lines.

Sentences synthesized one at a time restart their intonation and carry their own leading and trailing
silence. So neighbouring sentences are synthesized as one passage (as long-form TTS research recommends),
the silence is trimmed to deliberate pauses, and the audio is cut back into sentences at the quiet points
so that highlighting and click-to-jump keep working.
"""
from __future__ import annotations

import numpy as np

CHUNK_CHARS = 220          # longer passages flow better but make the first one slower to start
SENTENCE_PAUSE = 0.30      # seconds of silence between passages inside a paragraph
PARAGRAPH_PAUSE = 0.65
EDGE = 0.04                # silence kept at the trimmed edges
_FRAME = 0.01


def passage(sentences: list[dict], i: int) -> range:
    """The sentences that are spoken together with sentence i: same paragraph, up to CHUNK_CHARS."""
    start = i
    while start > 0 and sentences[start - 1]["p"] == sentences[i]["p"]:
        start -= 1
    size = 0
    for end in range(start, len(sentences)):  # pack greedily from the paragraph start, so it is stable
        if sentences[end]["p"] != sentences[i]["p"]:
            break
        length = len(sentences[end]["t"])
        if size and size + length > CHUNK_CHARS:
            if end > i:
                return range(start, end)
            start, size = end, 0
        size += length
    else:
        end = len(sentences)
    return range(start, end)


def _loudness(audio: np.ndarray, rate: int) -> np.ndarray:
    frame = max(1, int(rate * _FRAME))
    padded = np.pad(audio, (0, -len(audio) % frame))
    return np.sqrt((padded.reshape(-1, frame) ** 2).mean(axis=1))


def trim(audio: np.ndarray, rate: int) -> np.ndarray:
    """Cut leading and trailing silence, keeping a few milliseconds so words are not clipped."""
    loud = _loudness(audio, rate)
    if not len(loud) or loud.max() <= 0:
        return audio
    voiced = np.flatnonzero(loud > max(0.004, loud.max() * 0.02))
    frame, edge = int(rate * _FRAME), int(rate * EDGE)
    return audio[max(0, voiced[0] * frame - edge): (voiced[-1] + 1) * frame + edge]


def split(audio: np.ndarray, rate: int, texts: list[str]) -> list[np.ndarray]:
    """Cut a passage into its sentences.

    Each cut is expected near the sentence's share of the characters; it is moved to the middle of the
    closest real pause, or failing that to the quietest moment nearby.
    """
    if len(texts) == 1:
        return [audio]
    loud = _loudness(audio, rate)
    quiet = loud < max(0.004, loud.max() * 0.05)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], quiet.astype(np.int8), [0]])))
    pauses = [(a, b) for a, b in edges.reshape(-1, 2) if b - a >= 8]  # at least 80 ms
    lengths = np.cumsum([len(t) for t in texts])
    cuts = [0]
    for share in lengths[:-1] / lengths[-1]:
        target = int(share * len(loud))
        near = [(a, b) for a, b in pauses if abs((a + b) // 2 - target) <= 200 and (a + b) // 2 > cuts[-1]]
        if near:
            # Prefer long pauses (sentence ends) over short ones (commas) at a similar distance.
            a, b = min(near, key=lambda p: abs((p[0] + p[1]) // 2 - target) - 2 * (p[1] - p[0]))
            cut = (a + b) // 2
        else:
            low = max(cuts[-1] + 1, target - 60)
            high = max(low + 1, min(len(loud), target + 60))
            cut = low + int(np.argmin(loud[low:high])) if low < len(loud) else len(loud)
        cuts.append(cut)
    frame = int(rate * _FRAME)
    points = [c * frame for c in cuts] + [len(audio)]
    return [audio[a:b] for a, b in zip(points, points[1:])]
