"""Measure load time, real-time factor and memory for each engine, and write listening samples.

Each engine runs in its own process so memory figures do not add up.

    python scripts/benchmark.py                  # all installed engines
    python scripts/benchmark.py kokoro pocket
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402
import soundfile as sf  # noqa: E402

from narratune.engines import ENGINES, Delivery  # noqa: E402
from narratune.engines.base import THREADS  # noqa: E402

SENTENCES = [
    "The lighthouse keeper climbed the stairs every evening, counting each step aloud.",
    "We won! After eleven long years, the little team from the valley finally won!",
    "She folded the letter twice and put it away, knowing he would never write again.",
]
MOODS = [Delivery("neutral", 0), Delivery("excitement", 0.9), Delivery("sadness", 0.9)]
VOICE = {"kokoro": "af_heart", "supertonic": "F2", "pocket": "actor_f", "chatterbox": "actor_f"}


def peak_mb() -> float:
    info = psutil.Process().memory_info()
    return getattr(info, "peak_wset", info.rss) / 1e6


def measure(engine_id: str) -> dict:
    base_mb = peak_mb()
    engine = ENGINES[engine_id]()
    start = time.perf_counter()
    engine.load()
    load = time.perf_counter() - start
    voice = VOICE[engine_id]
    engine.synth("Warming up.", voice, Delivery())
    out = ROOT / "samples"
    out.mkdir(exist_ok=True)
    compute = seconds = 0.0
    for sentence, mood in zip(SENTENCES, MOODS):
        start = time.perf_counter()
        audio = engine.synth(sentence, voice, mood)
        compute += time.perf_counter() - start
        seconds += len(audio) / engine.sample_rate
        sf.write(out / f"{engine_id}_{mood.mood}.mp3", audio, engine.sample_rate)
    return {"engine": engine_id, "load_s": round(load, 1), "rtf": round(compute / seconds, 2),
            "audio_s": round(seconds, 1), "peak_ram_mb": round(peak_mb()), "python_base_mb": round(base_mb),
            "threads": THREADS}


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--one":
        print(json.dumps(measure(sys.argv[2])))
        return
    results = []
    for engine_id in sys.argv[1:] or [e for e in ENGINES if ENGINES[e]().available()]:
        load = psutil.cpu_percent(interval=3)
        proc = subprocess.run([sys.executable, __file__, "--one", engine_id], capture_output=True, text=True)
        if proc.returncode:
            print(f"{engine_id}: failed\n{proc.stderr[-2000:]}")
            continue
        row = json.loads(proc.stdout.strip().splitlines()[-1])
        row["cpu_load_pct_before"] = load
        print(row, flush=True)
        results.append(row)
    (ROOT / "samples" / "benchmark.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
