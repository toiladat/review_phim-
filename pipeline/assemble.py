# -*- coding: utf-8 -*-
"""Assemble the Vietnamese review video.

Stages (cached in work/):
  audio  : trim TTS mp3 -> wav, measure durations
  plan   : choose source segments for each beat + detect tight 2D subtitle box per segment
  beats  : render one mp4 per beat (zoom, tight 2D feathered blur over Chinese sub only, video-only)
  final  : concat beats, build pure Vietnamese narration track (no original audio, no burned-in subs/title),
           mux & export output/review_vi.mp4 + output/review_vi.srt + output/kich_ban_review.txt
"""
import glob, importlib.util, json, math, os, re, shutil, subprocess, sys, wave
from concurrent.futures import ThreadPoolExecutor
import cv2, numpy as np

sys.path.insert(0, os.path.dirname(__file__))


def _parse_lang_arg(argv):
    for i, a in enumerate(argv):
        if a == "--lang" and i + 1 < len(argv):
            return argv[i + 1].strip().lower()
        if a.startswith("--lang="):
            return a.split("=", 1)[1].strip().lower()
    return os.environ.get("REVIEW_LANG", "vi").strip().lower() or "vi"


LANG = _parse_lang_arg(sys.argv[1:])
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "script_beats.py" if LANG == "vi" else f"script_beats_{LANG}.py",
)
if not os.path.exists(SCRIPT_PATH):
    raise SystemExit(f"missing script for --lang {LANG}: {SCRIPT_PATH}")
_spec = importlib.util.spec_from_file_location(f"_sb_{LANG}", SCRIPT_PATH)
_sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_sb)
BEATS = _sb.BEATS
TITLE = _sb.TITLE
INTRO_DUB = getattr(_sb, "INTRO_DUB", [])


def _find_input(ext, default_name):
    inp_dir = os.path.join(ROOT, "input")
    p1 = os.path.join(inp_dir, default_name)
    if os.path.exists(p1):
        return p1
    cands = sorted(glob.glob(os.path.join(inp_dir, f"*.{ext}")))
    return cands[0] if cands else os.path.join(ROOT, default_name)


def _find_ffmpeg():
    ff_win = os.path.join(ROOT, "tools", "ffmpeg.exe")
    ff_mac = os.path.join(ROOT, "tools", "ffmpeg")
    if os.name == "nt" and os.path.exists(ff_win):
        return ff_win
    if os.path.exists(ff_mac):
        return ff_mac
    return shutil.which("ffmpeg") or "ffmpeg"


SRC = _find_input("mp4", "1.mp4")
SRT_PATH = _find_input("srt", "1.srt")
SHARED_WORK = os.path.join(ROOT, "work")
WORK = SHARED_WORK if LANG == "vi" else os.path.join(SHARED_WORK, LANG)
FF = _find_ffmpeg()
IS_MAC = sys.platform == "darwin"
VCODEC_BEAT = (
    ["-c:v", "h264_videotoolbox", "-q:v", "65", "-g", "60", "-pix_fmt", "yuv420p"]
    if IS_MAC
    else ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "22", "-b:v", "0", "-maxrate", "4500k", "-bufsize", "9000k", "-g", "60", "-pix_fmt", "yuv420p"]
)
VCODEC_FINAL = (
    ["-c:v", "h264_videotoolbox", "-q:v", "58", "-maxrate", "3500k", "-bufsize", "7000k", "-g", "60", "-pix_fmt", "yuv420p"]
    if IS_MAC
    else ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "26", "-b:v", "0", "-maxrate", "3500k", "-bufsize", "7000k", "-g", "60", "-pix_fmt", "yuv420p"]
)
TTS_DIR = os.path.join(WORK, "tts", "narration")
AUD = os.path.join(WORK, "aud")
SEG = os.path.join(WORK, "beats")
OUT = os.path.join(ROOT, "output")
FPS_NUM, FPS_DEN = 30000, 1001
FPS = FPS_NUM / FPS_DEN
PAUSE = 0.14          # silence between beats (s)
EXPORT_SPEED = 1.10   # final exported video & audio speed multiplier (1.1x)
SEG_TARGET = 2.9      # preferred visual segment length (s)
ORIG_VOL = 0.0        # original soundtrack muted (0.0 = pure narration)
BURN_SUBS = False     # do not burn subtitles or title onto the video
BLUR_SUBS = False     # do not blur Chinese hard-subs when False
REQUIRE_ANCHOR_CHECK = True  # fail-closed: refuse to build plan.json if scene anchors fail verify_anchors.py
W, H = 1080, 1920
ZOOM = 1.05
BAND_Y, BAND_H = 1215, 430
HAS_HARDSUB = BLUR_SUBS
META_P = os.path.join(SHARED_WORK, "video_meta.json")
if os.path.exists(META_P):
    _meta = json.load(open(META_P))
    W, H = _meta.get("W", W), _meta.get("H", H)
    BAND_Y, BAND_H = _meta.get("band_y", BAND_Y), _meta.get("band_h", BAND_H)
    HAS_HARDSUB = _meta.get("has_hardsub", True) and BLUR_SUBS
IS_LANDSCAPE = W >= H
MASK_2D = os.path.join(SHARED_WORK, "band_mask_2d.png")
MASK_1D = os.path.join(SHARED_WORK, "band_mask_1d.png")
for d in (SHARED_WORK, WORK, AUD, SEG, OUT):
    os.makedirs(d, exist_ok=True)


def ensure_2d_mask():
    """Create 2D and 1D cosine-feathered alpha masks with a wide solid core."""
    mw, mh = 400, 160
    fx, fy = 14, 18
    mx = np.ones(mw, dtype=np.float32)
    my = np.ones(mh, dtype=np.float32)
    for i in range(fx):
        v = 0.5 * (1.0 - math.cos(math.pi * (i + 1) / (fx + 1)))
        mx[i] = v
        mx[mw - 1 - i] = v
    for i in range(fy):
        v = 0.5 * (1.0 - math.cos(math.pi * (i + 1) / (fy + 1)))
        my[i] = v
        my[mh - 1 - i] = v
    mask2d = (np.outer(my, mx) * 255.0).round().astype(np.uint8)
    mask1d = (np.outer(my, np.ones(mw, dtype=np.float32)) * 255.0).round().astype(np.uint8)
    cv2.imwrite(MASK_2D, mask2d)
    cv2.imwrite(MASK_1D, mask1d)


def run(cmd, quiet=True):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print("CMD FAILED:", " ".join(cmd)[:2000], flush=True)
        print(r.stderr[-3000:], flush=True)
        raise SystemExit(1)
    return r


