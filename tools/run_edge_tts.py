# -*- coding: utf-8 -*-
"""Run Microsoft Neural Edge-TTS asynchronously on narration.srt (Spanish / multi-lang).

Default profile (Latin American Spanish Drama Recap):
  Voice: es-MX-DaliaNeural  |  Rate: +0% (final video speed 1.10x applied by assemble.py)

Usage:
    & "C:\\Users\\Admin\\AppData\\Local\\Programs\\Python\\Python310\\python.exe" "d:\\final_I2V\\review_tool\\tools\\run_edge_tts.py"
    python tools/run_edge_tts.py --srt work/es/tts/narration.srt --out-dir work/es/tts/narration --voice es-MX-DaliaNeural --concurrency 8
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import os
import re
import sys
import time

import edge_tts

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def parse_srt_cues(srt_path: str) -> list[tuple[int, str]]:
    raw = open(srt_path, "r", encoding="utf-8-sig", errors="replace").read()
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    cues: list[tuple[int, str]] = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = [l.strip() for l in block.split("\n") if l.strip()]
        if len(lines) < 2:
            continue
        ti = next((i for i, l in enumerate(lines) if "-->" in l), None)
        if ti is None:
            continue
        idx = int(lines[0]) if lines[0].isdigit() else len(cues) + 1
        text = " ".join(lines[ti + 1:]).strip()
        if text:
            cues.append((idx, text))
    return cues


async def synth_one(
    sem: asyncio.Semaphore,
    idx: int,
    text: str,
    out_path: str,
    voice: str,
    rate: str,
    pitch: str,
    retries: int = 5,
) -> tuple[int, int]:
    tmp_path = out_path + ".tmp"
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            async with sem:
                comm = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
                await comm.save(tmp_path)
            if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 512:
                os.replace(tmp_path, out_path)
                return idx, os.path.getsize(out_path)
            last_err = RuntimeError("empty audio file produced")
        except Exception as exc:
            last_err = exc
        await asyncio.sleep(min(8.0, 0.8 * (2 ** (attempt - 1))))
    if os.path.exists(tmp_path):
        try:
            os.remove(tmp_path)
        except OSError:
            pass
    raise RuntimeError(f"cue #{idx} failed after {retries} retries ({text[:40]!r}): {last_err}")


async def run_batch(
    cues: list[tuple[int, str]],
    out_dir: str,
    voice: str,
    rate: str,
    pitch: str,
    concurrency: int,
    resume: bool,
) -> None:
    os.makedirs(out_dir, exist_ok=True)
    if not resume:
        for old in glob.glob(os.path.join(out_dir, "*.mp3")) + glob.glob(os.path.join(out_dir, "*.tmp")):
            try:
                os.remove(old)
            except OSError:
                pass

    todo = []
    for idx, text in cues:
        dst = os.path.join(out_dir, f"{idx}.mp3")
        if resume and os.path.exists(dst) and os.path.getsize(dst) > 512:
            continue
        todo.append((idx, text, dst))

    total = len(cues)
    skipped = total - len(todo)
    print(
        f"[Edge-TTS] voice={voice} rate={rate} pitch={pitch} concurrency={concurrency} "
        f"cues={total} (todo={len(todo)}, cached={skipped})",
        flush=True,
    )
    if not todo:
        print("[Edge-TTS] All cues already cached.", flush=True)
        return

    t0 = time.time()
    sem = asyncio.Semaphore(max(1, concurrency))
    tasks = [
        asyncio.create_task(synth_one(sem, idx, text, dst, voice, rate, pitch))
        for idx, text, dst in todo
    ]
    done = 0
    for fut in asyncio.as_completed(tasks):
        await fut
        done += 1
        if done % 25 == 0 or done == len(todo):
            elapsed = time.time() - t0
            print(
                f"  [{done}/{len(todo)}] {elapsed:.1f}s ({done / max(elapsed, 0.01):.1f} cues/s)",
                flush=True,
            )

    missing = [idx for idx, _ in cues if not (os.path.exists(os.path.join(out_dir, f"{idx}.mp3")) and os.path.getsize(os.path.join(out_dir, f"{idx}.mp3")) > 512)]
    if missing:
        raise SystemExit(f"[Edge-TTS] ERROR: missing {len(missing)} cues: {missing[:15]}")
    print(f"[Edge-TTS] DONE {total}/{total} cues in {time.time() - t0:.1f}s -> {out_dir}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Async Edge-TTS batch generator for narration.srt")
    ap.add_argument(
        "--srt",
        default=os.path.join(ROOT, "work", "es", "tts", "narration.srt"),
        help="Input narration.srt path",
    )
    ap.add_argument(
        "--out-dir",
        default=os.path.join(ROOT, "work", "es", "tts", "narration"),
        help="Output folder for {idx}.mp3",
    )
    ap.add_argument(
        "--voice",
        default="es-MX-DaliaNeural",
        help="Microsoft Edge-TTS voice name (default: es-MX-DaliaNeural)",
    )
    ap.add_argument(
        "--rate",
        default="+0%",
        help="Speech rate adjustment (default: +0%, since assemble.py applies EXPORT_SPEED=1.10)",
    )
    ap.add_argument(
        "--pitch",
        default="+0Hz",
        help="Pitch adjustment (default: +0Hz)",
    )
    ap.add_argument(
        "--concurrency",
        type=int,
        default=8,
        help="Max concurrent synthesis requests (default: 8)",
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="Keep existing valid .mp3 files and only synthesize missing cues",
    )
    args = ap.parse_args()

    if not os.path.exists(args.srt):
        raise SystemExit(f"missing SRT file: {args.srt}")
    cues = parse_srt_cues(args.srt)
    if not cues:
        raise SystemExit(f"no cues found in {args.srt}")
    asyncio.run(
        run_batch(
            cues=cues,
            out_dir=args.out_dir,
            voice=args.voice,
            rate=args.rate,
            pitch=args.pitch,
            concurrency=args.concurrency,
            resume=args.resume,
        )
    )


if __name__ == "__main__":
    main()
