# -*- coding: utf-8 -*-
r"""Run VieNeu-TTS v3 Turbo locally on narration.srt using multi-process ONNX workers.

Usage:
    & "D:\final_I2V\TTS_venu\.venv\Scripts\python.exe" "tools\run_vieneu_tts.py"
"""
from __future__ import annotations

import argparse
import glob
import multiprocessing as mp
import os
import re
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf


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
        text = " ".join(lines[ti + 1 :]).strip()
        if text:
            cues.append((idx, text))
    return cues


def _find_cached_snapshot(repo_folder: str, subfolder: str | None = None) -> str | None:
    hub_dir = os.path.expanduser(f"~/.cache/huggingface/hub/{repo_folder}/snapshots/*")
    matches = sorted(glob.glob(hub_dir))
    if not matches:
        return None
    snap = matches[-1]
    if subfolder:
        sub = os.path.join(snap, subfolder)
        return sub if os.path.isdir(sub) else None
    return snap


_WORKER_TTS = None
_WORKER_VOICE = None


def _init_worker(voice: str, threads: int, onnx_dir: str | None) -> None:
    global _WORKER_TTS, _WORKER_VOICE
    os.environ["HF_HUB_OFFLINE"] = "1"
    from vieneu import Vieneu

    kwargs = {"mode": "v3turbo", "threads": threads}
    if onnx_dir:
        kwargs["onnx_dir"] = onnx_dir
    _WORKER_TTS = Vieneu(**kwargs)
    _WORKER_VOICE = voice


def _synth_one(task: tuple[int, str, str]) -> tuple[int, float, float]:
    idx, text, out_path = task
    t0 = time.time()
    wav = _WORKER_TTS.infer(
        text,
        voice=_WORKER_VOICE,
        apply_watermark=False,
    )
    wav = np.asarray(wav, dtype=np.float32)
    peak = float(np.abs(wav).max()) if wav.size else 0.0
    if peak > 0.98:
        wav = wav * (0.98 / peak)
    sf.write(out_path, wav, 48000, subtype="PCM_16")
    dur = len(wav) / 48000.0
    return idx, time.time() - t0, dur


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--srt",
        default=os.path.join(ROOT, "work", "tts", "narration.srt"),
        help="Path to narration.srt",
    )
    ap.add_argument(
        "--out-dir",
        default=os.path.join(ROOT, "work", "tts", "narration"),
        help="Output folder for lossless 48kHz PCM_16 {idx}.wav",
    )
    ap.add_argument(
        "--voice",
        default="Ngọc Huyền",
        help="Preset voice name in VieNeu-TTS v3 Turbo",
    )
    ap.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of parallel ONNX worker processes",
    )
    ap.add_argument(
        "--threads",
        type=int,
        default=6,
        help="Intra-op threads per ONNX worker",
    )
    ap.add_argument(
        "--clean",
        action="store_true",
        default=True,
        help="Remove existing .mp3/.wav files in out-dir before synthesis",
    )
    args = ap.parse_args()

    cues = parse_srt_cues(args.srt)
    if not cues:
        raise SystemExit(f"No cues found in {args.srt}")

    os.makedirs(args.out_dir, exist_ok=True)
    if args.clean:
        for old in glob.glob(os.path.join(args.out_dir, "*.mp3")) + glob.glob(
            os.path.join(args.out_dir, "*.wav")
        ):
            try:
                os.remove(old)
            except OSError:
                pass

    onnx_dir = _find_cached_snapshot(
        "models--pnnbao-ump--VieNeu-TTS-v3-Turbo", "onnx_update"
    )
    print(
        f"[VieNeu-TTS] Synthesizing {len(cues)} cues | voice='{args.voice}' | "
        f"workers={args.workers} (threads={args.threads}) | onnx_dir={onnx_dir}",
        flush=True,
    )

    tasks = [
        (idx, text, os.path.join(args.out_dir, f"{idx}.wav")) for idx, text in cues
    ]
    t_start = time.time()
    done = 0
    total_audio_dur = 0.0

    with mp.Pool(
        processes=args.workers,
        initializer=_init_worker,
        initargs=(args.voice, args.threads, onnx_dir),
    ) as pool:
        for idx, elapsed, dur in pool.imap_unordered(_synth_one, tasks, chunksize=2):
            done += 1
            total_audio_dur += dur
            if done % 25 == 0 or done == len(tasks):
                wall = time.time() - t_start
                rate = done / max(wall, 1e-3)
                eta = (len(tasks) - done) / max(rate, 1e-3)
                print(
                    f"  [{done}/{len(tasks)}] cue #{idx} ({dur:.2f}s audio in {elapsed:.2f}s) | "
                    f"wall={wall:.1f}s | ETA={eta:.1f}s",
                    flush=True,
                )

    wall_total = time.time() - t_start
    print(
        f"[VieNeu-TTS] DONE {len(tasks)} cues in {wall_total:.1f}s "
        f"(total raw audio: {total_audio_dur / 60:.2f} min)",
        flush=True,
    )


if __name__ == "__main__":
    mp.freeze_support()
    main()

