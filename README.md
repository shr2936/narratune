# Narratune

![Narratune in light mode](docs/images/player-light.png)

![Narratune in dark mode](docs/images/player-dark.png)

**Your reading list, played like music.** Paste web addresses or drop in PDF, Word, EPUB, text, Markdown and HTML
files. Narratune reads them aloud with open speech models on your own computer, changing delivery with the mood of
the text.

![Narratune playing a web article](docs/screenshot.png)

## What it does

- **Playlist** of pages and files: drag to reorder, move, remove, clear, shuffle, loop (off / all / one),
  auto-advance or stop after the current item. It remembers your place.
- **Player**: play/pause, previous/next item and sentence, 15-second skips, seek bar, 0.75x to 3x with pitch kept,
  volume, sleep timer, OS media keys, keyboard shortcuts (press `?`).
- **Read-along**: the spoken sentence is highlighted; click any sentence to jump. Chapters and bookmarks.
- **Play with emotions**: a local classifier reads the mood of each sentence in the context of its paragraph and
  document. You can switch it off, force a mood, or change the intensity.
- **Render to MP3** for your phone. This also pre-renders an item, so a slow engine then plays without waiting.
- **Pronunciation dictionary** and listening time estimates.

## Run it (Windows)

```powershell
.\setup.ps1              # once: virtual environment and models (or setup.bat)
.\run.ps1                # opens http://127.0.0.1:8170/  (or run.bat)
.\setup.ps1 -Expressive  # optional: adds Chatterbox Nano
```

