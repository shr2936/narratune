"""Turn extracted paragraphs into speakable sentences."""
from __future__ import annotations

import re

MAX_CHARS = 260  # long sentences are split at commas so no engine truncates them
ABBREVIATIONS = r"(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|Fig|No|Inc|Ltd|Co|[A-Z])\."
_END = re.compile(r"(?<=[.!?…])[\"'”’)\]]*\s+(?=[\"'“‘(\[]?[A-Z0-9])")


def clean(text: str) -> str:
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"\[\d+(?:[,–-]\s*\d+)*\]", "", text)  # citation markers like [12]
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(paragraph: str) -> list[str]:
    text = clean(paragraph)
    if not text:
        return []
    pieces, start = [], 0
    for match in _END.finditer(text):
        head = text[start:match.start()]
        if re.search(rf"(?:^|\s){ABBREVIATIONS}$", head):
            continue
        pieces.append(text[start:match.end()].strip())
        start = match.end()
    pieces.append(text[start:].strip())
    out = []
    for piece in pieces:
        while len(piece) > MAX_CHARS:
            cut = max(piece.rfind(c, 80, MAX_CHARS) for c in (", ", "; ", ": "))
            if cut < 0:
                cut = piece.rfind(" ", 80, MAX_CHARS)
            if cut < 0:
                cut = MAX_CHARS
            out.append(piece[:cut + 1].strip())
            piece = piece[cut + 1:].strip()
        if re.search(r"\w", piece):  # skip "* * *" and similar, which engines read as noise
            out.append(piece)
    return out


def pronounce(text: str, dictionary: dict[str, str]) -> str:
    """Whole-word, case-insensitive replacements from the user's pronunciation dictionary."""
    for word, say in sorted(dictionary.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", lambda _: say, text, flags=re.IGNORECASE)
    return text
