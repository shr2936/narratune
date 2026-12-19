"""The persisted playlist: one index file plus one file of sentences per item. Plain JSON, on your disk."""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

from .textproc import split_sentences


class Library:
    def __init__(self, folder: Path):
        self.folder = folder
        (folder / "items").mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        index = folder / "library.json"
        self.data = json.loads(index.read_text("utf-8")) if index.exists() else {"items": [], "dictionary": {}}

    def _write(self, path: Path, value) -> None:
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False), "utf-8")
        os.replace(temp, path)  # atomic, so a crash cannot leave half a library

    def save(self) -> None:
        with self.lock:
            self._write(self.folder / "library.json", self.data)

    def add(self, document: dict, source: str, kind: str) -> dict:
        sentences, chapters, paragraph = [], [], 0
        for chapter in document["chapters"]:
            start = len(sentences)
            for text in chapter["paragraphs"]:
                parts = split_sentences(text)
                sentences += [{"t": part, "p": paragraph} for part in parts]
                paragraph += bool(parts)
            if len(sentences) > start:
                chapters.append({"title": chapter["title"] or document["title"], "start": start})
        if not sentences:
            raise ValueError("No readable text found.")
        item = {"id": secrets.token_hex(8), "title": document["title"], "source": source, "kind": kind,
                "chapters": chapters, "count": len(sentences), "chars": sum(len(s["t"]) for s in sentences),
                "added": int(time.time()), "position": {"sentence": 0, "offset": 0}, "bookmarks": []}
        with self.lock:
            self._write(self.folder / "items" / f"{item['id']}.json", sentences)
            self.data["items"].append(item)
            self.save()
        return item

    def get(self, item_id: str) -> dict:
        for item in self.data["items"]:
            if item["id"] == item_id:
                return item
        raise KeyError("No such item.")

    def sentences(self, item_id: str) -> list[dict]:
        self.get(item_id)  # only ids we issued ever reach the filesystem
        return json.loads((self.folder / "items" / f"{item_id}.json").read_text("utf-8"))

    def remove(self, ids: list[str]) -> None:
        with self.lock:
            for item_id in ids:
                self.data["items"].remove(self.get(item_id))
                (self.folder / "items" / f"{item_id}.json").unlink(missing_ok=True)
            self.save()

    def reorder(self, ids: list[str]) -> None:
        with self.lock:
            by_id = {i["id"]: i for i in self.data["items"]}
            if sorted(ids) != sorted(by_id):
                raise ValueError("The new order must contain every item exactly once.")
            self.data["items"] = [by_id[i] for i in ids]
            self.save()

    def set_position(self, item_id: str, sentence: int, offset: float) -> None:
        with self.lock:
            item = self.get(item_id)
            item["position"] = {"sentence": max(0, min(int(sentence), item["count"] - 1)),
                                "offset": max(0.0, float(offset))}
            self.save()

    def toggle_bookmark(self, item_id: str, sentence: int) -> list[int]:
        with self.lock:
            item = self.get(item_id)
            marks = set(item["bookmarks"]) ^ {max(0, min(int(sentence), item["count"] - 1))}
            item["bookmarks"] = sorted(marks)
            self.save()
            return item["bookmarks"]

    def set_dictionary(self, dictionary: dict) -> None:
        with self.lock:
            self.data["dictionary"] = {str(k).strip()[:60]: str(v).strip()[:120]
                                       for k, v in list(dictionary.items())[:500] if str(k).strip()}
            self.save()