def ts(s):
    parts = [float(x) for x in s.strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return parts[0] * 60 + parts[1]


def parse_windows(spec):
    out = []
    for part in spec.split(","):
        a, b = part.split("-")
        out.append((float(ts(a)), float(ts(b))))
    return out


def wav_dur(p):
    with wave.open(p) as w:
        return w.getnframes() / w.getframerate()


def _split_beat_clauses(txt):
    """Split a beat sentence by comma into natural breath clauses, preserving trailing punctuation."""
    parts = [p.strip() for p in txt.split(",") if p.strip()]
    return [p + ("," if k < len(parts) - 1 else "") for k, p in enumerate(parts)]


def stage_make_srt(split_clauses=True, skip_anchor_check=False, allow_no_evidence=False):
    """Export INTRO_DUB (short voice lines) + BEATS (split by comma into clauses) to work/[lang/]tts/narration.srt."""
    if REQUIRE_ANCHOR_CHECK and not skip_anchor_check:
        import verify_anchors as _va
        errs, _, _ = _va.verify_current_episode(
            script_path=SCRIPT_PATH,
            srt_path=SRT_PATH if os.path.exists(SRT_PATH) else None,
            video_path=SRC if os.path.exists(SRC) else None,
            work_dir=WORK,
            shared_work_dir=SHARED_WORK,
            lang=LANG,
            strict_evidence=not allow_no_evidence,
            verbose=True,
        )
        if errs:
            raise SystemExit(
                f"ABORTED make_srt [{LANG}]: {len(errs)} scene-alignment/text error(s) found by verify_anchors.py! "
                f"Fix {os.path.basename(SCRIPT_PATH)} before running TTS."
            )
    os.makedirs(os.path.join(WORK, "tts"), exist_ok=True)
    srt_p = os.path.join(WORK, "tts", "narration.srt")
    map_p = os.path.join(WORK, "tts", "beat_clause_map.json")
    intro_texts = [x[4] for x in INTRO_DUB]
    all_texts = list(intro_texts)
    beat_map = []
    if split_clauses:
        for bi, (_, bt) in enumerate(BEATS):
            clauses = _split_beat_clauses(bt)
            indices = []
            for cl in clauses:
                all_texts.append(cl)
                indices.append(len(all_texts))  # 1-based SRT index
            beat_map.append({"beat_idx": bi, "srt_indices": indices, "clauses": clauses})
        json.dump(beat_map, open(map_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    else:
        if os.path.exists(map_p):
            os.remove(map_p)
        all_texts.extend(t for _, t in BEATS)
    fmt = lambda s: f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d},000"
    blocks = [f"{i + 1}\n{fmt(i * 30)} --> {fmt(i * 30 + 25)}\n{txt}\n" for i, txt in enumerate(all_texts)]
    open(srt_p, "w", encoding="utf-8").write("\n".join(blocks))
    print(f"make_srt (split_clauses={split_clauses}): {len(INTRO_DUB)} intro lines + {len(all_texts) - len(INTRO_DUB)} beat lines = {len(all_texts)} total lines -> {srt_p}")
    return srt_p


# ---------------------------------------------------------------- audio
def _find_tts_clip(idx):
    """Prefer lossless 48kHz .wav (VieNeu-TTS) over .mp3 (Edge-TTS / backup)."""
    for ext in ("wav", "mp3"):
        p = os.path.join(TTS_DIR, f"{idx}.{ext}")
        if os.path.exists(p):
            return p
    return os.path.join(TTS_DIR, f"{idx}.wav")


def _ffmpeg_has_filter(name):
    try:
        out = subprocess.check_output(
            [FF, "-hide_banner", "-filters"],
            text=True, encoding="utf-8", errors="ignore",
        )
        return re.search(rf"\b{re.escape(name)}\b", out) is not None
    except Exception:
        return False


def _measure_linear_gain_db(wav_path, target_lufs=-15.5):
    """Measure integrated LUFS via ebur128/loudnorm pass-1 and return a constant linear gain (dB)
    so we normalize volume evenly without any dynamic compression or codec-grain pumping."""
    try:
        r = subprocess.run(
            [FF, "-hide_banner", "-i", wav_path, "-af",
             f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11:print_format=json",
             "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        m = re.search(r'"input_i"\s*:\s*"([-0-9.]+)"', r.stderr)
        if m:
            inp_i = float(m.group(1))
            if -50.0 < inp_i < 0.0:
                return round(max(-6.0, min(6.0, target_lufs - inp_i)), 2)
    except Exception:
        pass
    return 0.0


def stage_audio():
    """Plain & natural: only trim head/tail silence of each TTS clip. No per-beat tempo change,
    no internal pause splicing, so the narrator's own rhythm stays untouched and consistent."""
    m_intro = len(INTRO_DUB)
    if m_intro > 0:
        intro_info = []
        for idx in range(m_intro):
            src = _find_tts_clip(idx + 1)
            dst = os.path.join(AUD, f"intro_{idx + 1:03d}.wav")
            if not os.path.exists(src):
                raise SystemExit(f"missing intro TTS {src}")
            if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
                af = ("silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.02,"
                      "areverse,silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.03,areverse")
                run([FF, "-y", "-i", src, "-af", af, "-ar", "48000", "-ac", "1", dst])
            intro_info.append({"idx": idx, "wav": dst, "dur": round(wav_dur(dst), 3)})
        json.dump(intro_info, open(os.path.join(WORK, "intro_audio.json"), "w"), indent=1)

    map_p = os.path.join(WORK, "tts", "beat_clause_map.json")
    info = []
    if os.path.exists(map_p):
        beat_map = json.load(open(map_p, encoding="utf-8"))
        clause_pause_samples = round(0.08 * 48000)
        af_cl = ("silenceremove=start_periods=1:start_threshold=-46dB:start_silence=0.02,"
                 "areverse,silenceremove=start_periods=1:start_threshold=-46dB:start_silence=0.04,areverse")
        for item in beat_map:
            i = item["beat_idx"]
            dst = os.path.join(AUD, f"{i + 1:03d}.wav")
            pcm_parts = []
            clauses_meta = []
            clauses_txt = item.get("clauses", [])
            for k, s_idx in enumerate(item["srt_indices"]):
                src = _find_tts_clip(s_idx)
                if not os.path.exists(src):
                    raise SystemExit(f"missing clause TTS {src}")
                c_wav = os.path.join(AUD, f"cl_{s_idx:04d}.wav")
                if not os.path.exists(c_wav) or os.path.getmtime(c_wav) < os.path.getmtime(src):
                    run([FF, "-y", "-i", src, "-af", af_cl, "-ar", "48000", "-ac", "1", c_wav])
                with wave.open(c_wav, "rb") as wi:
                    c_pcm = wi.readframes(wi.getnframes())
                pcm_parts.append(c_pcm)
                c_dur = len(c_pcm) / (2.0 * 48000.0)
                c_pause = (clause_pause_samples / 48000.0) if k < len(item["srt_indices"]) - 1 else 0.0
                if k < len(item["srt_indices"]) - 1:
                    pcm_parts.append(b"\x00\x00" * clause_pause_samples)
                clauses_meta.append({
                    "txt": clauses_txt[k] if k < len(clauses_txt) else "",
                    "dur": round(c_dur, 4),
                    "pause": round(c_pause, 4),
                })
            with wave.open(dst, "wb") as wo:
                wo.setnchannels(1); wo.setsampwidth(2); wo.setframerate(48000)
                wo.writeframes(b"".join(pcm_parts))
            info.append({"i": i, "wav": dst, "dur": round(wav_dur(dst), 3), "clauses": clauses_meta})
    else:
        for i in range(len(BEATS)):
            src = _find_tts_clip(m_intro + i + 1)
            dst = os.path.join(AUD, f"{i + 1:03d}.wav")
            if not os.path.exists(src):
                raise SystemExit(f"missing TTS {src}")
            if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
                af = ("silenceremove=start_periods=1:start_threshold=-48dB:start_silence=0.03,"
                      "areverse,silenceremove=start_periods=1:start_threshold=-48dB:start_silence=0.06,areverse")
                run([FF, "-y", "-i", src, "-af", af, "-ar", "48000", "-ac", "1", dst])
            info.append({"i": i, "wav": dst, "dur": round(wav_dur(dst), 3)})
    json.dump(info, open(os.path.join(WORK, "beats_audio.json"), "w"), indent=1)
    tot = sum(x["dur"] for x in info) + PAUSE * len(info)
    print(f"audio: {m_intro} intro lines + {len(info)} beats, review {tot / 60:.2f} min")
    return info


# ---------------------------------------------------------------- plan
def load_exclusions():
    subs = json.load(open(os.path.join(SHARED_WORK, "srt_condensed.json"), encoding="utf-8"))
    ex = []
    for st, en, tx in subs:
        if any(k in tx for k in ("待续", "法续", "佳续", "未完", "剧终", "完结")):
            ex.append((st - 2.0, en + 1.5))
    if os.path.exists(SRT_PATH):
        raw = open(SRT_PATH, encoding="utf-8", errors="ignore").read()
        for blk in re.split(r"\n\s*\n", raw.strip()):
            ls = [x.strip() for x in blk.splitlines() if x.strip()]
            if len(ls) >= 2:
                m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", ls[1] if ls[0].isdigit() else ls[0])
                if m:
                    g = [int(x) for x in m.groups()]
                    t0 = g[0]*3600 + g[1]*60 + g[2] + g[3]/1000.0
                    t1 = g[4]*3600 + g[5]*60 + g[6] + g[7]/1000.0
                    txt = "".join(ls[2:] if ls[0].isdigit() else ls[1:])
                    if any(k in txt for k in ("待续", "法续", "佳续", "未完", "剧终", "完结")) or (len(txt) <= 4 and "续" in txt):
                        ex.append((t0 - 2.2, t1 + 1.5))
    return ex


def subtract(intervals, cuts):
    res = []
    for a, b in intervals:
        segs = [(a, b)]
        for c, d in cuts:
            nxt = []
            for x, y in segs:
                if d <= x or c >= y:
                    nxt.append((x, y))
                else:
                    if c > x:
                        nxt.append((x, c))
                    if d < y:
                        nxt.append((d, y))
            segs = nxt
        res.extend(segs)
    return res


def pieces_for(windows, shots, excl, used, min_len=1.0):
    out = []
    for wa, wb in windows:
        for sa, sb in shots:
            a, b = max(sa + 0.07, wa), min(sb - 0.07, wb)
            if b - a >= min_len:
                out.append((a, b))
    out = subtract(out, excl)
    out = [p for p in out if p[1] - p[0] >= min_len]
    fresh = [p for p in subtract(out, used) if p[1] - p[0] >= min_len]
    return out, fresh


def choose(pieces, D, seg_max=3.6):
    """Pick segments (a, b, speed) from ordered pieces to fill D seconds."""
    L = sum(b - a for a, b in pieces)
    if L <= 0:
        return None
    if L <= D * 1.02:
        speed = max(L / D, 0.62)
        segs = [(a, b, speed) for a, b in pieces]
        got = L / speed
        k = 0
        while got < D - 0.02:
            a, b = pieces[k % len(pieces)]
            segs.append((a, b, speed))
            got += (b - a) / speed
            k += 1
        return segs
    subs = []
    for a, b in pieces:
        n = max(1, math.ceil((b - a) / (seg_max + 1.0)))
        step = (b - a) / n
        for j in range(n):
            subs.append((a + j * step, a + (j + 1) * step))
    caps = [min(b - a, seg_max) for a, b in subs]
    pick = None
    for k in range(1, len(subs) + 1):
        idx = sorted(set(round((j + 0.5) * len(subs) / k - 0.5) for j in range(k)))
        if sum(caps[i] for i in idx) >= D:
            pick = idx
            break
    if pick is None:
        pick = list(range(len(subs)))
        caps = [b - a for a, b in subs]
    lens = [caps[i] for i in pick]
    excess = sum(lens) - D
    while excess > 1e-3:
        room = [max(l - 0.9, 0) for l in lens]
        tr = sum(room)
        if tr <= 1e-6:
            break
        f = min(1.0, excess / tr)
        lens = [l - r * f for l, r in zip(lens, room)]
        excess = sum(lens) - D
    segs = []
    for i, l in zip(pick, lens):
        a, b = subs[i]
        mid = (a + b) / 2
        s = max(a, mid - l / 2)
        segs.append((s, min(b, s + l), 1.0))
    tot = sum(e - s for s, e, _ in segs)
    if tot < D - 0.02:
        sp = max(tot / D, 0.62)
        segs = [(s, e, sp) for s, e, _ in segs]
    return segs


def _expected_y_zoomed(t):
    if IS_LANDSCAPE:
        return (min(int(H * 0.74), max(0, BAND_Y - 10)),
                max(int(H * 0.96), min(H, BAND_Y + BAND_H + 10)))
    return (min(int(H * 0.643), max(0, BAND_Y - 10)),
            max(int(H * 0.843), min(H, BAND_Y + BAND_H + 10)))


def _detect_sub_zoomed(zimg, t):
    ya, yb = _expected_y_zoomed(t)
    x_margin = 12
    roi = zimg[ya:yb, x_margin:W - x_margin]
    g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    white = (g > 195).astype(np.uint8)
    dark = cv2.dilate((g < 95).astype(np.uint8), np.ones((7, 7), np.uint8))
    edge = white & dark
    n, lab, stats, _ = cv2.connectedComponentsWithStats(edge, 8)
    valid = np.zeros_like(edge)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if 4 <= area <= 3500 and w < 150 and h < 125:
            valid[lab == i] = 1
    prof = valid.sum(1)
    ys = np.where(prof > 5)[0]
    if len(ys) < 7:
        return None
    groups = np.split(ys, np.where(np.diff(ys) > 18)[0] + 1)
    gbest = max(groups, key=len)
    if len(gbest) < 9 or len(gbest) > 220:
        return None
    y0, y1 = int(gbest[0]) + ya, int(gbest[-1]) + ya
    sub_slice = valid[gbest[0]:gbest[-1] + 1, :]
    xs = np.where(sub_slice.sum(0) > 1)[0]
    if len(xs) < 8:
        return None
    x0, x1 = int(xs[0]) + x_margin, int(xs[-1]) + x_margin
    return (x0, y0, x1, y1)


def detect_all_seg_boxes(plan):
    """Multi-threaded detection of tight 2D subtitle bounding box for every segment in plan."""
    zw, zh = round(W * ZOOM / 2) * 2, round(H * ZOOM / 2) * 2
    cx, cy = (zw - W) // 2, (zh - H) // 2

    srt_lines = []
    srt_p = SRT_PATH
    if os.path.exists(srt_p):
        raw_srt = open(srt_p, encoding="utf-8", errors="ignore").read()
        for blk in re.split(r"\n\s*\n", raw_srt.strip()):
            ls = [x.strip() for x in blk.splitlines() if x.strip()]
            if len(ls) >= 2:
                m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", ls[1] if ls[0].isdigit() else ls[0])
                if m:
                    g = [int(x) for x in m.groups()]
                    t0 = g[0]*3600 + g[1]*60 + g[2] + g[3]/1000.0
                    t1 = g[4]*3600 + g[5]*60 + g[6] + g[7]/1000.0
                    txt = "\n".join(ls[2:] if ls[0].isdigit() else ls[1:])
                    srt_lines.append((t0, t1, txt))

    tasks = []
    for p in plan:
        for k, s in enumerate(p["segs"]):
            tasks.append((p["i"], k, s[0], s[1]))

    def worker(chunk):
        cap = cv2.VideoCapture(SRC)
        out = []
        for bi, sk, a, b in chunk:
            boxes = []
            for frac in (0.08, 0.22, 0.36, 0.50, 0.64, 0.78, 0.92):
                t = a + (b - a) * frac
                cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000.0)
                ok, img = cap.read()
                if ok and img is not None:
                    zimg = cv2.resize(img, (zw, zh), interpolation=cv2.INTER_LINEAR)[cy:cy + H, cx:cx + W]
                    bx = _detect_sub_zoomed(zimg, t)
                    if bx is not None:
                        boxes.append(bx)
            max_ch = 0
            for t0, t1, txt in srt_lines:
                if t1 >= a - 0.12 and t0 <= b + 0.12:
                    for l in txt.splitlines():
                        max_ch = max(max_ch, len(l.strip()))
            out.append((bi, sk, a, b, boxes, max_ch))
        cap.release()
        return out

    n_workers = 8
    chunks = [tasks[i::n_workers] for i in range(n_workers)]
    raw_res = []
    with ThreadPoolExecutor(n_workers) as ex:
        for res in ex.map(worker, chunks):
            raw_res.extend(res)
    raw_res.sort(key=lambda x: (x[0], x[1]))

    # Collect valid (t_mid, y0, y1) anchors from detected boxes for clean vertical interpolation
    y_anchors = []
    for bi, sk, a, b, boxes, max_ch in raw_res:
        if boxes:
            y0 = int(np.median([b_[1] for b_ in boxes]))
            y1 = int(np.median([b_[3] for b_ in boxes]))
            if y1 - y0 >= 38:
                y_anchors.append(((a + b) * 0.5, y0, y1))

    def interp_y(t_mid):
        if not y_anchors:
            return (BAND_Y + 25, BAND_Y + min(95, BAND_H - 25))
        nearest = min(y_anchors, key=lambda x: abs(x[0] - t_mid))
        return (nearest[1], nearest[2])

    char_px = 54 if IS_LANDSCAPE else 72
    for bi, sk, a, b, boxes, max_ch in raw_res:
        if boxes or max_ch > 0:
            if boxes:
                x0 = min(b_[0] for b_ in boxes)
                y0 = int(np.median([b_[1] for b_ in boxes]))
                x1 = max(b_[2] for b_ in boxes)
                y1 = int(np.median([b_[3] for b_ in boxes]))
                if y1 - y0 < 56:
                    ny0, ny1 = interp_y((a + b) * 0.5)
                    y0 = min(y0, ny0)
                    y1 = max(y1, ny1)
            else:
                y0, y1 = interp_y((a + b) * 0.5)
                x0, x1 = W // 2 - 120, W // 2 + 120
            est_w = min(W, max_ch * char_px)
            if est_w > (x1 - x0):
                x_mid = (x0 + x1) // 2
                x0 = max(0, x_mid - est_w // 2)
                x1 = min(W, x_mid + est_w // 2)
            pad_x, pad_y = 66, 24
            bx0 = 0 if (x0 - pad_x <= 36) else ((x0 - pad_x) // 2) * 2
            bx1 = W if (x1 + pad_x >= W - 36) else ((x1 + pad_x + 1) // 2) * 2
            by0 = max(0, ((y0 - pad_y) // 2) * 2)
            by1 = min(H, ((y1 + pad_y + 1) // 2) * 2)
            box = [int(bx0), int(by0), int(bx1 - bx0), int(by1 - by0)]
        else:
            box = None
        s = list(plan[bi]["segs"][sk][:3])
        s.append(box)
        plan[bi]["segs"][sk] = s


def compute_intro_dur():
    """Compute exact frame-aligned duration of INTRO_DUB + 0.55s freeze transition."""
    if not INTRO_DUB:
        return 0.0
    intro_aud_p = os.path.join(WORK, "intro_audio.json")
    if os.path.exists(intro_aud_p):
        intro_info = json.load(open(intro_aud_p))
    else:
        intro_info = []
        for i in range(len(INTRO_DUB)):
            wp = os.path.join(AUD, f"intro_{i + 1:03d}.wav")
            d = round(wav_dur(wp), 3) if os.path.exists(wp) else 0.0
            intro_info.append({"idx": i, "wav": wp, "dur": d})
    blocks = []
    for idx, (blk_id, src_ts, sfx_lead, post_pause, txt) in enumerate(INTRO_DUB):
        if not blocks or blocks[-1]["blk_id"] != blk_id:
            blocks.append({"blk_id": blk_id, "items": []})
        blocks[-1]["items"].append((idx, float(sfx_lead), float(post_pause)))
    t_cur = 0.0
    for blk in blocks:
        dur_blk = sum(sfx + (intro_info[idx]["dur"] if idx < len(intro_info) else 0.0) + pause
                      for idx, sfx, pause in blk["items"])
        n_frames = max(1, round(dur_blk * FPS))
        t_cur += n_frames / FPS
    n_tr = max(1, round(0.55 * FPS))
    t_cur += n_tr / FPS
    return round(t_cur, 4)


def choose_for_windows(windows, D, clean, shots, excl, used, seg_max=3.6):
    """Choose footage segments for a beat. When multiple comma-separated sub-windows
    are specified (e.g. 'a-b,c-d' for 2 distinct actions in one beat), guarantees
    chronological footage from EVERY sub-window via water-filling allocation."""
    tot = lambda ps: sum(b - a for a, b in ps)
    if len(windows) <= 1:
        allc, freshc = pieces_for(windows, clean, excl, used)
        alls, fresh_s = pieces_for(windows, shots, excl, used)
        for cand in (freshc, allc, fresh_s, alls):
            if tot(cand) >= D * 0.75:
                use = cand
                break
        else:
            use = max((freshc, allc, fresh_s, alls), key=tot)
        return choose(use, D, seg_max=seg_max)

    target_each = D / len(windows)
    sub_pools = []
    local_used = list(used)
    for w in windows:
        allc, freshc = pieces_for([w], clean, excl, local_used)
        alls, fresh_s = pieces_for([w], shots, excl, local_used)
        for cand in (freshc, allc, fresh_s, alls):
            if tot(cand) >= max(1.8, target_each * 0.75):
                use_w = cand
                break
        else:
            use_w = max((freshc, allc, fresh_s, alls), key=tot)
        av = tot(use_w)
        if av >= 1.0:
            sub_pools.append((use_w, av))

    if len(sub_pools) <= 1:
        allc, freshc = pieces_for(windows, clean, excl, used)
        alls, fresh_s = pieces_for(windows, shots, excl, used)
        for cand in (freshc, allc, fresh_s, alls):
            if tot(cand) >= D * 0.75:
                use = cand
                break
        else:
            use = max((freshc, allc, fresh_s, alls), key=tot)
        return choose(use, D, seg_max=seg_max)

    k = len(sub_pools)
    tot_avail = sum(av for _, av in sub_pools)
    if tot_avail <= D * 1.02:
        alloc = [D * (av / tot_avail) for _, av in sub_pools]
    else:
        caps = [av * 0.96 for _, av in sub_pools]
        if sum(caps) < D:
            caps = [av for _, av in sub_pools]
        alloc = [0.0] * k
        rem = D
        active = list(range(k))
        while rem > 1e-4 and active:
            share = rem / len(active)
            next_active = []
            used_now = 0.0
            for idx in active:
                add = min(share, caps[idx] - alloc[idx])
                alloc[idx] += add
                used_now += add
                if caps[idx] - alloc[idx] > 1e-4:
                    next_active.append(idx)
            rem -= used_now
            if used_now <= 1e-6:
                break
            active = next_active

    segs = []
    for (use_w, _), d_w in zip(sub_pools, alloc):
        if d_w <= 0.05:
            continue
        part = choose(use_w, d_w, seg_max=seg_max)
        if part:
            segs.extend(part)
    return segs or None


def stage_plan(info, skip_anchor_check=False, allow_no_evidence=False):
    if REQUIRE_ANCHOR_CHECK and not skip_anchor_check:
        import verify_anchors as _va
        errs, _, _ = _va.verify_current_episode(
            script_path=SCRIPT_PATH,
            srt_path=SRT_PATH if os.path.exists(SRT_PATH) else None,
            video_path=SRC if os.path.exists(SRC) else None,
            work_dir=WORK,
            shared_work_dir=SHARED_WORK,
            lang=LANG,
            strict_evidence=not allow_no_evidence,
            verbose=True,
        )
        if errs:
            raise SystemExit(
                f"ABORTED stage_plan [{LANG}]: {len(errs)} scene-alignment error(s) found by verify_anchors.py! "
                f"Fix {os.path.basename(SCRIPT_PATH)} first."
            )
    shots = json.load(open(os.path.join(SHARED_WORK, "shots.json")))
    flags_p = os.path.join(SHARED_WORK, "shot_flags.json")
    clean = shots
    if os.path.exists(flags_p):
        flags = json.load(open(flags_p))
        clean = [s for s, f in zip(shots, flags) if not any(x[0] >= 1500 for x in f)]
        print(f"shots: {len(shots)}, without overlay text: {len(clean)}")
    excl = load_exclusions()
    used = []
    plan = []
    intro_dur = compute_intro_dur()
    json.dump({"intro_dur": intro_dur}, open(os.path.join(WORK, "intro_meta.json"), "w", encoding="utf-8"), indent=1)
    t_timeline = intro_dur
    for (spec, text), ai in zip(BEATS, info):
        D = ai["dur"] + PAUSE
        nfr = round(D * FPS)
        D = nfr / FPS
        windows = parse_windows(spec)
        segs = choose_for_windows(windows, D, clean, shots, excl, used)
        if not segs:
            raise SystemExit(f"no visuals for beat {ai['i'] + 1}: {spec}")
        used.extend((a, b) for a, b, _ in segs)
        sp_exp = EXPORT_SPEED if EXPORT_SPEED and EXPORT_SPEED > 0 else 1.0
        plan.append({"i": ai["i"], "dur": D, "frames": nfr, "wav": ai["wav"], "audio_dur": ai["dur"],
                     "start_sec": round(t_timeline / sp_exp, 3), "end_sec": round((t_timeline + D) / sp_exp, 3),
                     "text": text, "clauses": ai.get("clauses"), "segs": [list(s) for s in segs]})
        t_timeline += D
    if HAS_HARDSUB:
        print("detecting tight 2D subtitle boxes per segment...", flush=True)
        detect_all_seg_boxes(plan)
    json.dump(plan, open(os.path.join(WORK, "plan.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    slow = [p["i"] + 1 for p in plan if any(s[2] < 0.95 for s in p["segs"])]
    print(f"plan ok (intro_dur={intro_dur:.2f}s); beats with slow-motion fill: {slow}")
    return plan


# ---------------------------------------------------------------- render beats
def vchain():
    zw, zh = round(W * ZOOM / 2) * 2, round(H * ZOOM / 2) * 2
    return (f"scale={zw}:{zh}:flags=lanczos,crop={W}:{H}:{(zw - W) // 2}:{(zh - H) // 2},setsar=1")


def render_beat(p, force=False):
    out = os.path.join(SEG, f"{p['i'] + 1:03d}.mp4")
    is_first = (p["i"] == 0)
    is_last = (p["i"] == len(BEATS) - 1)
    sig = json.dumps([p["segs"], p["frames"], ZOOM, ORIG_VOL, "tight2d_v3", is_first, is_last])
    sigf = out + ".sig"
    if not force and os.path.exists(out) and os.path.exists(sigf) and open(sigf).read() == sig:
        return out
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error"]
    fc = []
    n = len(p["segs"])
    for k, seg in enumerate(p["segs"]):
        a, b, sp = seg[0], seg[1], seg[2]
        cmd += ["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", SRC]
    # Add 2D feathered mask input at index n and 1D mask at index n+1
    cmd += ["-loop", "1", "-i", MASK_2D, "-loop", "1", "-i", MASK_1D]

    for k, seg in enumerate(p["segs"]):
        a, b, sp = seg[0], seg[1], seg[2]
        box = seg[3] if len(seg) > 3 else None
        vf = f"[{k}:v]{vchain()},fps={FPS_NUM}/{FPS_DEN}"
        if sp < 0.999:
            vf += f",setpts=PTS/{sp:.4f}"
        vf += ",setpts=PTS-STARTPTS"
        if HAS_HARDSUB and box is not None:
            bx, by, bw, bh = box
            lr = max(8, min(32, bw // 4 - 1, bh // 3 - 1))
            cr = max(4, min(16, bw // 8 - 1, bh // 6 - 1))
            m_idx = (n + 1) if bw >= W else n
            fc.append(f"{vf},split[vb{k}][vt{k}]")
            fc.append(f"[{m_idx}:v]format=gray,scale={bw}:{bh}[mk{k}]")
            fc.append(f"[vt{k}]crop={bw}:{bh}:{bx}:{by},"
                      f"boxblur=luma_radius={lr}:luma_power=3:chroma_radius={cr}:chroma_power=2,"
                      f"format=yuva420p[bl0_{k}];[bl0_{k}][mk{k}]alphamerge[bl{k}];"
                      f"[vb{k}][bl{k}]overlay={bx}:{by}:shortest=1,format=yuv420p[v{k}]")
        else:
            fc.append(f"{vf},format=yuv420p[v{k}]")

    v_concat = "".join(f"[v{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0,tpad=stop_mode=clone:stop_duration=2"
    if is_first:
        v_concat += ",fade=t=in:st=0:d=0.5"
    if is_last:
        v_concat += f",fade=t=out:st={max(0.0, p['dur'] - 1.2):.2f}:d=1.2"
    fc.append(v_concat + ",format=yuv420p[vo]")

    cmd += ["-filter_complex", ";".join(fc), "-map", "[vo]", "-an",
            "-frames:v", str(p["frames"]), "-t", f"{p['dur']:.4f}", "-r", f"{FPS_NUM}/{FPS_DEN}",
            *VCODEC_BEAT, out]
    for attempt in range(3):  # transient NVENC/session failures: retry before giving up
        try:
            run(cmd)
            break
        except SystemExit:
            if attempt == 2:
                print(f"beat {p['i'] + 1}: render failed 3 times", flush=True)
                raise
            import time as _t
            _t.sleep(4)
    open(sigf, "w").write(sig)
    return out


def stage_beats(plan, only=None):
    ensure_2d_mask()
    todo = [p for p in plan if only is None or p["i"] + 1 in only]
    with ThreadPoolExecutor(3) as ex:
        for k, o in enumerate(ex.map(render_beat, todo)):
            if k % 10 == 0 or k + 1 == len(todo):
                print("rendered", k + 1, "/", len(todo), flush=True)


# ---------------------------------------------------------------- subtitles
def split_chunks(text, maxlen=None):
    if maxlen is None:
        maxlen = 82 if IS_LANDSCAPE else 58
    parts = re.split(r"(?<=[,.:;?!])\s+", text.strip())
    chunks = []
    cur = ""
    for p in parts:
        if not cur:
            cur = p
        elif len(cur) + 1 + len(p) <= maxlen:
            cur += " " + p
        else:
            chunks.append(cur)
            cur = p
    if cur:
        chunks.append(cur)
    res = []
    for c in chunks:
        while len(c) > maxlen + 12:
            cut = c.rfind(" ", 0, maxlen)
            res.append(c[:cut])
            c = c[cut + 1:]
        res.append(c)
    return res


def wrap2(c, maxline=None):
    if maxline is None:
        maxline = 44 if IS_LANDSCAPE else 30
    if len(c) <= maxline:
        return c
    words = c.split()
    best, bi = 1e9, 1
    for i in range(1, len(words)):
        l1 = len(" ".join(words[:i])); l2 = len(" ".join(words[i:]))
        if max(l1, l2) < best:
            best, bi = max(l1, l2), i
    return " ".join(words[:bi]) + "\\N" + " ".join(words[bi:])


def ass_time(t):
    t = max(t, 0)
    h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def srt_time(t):
    ms = round(max(t, 0) * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_intro_assets():
    """Render INTRO_DUB (~30s Cold Open with short paused voice clips + 0.55s Freeze/Fade transition)."""
    if not INTRO_DUB:
        json.dump({"intro_dur": 0.0}, open(os.path.join(WORK, "intro_meta.json"), "w", encoding="utf-8"), indent=1)
        return [], b"", [], 0.0
    if HAS_HARDSUB:
        ensure_2d_mask()
    intro_aud_p = os.path.join(WORK, "intro_audio.json")
    if os.path.exists(intro_aud_p):
        intro_info = json.load(open(intro_aud_p))
    else:
        intro_info = [{"idx": i, "wav": os.path.join(AUD, f"intro_{i + 1:03d}.wav"),
                       "dur": round(wav_dur(os.path.join(AUD, f"intro_{i + 1:03d}.wav")), 3)}
                      for i in range(len(INTRO_DUB))]

    # Group by block_id preserving order
    blocks = []
    for idx, (blk_id, src_ts, sfx_lead, post_pause, txt) in enumerate(INTRO_DUB):
        if not blocks or blocks[-1]["blk_id"] != blk_id:
            blocks.append({"blk_id": blk_id, "src_s": ts(src_ts), "items": []})
        blocks[-1]["items"].append((idx, float(sfx_lead), float(post_pause), txt))

    sr = 48000
    v_files = []
    audio_chunks = []
    srt_entries = []
    t_cur = 0.0
    sw, sh = int(round(W * ZOOM / 2) * 2), int(round(H * ZOOM / 2) * 2)
    cx, cy = (sw - W) // 2, (sh - H) // 2
    vf_base = f"fps={FPS_NUM}/{FPS_DEN},scale={sw}:{sh}:flags=lanczos,crop={W}:{H}:{cx}:{cy},setsar=1"

    for b_i, blk in enumerate(blocks):
        t_blk_start = t_cur
        for idx, sfx_lead, post_pause, txt in blk["items"]:
            if sfx_lead > 0:
                need_s = round(sfx_lead * sr)
                if ORIG_VOL > 0:
                    sfx_wav = os.path.join(AUD, f"intro_sfx_{b_i}_{idx}.wav")
                    run([FF, "-y", "-hide_banner", "-loglevel", "error",
                         "-ss", f"{blk['src_s']:.3f}", "-t", f"{sfx_lead:.3f}", "-i", SRC,
                         "-af", f"volume={0.70 * ORIG_VOL:.3f},afade=t=out:st={max(0.0, sfx_lead - 0.35):.2f}:d=0.35",
                         "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", sfx_wav])
                    with wave.open(sfx_wav, "rb") as ws:
                        s_raw = ws.readframes(ws.getnframes())
                    s_raw = s_raw[:need_s * 2] + b"\x00\x00" * max(0, need_s - len(s_raw) // 2)
                else:
                    s_raw = b"\x00\x00" * need_s
                audio_chunks.append(s_raw)
                t_cur += sfx_lead

            w_item = intro_info[idx]
            d_v = w_item["dur"]
            with wave.open(w_item["wav"], "rb") as wi:
                v_raw = wi.readframes(wi.getnframes())
            need_v = round(d_v * sr)
            v_raw = v_raw[:need_v * 2] + b"\x00\x00" * max(0, need_v - len(v_raw) // 2)
            audio_chunks.append(v_raw)
            srt_entries.append((t_cur, t_cur + d_v, txt))
            t_cur += d_v

            if post_pause > 0:
                audio_chunks.append(b"\x00\x00" * round(post_pause * sr))
                t_cur += post_pause

        dur_blk = t_cur - t_blk_start
        n_frames = max(1, round(dur_blk * FPS))
        dur_exact = n_frames / FPS
        # Adjust audio chunk padding to exact frame-aligned duration
        cur_samples = sum(len(c) // 2 for c in audio_chunks)
        target_samples = round((t_blk_start + dur_exact) * sr)
        diff = target_samples - cur_samples
        if diff > 0:
            audio_chunks.append(b"\x00\x00" * diff)
        elif diff < 0 and audio_chunks:
            audio_chunks[-1] = audio_chunks[-1][:max(0, len(audio_chunks[-1]) + diff * 2)]
        t_cur = t_blk_start + dur_exact

        vp = os.path.join(SEG, f"intro_blk_{b_i + 1:02d}.mp4")
        if HAS_HARDSUB:
            by = max(0, (BAND_Y // 2) * 2)
            bh = min(H - by, ((BAND_H + 1) // 2) * 2)
            fc_intro = (
                f"[0:v]{vf_base},tpad=stop_mode=clone:stop_duration=1.0,split[vb][vt];"
                f"[1:v]format=gray,scale={W}:{bh}[mk];"
                f"[vt]crop={W}:{bh}:0:{by},boxblur=luma_radius=28:luma_power=3:chroma_radius=14:chroma_power=2,"
                f"format=yuva420p[bl0];[bl0][mk]alphamerge[bl];"
                f"[vb][bl]overlay=0:{by}:shortest=1,format=yuv420p[vo]"
            )
            run([FF, "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{blk['src_s']:.3f}", "-t", f"{dur_exact + 0.15:.3f}", "-i", SRC,
                 "-loop", "1", "-i", MASK_1D,
                 "-filter_complex", fc_intro, "-map", "[vo]",
                 "-frames:v", str(n_frames), "-an", *VCODEC_BEAT, vp])
        else:
            run([FF, "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{blk['src_s']:.3f}", "-t", f"{dur_exact + 0.15:.3f}", "-i", SRC,
                 "-vf", f"{vf_base},tpad=stop_mode=clone:stop_duration=1.0", "-frames:v", str(n_frames), "-an",
                 *VCODEC_BEAT, vp])
        v_files.append(vp)

    # 0.55s Freeze Frame + Fade-out transition (sampled from the last rendered intro block)
    d_tr = 0.55
    n_tr = max(1, round(d_tr * FPS))
    d_tr_exact = n_tr / FPS
    frame_png = os.path.join(SEG, "intro_freeze.png")
    run([FF, "-y", "-hide_banner", "-loglevel", "error",
         "-sseof", "-0.08", "-i", v_files[-1], "-frames:v", "1", frame_png])
    vp_tr = os.path.join(SEG, "intro_freeze.mp4")
    vf_loop = f"fps={FPS_NUM}/{FPS_DEN},eq=brightness=0.06:contrast=1.08,fade=t=out:st={max(0.0, d_tr_exact - 0.40):.3f}:d=0.40,format=yuv420p"
    run([FF, "-y", "-hide_banner", "-loglevel", "error",
         "-loop", "1", "-t", f"{d_tr_exact + 0.1:.3f}", "-i", frame_png,
         "-vf", vf_loop, "-frames:v", str(n_tr), "-an",
         *VCODEC_BEAT, vp_tr])
    v_files.append(vp_tr)
    t_cur += d_tr_exact
    target_tot_samples = round(t_cur * sr)
    cur_samples = sum(len(c) // 2 for c in audio_chunks)
    if target_tot_samples > cur_samples:
        audio_chunks.append(b"\x00\x00" * (target_tot_samples - cur_samples))

    json.dump({"intro_dur": round(t_cur, 4)}, open(os.path.join(WORK, "intro_meta.json"), "w", encoding="utf-8"), indent=1)
    return v_files, b"".join(audio_chunks), srt_entries, t_cur


def build_ass_and_srt(plan, ass_path, srt_path, script_path, intro_srt=None, intro_offset=0.0):
    sub_fs = 48 if IS_LANDSCAPE else 64
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Roboto,{sub_fs},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,5,2,5,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    srt_blocks = []
    idx = 1
    sp = EXPORT_SPEED if EXPORT_SPEED and EXPORT_SPEED > 0 else 1.0
    for sa, sb, txt in (intro_srt or []):
        ev.append(f"Dialogue: 0,{ass_time(sa / sp)},{ass_time(sb / sp)},Sub,,0,0,0,,{{\\an5\\pos({W // 2},{BAND_Y + BAND_H // 2})}}{wrap2(txt)}")
        srt_blocks.append(f"{idx}\n{srt_time(sa / sp)} --> {srt_time(sb / sp)}\n{txt}\n")
        idx += 1

    t0 = intro_offset
    for p in plan:
        clauses_meta = p.get("clauses")
        if clauses_meta:
            t = t0
            for cm in clauses_meta:
                cl_txt = cm.get("txt", "").strip()
                cl_dur = float(cm.get("dur", 0.0))
                cl_pause = float(cm.get("pause", 0.0))
                if cl_txt and cl_dur > 0:
                    ev.append(f"Dialogue: 0,{ass_time(t / sp)},{ass_time((t + cl_dur) / sp)},Sub,,0,0,0,,{{\\an5\\pos({W // 2},{BAND_Y + BAND_H // 2})}}{wrap2(cl_txt)}")
                    srt_blocks.append(f"{idx}\n{srt_time(t / sp)} --> {srt_time((t + cl_dur) / sp)}\n{cl_txt}\n")
                    idx += 1
                t += cl_dur + cl_pause
        else:
            chunks = split_chunks(p["text"])
            weights = [max(len(c.split()), 1) + 0.6 * len(re.findall(r"[,.:;?!]", c)) for c in chunks]
            tot = sum(weights)
            t = t0
            for c, w_ in zip(chunks, weights):
                d = p["audio_dur"] * w_ / tot
                ev.append(f"Dialogue: 0,{ass_time(t / sp)},{ass_time((t + d) / sp)},Sub,,0,0,0,,{{\\an5\\pos({W // 2},{BAND_Y + BAND_H // 2})}}{wrap2(c)}")
                srt_blocks.append(f"{idx}\n{srt_time(t / sp)} --> {srt_time((t + d) / sp)}\n{c}\n")
                idx += 1
                t += d
        t0 += p["dur"]
    open(ass_path, "w", encoding="utf-8-sig").write(head + "\n".join(ev) + "\n")
    open(srt_path, "w", encoding="utf-8").write("\n".join(srt_blocks))
    intro_txt = "\n".join(f"[INTRO {i + 1:02d}] {x[4]}" for i, x in enumerate(INTRO_DUB))
    beats_txt = "\n\n".join(f"[{p['i'] + 1:03d}] {p['text']}" for p in plan)
    open(script_path, "w", encoding="utf-8").write((intro_txt + "\n\n" if intro_txt else "") + beats_txt + "\n")
    return t0 / sp


# ---------------------------------------------------------------- final
def stage_final(plan, name=None):
    if name is None:
        name = f"review_{LANG}.mp4"
    intro_v, intro_pcm, intro_srt, intro_dur = build_intro_assets()

    # 1) concat beat videos
    lst = os.path.join(WORK, "beats_list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for vp in intro_v:
            f.write(f"file '{vp.replace(chr(92), '/')}'\n")
        for p in plan:
            bp = os.path.join(SEG, "%03d.mp4" % (p["i"] + 1)).replace("\\", "/")
            f.write(f"file '{bp}'\n")
    joined = os.path.join(WORK, "joined.mp4")
    run([FF, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", joined])

    # 2) narration track, each beat padded/trimmed to exact beat length (sample accurate, pure python)
    nar = os.path.join(WORK, "narration_full.wav")
    with wave.open(nar, "wb") as wo:
        wo.setnchannels(1); wo.setsampwidth(2); wo.setframerate(48000)
        if intro_pcm:
            wo.writeframes(intro_pcm)
        t_samples = 0
        t_exact = 0.0
        for p in plan:
            with wave.open(p["wav"]) as wi:
                assert wi.getframerate() == 48000 and wi.getnchannels() == 1 and wi.getsampwidth() == 2
                data = wi.readframes(wi.getnframes())
            t_exact += p["dur"]
            need = round(t_exact * 48000) - t_samples
            data = data[:need * 2] + b"\x00\x00" * max(0, need - len(data) // 2)
            wo.writeframes(data)
            t_samples += need

    # 3) generate ASS/SRT/script files on disk, and mux video + pure narration audio
    ass = os.path.join(WORK, f"subs_{LANG}.ass")
    srt_out = os.path.join(OUT, f"review_{LANG}.srt")
    txt_out = os.path.join(OUT, "kich_ban_review.txt" if LANG == "vi" else f"kich_ban_review_{LANG}.txt")
    total = build_ass_and_srt(plan, ass, srt_out, txt_out, intro_srt=intro_srt, intro_offset=intro_dur)
    out = os.path.join(OUT, name)
    sp = EXPORT_SPEED if EXPORT_SPEED and EXPORT_SPEED > 0 else 1.0
    if abs(sp - 1.0) > 1e-4:
        if _ffmpeg_has_filter("rubberband"):
            tempo_prefix = f"rubberband=tempo={sp:.4f}:pitch=1.0:formant=preserved,"
        else:
            tempo_prefix = f"atempo={sp:.4f},"
    else:
        tempo_prefix = ""
    gain_db = _measure_linear_gain_db(nar, target_lufs=-15.5)
    vol_flt = f"volume={gain_db:+.2f}dB," if abs(gain_db) >= 0.1 else ""
    af = (f"[1:a]{tempo_prefix}aformat=channel_layouts=stereo,"
          f"highpass=f=60,{vol_flt}alimiter=limit=-1.5dB:attack=5:release=50,"
          f"afade=t=out:st={max(0.0, total - 1.2):.2f}:d=1.2[a]")
    hwaccel_args = [] if IS_MAC else ["-hwaccel", "cuda"]
    if BURN_SUBS:
        ass_ff = ass.replace("\\", "/").replace(":", "\\:")
        fonts_ff = "/System/Library/Fonts/Supplemental" if IS_MAC else "C\\:/Windows/Fonts"
        vf = f"setpts=PTS/{sp:.4f},fps={FPS_NUM}/{FPS_DEN}," if abs(sp - 1.0) > 1e-4 else ""
        vf += f"subtitles='{ass_ff}':fontsdir='{fonts_ff}'"
        run([FF, "-y", "-hide_banner", "-loglevel", "error", *hwaccel_args, "-i", joined, "-i", nar, "-vf", vf,
             "-filter_complex", af, "-map", "0:v", "-map", "[a]",
             *VCODEC_FINAL, "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
             "-movflags", "+faststart", out])
    elif abs(sp - 1.0) > 1e-4:
        vf = f"setpts=PTS/{sp:.4f},fps={FPS_NUM}/{FPS_DEN}"
        run([FF, "-y", "-hide_banner", "-loglevel", "error", *hwaccel_args, "-i", joined, "-i", nar, "-vf", vf,
             "-filter_complex", af, "-map", "0:v", "-map", "[a]",
             *VCODEC_FINAL, "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
             "-movflags", "+faststart", out])
    else:
        # Pure video copy (no burned-in Vietnamese subs or title) + pure Vietnamese narration audio
        run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", joined, "-i", nar,
             "-filter_complex", af, "-map", "0:v", "-map", "[a]",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
             "-movflags", "+faststart", out])
    print(f"FINAL: {out}  ({total / 60:.2f} min, speed={sp:.2f}x)")
    return out


if __name__ == "__main__":
    raw_args = sys.argv[1:]
    skip_anchor = "--skip-anchor-check" in raw_args
    allow_no_ev = "--allow-no-evidence" in raw_args
    stages = []
    _i = 0
    while _i < len(raw_args):
        _a = raw_args[_i]
        if _a == "--lang" and _i + 1 < len(raw_args):
            _i += 2
        elif _a.startswith("--"):
            _i += 1
        else:
            stages.append(_a)
            _i += 1
    stages = stages or ["audio", "plan", "beats", "final"]
    if "check" in stages:
        import verify_anchors as _va
        errs, _, _ = _va.verify_current_episode(
            script_path=SCRIPT_PATH,
            srt_path=SRT_PATH if os.path.exists(SRT_PATH) else None,
            video_path=SRC if os.path.exists(SRC) else None,
            work_dir=WORK,
            shared_work_dir=SHARED_WORK,
            lang=LANG,
            strict_evidence=not allow_no_ev,
            verbose=True,
        )
        if errs:
            raise SystemExit(1)
        stages = [s for s in stages if s != "check"]
        if not stages:
            raise SystemExit(0)
    if "make_srt" in stages:
        stage_make_srt(skip_anchor_check=skip_anchor, allow_no_evidence=allow_no_ev)
        stages = [s for s in stages if s != "make_srt"]
        if not stages:
            raise SystemExit(0)
    if stages == ["audit"]:
        import verify_anchors as _va
        _va.cmd_audit(srt_path=SRT_PATH if os.path.exists(SRT_PATH) else None,
                      work_dir=WORK, shared_work_dir=SHARED_WORK, lang=LANG)
        raise SystemExit(0)
    info = stage_audio() if "audio" in stages else json.load(open(os.path.join(WORK, "beats_audio.json")))
    plan = (
        stage_plan(info, skip_anchor_check=skip_anchor, allow_no_evidence=allow_no_ev)
        if "plan" in stages
        else json.load(open(os.path.join(WORK, "plan.json"), encoding="utf-8"))
    )
    if "audit" in stages:
        import verify_anchors as _va
        _va.cmd_audit(srt_path=SRT_PATH if os.path.exists(SRT_PATH) else None,
                      work_dir=WORK, shared_work_dir=SHARED_WORK, lang=LANG)
    if "beats" in stages:
        stage_beats(plan)
    if "final" in stages:
        stage_final(plan)
