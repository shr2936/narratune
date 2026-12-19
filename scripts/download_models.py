"""One-time model download. This is the only part of Narratune that talks to model hubs.

Every Hugging Face repo is pinned to a commit, so what you get tomorrow is what was
tested today.

    python scripts/download_models.py                 # default set
    python scripts/download_models.py --only kokoro supertonic
    python scripts/download_models.py --with chatterbox  # optional expressive engine
"""
import argparse
import os
import sys
import urllib.request
from pathlib import Path

os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

from huggingface_hub import snapshot_download  # noqa: E402

MODELS = Path(__file__).resolve().parent.parent / "models"
KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
EMOTIONS = ["neutral", "amusement", "anger", "contentment", "disappointment", "fear",
            "interest", "sadness", "serenity", "amazement"]

# name -> (repo, revision, file patterns)
HF = {
    "emotion": [("SamLowe/roberta-base-go_emotions-onnx", "90ee0c1c4796d370e68968687b8ba51fc11224f4",
                 ["onnx/model_quantized.onnx", "tokenizer.json", "config.json"])],
    "supertonic": [("Supertone/supertonic-3", "3cadd1ee6394adea1bd021217a0e650ede09a323",
                    ["onnx/*", "voice_styles/*", "LICENSE"])],
    "pocket": [
        ("KevinAHM/pocket-tts-onnx", "58a6d00cf13d239b6748cb0769f35c580a8f606c",
         ["onnx/LICENSE", *[f"onnx/english_2026-04/{f}" for f in (
          "bundle.json", "tokenizer.model", "bos_before_voice.npy", "mimi_encoder.onnx", "text_conditioner.onnx",
          "flow_lm_main_int8.onnx", "flow_lm_flow_int8.onnx", "mimi_decoder_int8.onnx")]]),
        ("kyutai/pocket-tts-without-voice-cloning", "0fc18535ef60b43603130f82832a2b6dbbe6b04b",
         [f"languages/english_2026-04/embeddings/{v}.safetensors" for v in
          ["alba", "anna", "charles", "george", "jane", "marius", "michael", "vera"]]),
    ],
    # Acted emotional reference clips (same two speakers, many emotions). CC BY-NC 4.0.
    "emotion-voices": [("kyutai/tts-voices", "323332d33f997de8394f24a193e1a76df720e01a",
                        [f"ears/{p}/emo_{e}_freeform_enhanced.wav" for p in ("p003", "p031") for e in EMOTIONS])],
    "chatterbox": [("owensong/chatterbox-nano-ONNX", "4a66d7dab72a9e98f24b515d49a1d7a81632df2e",
                    ["onnx/*", "*.json", "*.txt", "LICENSE", "NOTICE.md"])],
}
KOKORO_FILES = ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
DEFAULT = ["kokoro", "emotion", "supertonic", "pocket", "emotion-voices"]


def fetch_url(url: str, dest: Path) -> None:
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    print(f"  {url}")
    urllib.request.urlretrieve(url, part)
    part.replace(dest)


def main() -> None:
    names = ["kokoro", *HF]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", choices=names, help="download just these")
    ap.add_argument("--with", dest="extra", nargs="+", choices=names, default=[], help="add to the default set")
    args = ap.parse_args()
    for name in args.only or DEFAULT + args.extra:
        print(f"[{name}]", flush=True)
        if name == "kokoro":
            for f in KOKORO_FILES:
                fetch_url(KOKORO_RELEASE + f, MODELS / "kokoro" / f)
            continue
        for repo, rev, patterns in HF[name]:
            target = MODELS / name / repo.split("/")[1]
            snapshot_download(repo, revision=rev, allow_patterns=patterns, local_dir=target)
    print("Done.")


if __name__ == "__main__":
    sys.exit(main())