Needs Python 3.12 or [uv](https://docs.astral.sh/uv/). Packages take about 0.4 GB and the default models about
1.1 GB (Chatterbox adds 0.55 GB). Everything stays inside this folder: `.venv/`, `models/`, `data/`.

**Network and privacy.** Fully local: no cloud APIs, no telemetry, no CDN fonts or scripts. The network is used only
for the one-time package and model downloads, and to fetch the web addresses you add. The server listens on
127.0.0.1 only, rejects foreign Host and Origin headers, and requires a per-run token on every API call. Your library
and rendered audio are stored unencrypted in `data/`.

## How it works

```mermaid
flowchart LR
    U["URL or file"] --> X["extract.py: readable text, chapters"]
    X --> S["textproc.py: sentences"]
    S --> L[("library: JSON in data/")]
    L --> W["synth.py: one worker, priority queue"]
    E["emotion.py: GoEmotions, smoothed over context"] --> W
    W --> G{"engines/ (pluggable)"}
    G --> C[("WAV cache")]
    C --> P["web player: two audio elements, reads 4 sentences ahead"]
    C --> M["MP3 export"]
```

```mermaid
sequenceDiagram
    participant B as "Browser player"
    participant S as "Local server"
    participant T as "Speech engine"
    B->>S: "audio for sentence N (with voice and mood settings)"
    S->>S: "detect mood, apply dictionary, check cache"
    S->>T: "synthesize if not cached"
    T-->>B: "WAV plus detected mood"
    B->>S: "meanwhile: sentences N+1 to N+4"
```

## Which model? Measured on this laptop

Intel i5-10210U (4 cores, 8 threads), 8 GB RAM, no GPU. **Other programs were using roughly half the CPU during
these runs**, so read them as pessimistic. RTF is compute time divided by audio length: below 1 keeps up with
playback. Run `python scripts/benchmark.py` to measure your own.

| Engine | Load | RTF | Peak RAM | Licence | What "emotions" really does |
|---|---|---|---|---|---|
| **Supertonic 3** (default) | 3 s | **0.6 to 0.8** | 0.6 GB | OpenRAIL-M | Speed and pauses only |
| Kokoro 82M (baseline) | 4 to 7 s | 1.4 to 1.6 | 0.6 GB | Apache-2.0 | Speed and pauses only |
| Pocket TTS (int8 ONNX) | 3 s | 0.95 to 1.7 | 0.8 GB (1.8 GB the first time each actor clip is encoded) | CC BY 4.0 | **Vocal delivery changes** with the two Actor voices |
| Chatterbox Nano (ONNX) | 16 s | 4.9 to 5.5 | 1.0 GB | MIT | Delivery copies an acted clip, can chuckle. Render ahead. |
| KittenTTS 2 (1.7B, C++ build) | 14 s | **76 to 82** | 2.0 GB | Stellon community | Has real emotion tags, but 3 s of audio took over 4 minutes. Not shipped. |

### How narration is made to flow

- Neighbouring sentences of a paragraph (up to about 220 characters) are synthesized as one passage, so intonation
  carries across them. Research on long-form speech finds that sentence-by-sentence synthesis flattens prosody
  ([ParaTTS](https://arxiv.org/pdf/2209.06484), [context-aware long-form TTS](https://www.isca-archive.org/interspeech_2025/li25b_interspeech.pdf)).
  This app only approximates that idea: the model sees one passage at a time, with no memory of earlier ones.
- Silence from the model is trimmed and replaced with deliberate pauses, then the audio is cut back into sentences
  for highlighting. The cut points are estimated, so a highlight can occasionally lead or lag slightly.
- Supertonic runs 6 steps by default. Set `NARRATUNE_STEPS=8` for slightly cleaner audio on a faster machine.
- `samples/flow_before.mp3` and `samples/flow_after.mp3` compare the old and new method on the same text.
- **Themes:** the button in the header switches between system, light and dark.

Actor, Chatterbox and KittenTTS clips are left out of the repository for licence reasons. Listen and judge for yourself: [`samples/`](samples/) holds the same three lines (neutral, excited, sad) for each
engine (two lines only for KittenTTS 2). **Nobody has judged these by ear yet**, so which sounds most natural is
your call. Samples made with the actor voices inherit CC BY-NC 4.0; the KittenTTS ones fall under the Stellon licence.

**Does Pocket really change its voice?** It conditions on a voice clip, so Narratune swaps in a recording of the same
actor performing the detected emotion. Same sentence, median of five runs (these clips are not included in the repository, for licence reasons):

| Male actor | neutral | joy | sadness | anger | fear |
|---|---|---|---|---|---|
| Median pitch (Hz) | 93 | 138 | 95 | 273 | 131 |
| Pitch range (semitones) | 4.7 | 7.2 | 4.9 | 5.9 | 6.8 |
| Spoken length (s) | 2.35 | 2.22 | 2.75 | 1.94 | 2.04 |

This shows delivery changes measurably, not that it sounds convincing. Anger in particular may be overdone; lower
the intensity below 35% to fall back to the neutral clip.

**Considered and left out**

- **Qwen3-TTS 0.6B** (not benchmarked): the model card advertises style instructions, but the official inference code
  drops them for this size (`qwen3_tts_model.py`: "for 0b6 model, instruct is not supported"). The 1.7B model
  accepts instructions but is not realistic without a GPU on 8 GB.
- **NeuTTS Nano**: gated download under a custom licence. **KittenTTS 0.8** and **Chatterbox Turbo**: not measured.

## Models and data licences

| Download | Size | Licence |
|---|---|---|
| [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) | 383 MB | OpenRAIL-M: use restrictions, disclose machine-generated speech |
| [Kokoro 82M](https://huggingface.co/hexgrad/Kokoro-82M) (files from kokoro-onnx) | 338 MB | Apache-2.0. Uses espeak-ng (GPL-3.0) via `espeakng-loader` |
| [Pocket TTS ONNX](https://huggingface.co/KevinAHM/pocket-tts-onnx) and voice states | 215 MB | CC BY 4.0 (wrapper code Apache-2.0); no impersonation |
| [GoEmotions classifier](https://huggingface.co/SamLowe/roberta-base-go_emotions-onnx) | 122 MB | MIT |
| [EARS actor clips](https://huggingface.co/kyutai/tts-voices) | 21 MB | **CC BY-NC 4.0: non-commercial only** |
| [Chatterbox Nano ONNX](https://huggingface.co/owensong/chatterbox-nano-ONNX) (optional, unofficial conversion) | 547 MB | MIT |

All Hugging Face downloads are pinned to a commit. This repository's own code is MIT; audio you generate is subject
to the licence of the model that made it.

## Tests

```powershell
.\setup.ps1 -Dev
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python -m pytest
```

Unit tests use a fake engine. The end-to-end test serves its own article page, adds it with two files, then really
synthesizes and plays in Chromium, and exports an MP3 (ports 8171 and 8172).

## Limitations

- English only. Scanned PDFs need OCR first. Multi-column PDFs and tables can read out of order.
- Pages that need JavaScript or a login cannot be extracted; save them as a file instead.
- Sentence joins are near-gapless (two preloaded audio elements), not sample-accurate.
- On a busy machine only Supertonic reliably keeps up; use Render to MP3 first for the others.
- The mood classifier was trained on short social media comments. It misses irony and understatement: many literary
  sentences come out neutral.
- Time estimates are rough until sentences have been synthesized.
- Media keys and the lock-screen controls are wired through MediaSession but were not tested on real hardware.

## Ideas for next

- A voice per character in dialogue, and a different voice for quotes and headings.
- Podcast-style export: one file per chapter with chapter markers, or a private feed your phone can subscribe to.
- "Add from browser" bookmarklet or extension; watch a folder; RSS feeds as auto-filling playlists.
- OCR for scanned documents. Per-document mood preset (news, bedtime story, textbook).
- Spoken-summary mode using a small local language model.
- KittenTTS 2 as an overnight renderer on a faster machine: it takes `[sad]`-style tags.
