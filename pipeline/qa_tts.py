# -*- coding: utf-8 -*-
"""QA: transcribe sample narration wavs back to text to verify TTS intelligibility.
Supports --lang vi (default) and --lang es."""
import importlib.util, os, sys, torch

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(os, "add_dll_directory"):
    dll_dir = os.path.join(os.path.dirname(torch.__file__), "lib")
    if os.path.isdir(dll_dir):
        os.add_dll_directory(dll_dir)
from faster_whisper import WhisperModel

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[1:]
lang = os.environ.get("REVIEW_LANG", "vi").strip().lower() or "vi"
ids = []
i = 0
while i < len(args):
    if args[i] == "--lang" and i + 1 < len(args):
        lang = args[i + 1].strip().lower()
        i += 2
    elif args[i].startswith("--lang="):
        lang = args[i].split("=", 1)[1].strip().lower()
        i += 1
    else:
        ids.append(int(args[i]))
        i += 1

script_p = os.path.join(ROOT, "pipeline", "script_beats.py" if lang == "vi" else f"script_beats_{lang}.py")
spec = importlib.util.spec_from_file_location(f"_qa_sb_{lang}", script_p)
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)
BEATS = sb.BEATS

work_dir = os.path.join(ROOT, "work") if lang == "vi" else os.path.join(ROOT, "work", lang)
n = len(BEATS)
default_ids = sorted(set([1, max(1, n // 4), max(1, n // 2), max(1, 3 * n // 4), n])) if n else []
ids = ids or default_ids
use_cuda = torch.cuda.is_available()
m = WhisperModel("large-v3", device="cuda" if use_cuda else "cpu", compute_type="float16" if use_cuda else "int8")
for idx in ids:
    wav_p = os.path.join(work_dir, "aud", f"{idx:03d}.wav")
    segs, _ = m.transcribe(wav_p, language=lang, beam_size=5)
    txt = " ".join(s.text.strip() for s in segs)
    print(f"--- [{lang}] {idx}\nSCRIPT: {BEATS[idx - 1][1]}\nASR   : {txt}", flush=True)
