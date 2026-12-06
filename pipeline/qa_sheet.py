# -*- coding: utf-8 -*-
"""QA contact sheets of the final output: one frame per beat (midpoint), labelled.
Supports --lang vi (default) and --lang es (reads work/es/plan.json & output/review_es.mp4).
Automatically adapts thumbnail dimensions for 9:16 vertical vs 16:9 horizontal outputs."""
import cv2, json, numpy as np, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = sys.argv[1:]
lang = os.environ.get("REVIEW_LANG", "vi").strip().lower() or "vi"
pos = []
i = 0
while i < len(args):
    if args[i] == "--lang" and i + 1 < len(args):
        lang = args[i + 1].strip().lower()
        i += 2
    elif args[i].startswith("--lang="):
        lang = args[i].split("=", 1)[1].strip().lower()
        i += 1
    else:
        pos.append(args[i])
        i += 1

work_dir = os.path.join(ROOT, "work") if lang == "vi" else os.path.join(ROOT, "work", lang)
out = pos[0] if pos else os.path.join(ROOT, "output", f"review_{lang}.mp4")
plan = json.load(open(os.path.join(work_dir, "plan.json"), encoding="utf-8"))
cap = cv2.VideoCapture(out)
vw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1080
vh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1920
if vw >= vh:
    TW, TH, COLS, ROWS = 320, 180, 5, 6
else:
    TW, TH, COLS, ROWS = 180, 320, 8, 4

t = 0.0
intro_meta_p = os.path.join(work_dir, "intro_meta.json")
if os.path.exists(intro_meta_p):
    t = float(json.load(open(intro_meta_p, encoding="utf-8")).get("intro_dur", 0.0))
elif plan and "start_sec" in plan[0]:
    t = float(plan[0]["start_sec"])

frames = []
for p in plan:
    if "start_sec" in p and "end_sec" in p:
        t_start = float(p["start_sec"])
        t_end = float(p["end_sec"])
        mid = (t_start + t_end) * 0.5
        t = t_end
    else:
        t_start = float(p.get("start_sec", t))
        mid = t_start + p["dur"] * 0.5
        t = t_start + p["dur"]
    cap.set(cv2.CAP_PROP_POS_MSEC, mid * 1000)
    ok, img = cap.read()
    th = cv2.resize(img, (TW, TH)) if ok else np.zeros((TH, TW, 3), np.uint8)
    cv2.rectangle(th, (0, 0), (60, 26), (0, 0, 0), -1)
    cv2.putText(th, str(p["i"] + 1), (3, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)
    frames.append(th)

qa_dir = os.path.join(work_dir, "qa")
os.makedirs(qa_dir, exist_ok=True)
per = COLS * ROWS
for s in range(0, len(frames), per):
    sheet = np.zeros((ROWS * TH, COLS * TW, 3), np.uint8)
    for k, f in enumerate(frames[s:s + per]):
        r, c = divmod(k, COLS)
        sheet[r * TH:(r + 1) * TH, c * TW:(c + 1) * TW] = f
    cv2.imwrite(os.path.join(qa_dir, f"qa_{s // per + 1}.jpg"), sheet, [cv2.IMWRITE_JPEG_QUALITY, 82])
print(f"ok [{lang}] -> {qa_dir}")
