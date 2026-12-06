"""Flag shots that contain burned-in overlay text (name cards, location captions,
'to be continued' cards) OUTSIDE the subtitle band. Output: work/shot_flags.json

Uses hardware-accelerated ffmpeg NVDEC sequential grayscale pipe (av1_cuvid /
h264_cuvid / hevc_cuvid / vp9_cuvid) when available so even 4-hour 2K AV1 files
complete in ~3-4 minutes instead of hours, with automatic OpenCV fallback.
"""
import cv2, glob, json, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
inp_dir = os.path.join(ROOT, "input")
cands = sorted(glob.glob(os.path.join(inp_dir, "*.mp4")))
SRC = (
    os.path.join(inp_dir, "1.mp4")
    if os.path.exists(os.path.join(inp_dir, "1.mp4"))
    else (cands[0] if cands else os.path.join(ROOT, "1.mp4"))
)
WORK = os.path.join(ROOT, "work")
shots = json.load(open(os.path.join(WORK, "shots.json")))

meta_p = os.path.join(WORK, "video_meta.json")
if os.path.exists(meta_p):
    meta = json.load(open(meta_p))
    src_w = int(meta.get("src_w") or 1080)
    src_h = int(meta.get("src_h") or 1920)
    src_dur = float(meta.get("duration") or 0.0)
    SUB_Y0, SUB_Y1 = int(meta["sub_y0"]), int(meta["sub_y1"])
else:
    cap = cv2.VideoCapture(SRC)
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or 1080
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 1920
    fps_tmp = cap.get(cv2.CAP_PROP_FPS) or 30.0
    src_dur = (cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps_tmp) if fps_tmp else 0.0
    cap.release()
    SUB_Y0, SUB_Y1 = (1235, 1585) if src_h > 1200 else (int(src_h * 0.75), int(src_h * 0.95))


def _find_bin(name):
    win = os.path.join(ROOT, "tools", f"{name}.exe")
    mac = os.path.join(ROOT, "tools", name)
    if os.name == "nt" and os.path.exists(win):
        return win
    if os.path.exists(mac):
        return mac
    return shutil.which(name) or name


FFMPEG = _find_bin("ffmpeg")
FFPROBE = _find_bin("ffprobe")


def score_gray(g):
    if float(g.mean()) < 3.5:
        return 99999, 999  # reject solid pitch-black splice gaps / tail padding
    white = (g > 230).astype(np.uint8)
    dark = cv2.dilate((g < 45).astype(np.uint8), np.ones((5, 5), np.uint8))
    edge = white & dark
    edge[SUB_Y0:SUB_Y1] = 0
    # text strokes: many small edge blobs; ignore huge regions
    _, _, stats, _ = cv2.connectedComponentsWithStats(edge, 8)
    small = [s[4] for s in stats[1:] if 8 <= s[4] <= 1500 and s[2] < 120 and s[3] < 120]
    return int(sum(small)), len(small)


def score(img):
    return score_gray(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))


if len(sys.argv) > 1:  # test mode: times
    cap = cv2.VideoCapture(SRC)
    for t in sys.argv[1:]:
        cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000)
        ok, img = cap.read()
        print(t, score(img) if ok and img is not None else None)
    cap.release()
    raise SystemExit


def _probe_codec():
    try:
        out = subprocess.check_output(
            [
                FFPROBE, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1",
                SRC,
            ],
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
        return out.decode("utf-8", errors="ignore").strip().lower()
    except Exception:
        return ""


def _pick_cuvid_decoder(codec):
    if sys.platform == "darwin":
        return None
    cmap = {
        "av1": "av1_cuvid",
        "h264": "h264_cuvid",
        "hevc": "hevc_cuvid",
        "vp9": "vp9_cuvid",
    }
    dec = cmap.get(codec)
    if not dec:
        return None
    # Quick sanity probe on first 0.2s
    try:
        r = subprocess.run(
            [
                FFMPEG, "-hide_banner", "-loglevel", "error",
                "-c:v", dec, "-t", "0.2", "-i", SRC,
                "-vf", "fps=2,format=gray", "-f", "null", "-",
            ],
            capture_output=True,
            timeout=20,
        )
        if r.returncode == 0:
            return dec
    except Exception:
        pass
    return None


def _run_ffmpeg_pipe(decoder):
    t0_all = time.time()
    sample_fps = 2.0  # 0.5s grid; covers every shot >= 0.5s with exact 25%/75% sampling
    dur = src_dur if src_dur > 0 else max((b for _, b in shots), default=0.0)
    # 2 parallel NVDEC engines saturate RTX 40xx cleanly without VRAM/CPU thrashing
    n_workers = 2 if (decoder or src_h >= 1440) else 4
    chunk_dur = max(10.0, dur / n_workers)

    # Partition shots cleanly into contiguous time chunks
    buckets = [[] for _ in range(n_workers)]
    for idx, (a, b) in enumerate(shots):
        mid = 0.5 * (a + b)
        bi = min(n_workers - 1, max(0, int(mid / chunk_dur)))
        buckets[bi].append((idx, a, b))

    fsize = src_w * src_h

    def _chunk_worker(bi):
        items = buckets[bi]
        if not items:
            return {}
        t_start = max(0.0, int(min(a for _, a, _ in items)))
        t_end = max(b for _, _, b in items) + 1.0
        t_len = max(1.0, t_end - t_start)

        targets = []
        needed = set()
        for idx, a, b in items:
            t1 = a + (b - a) * 0.25
            t2 = a + (b - a) * 0.75
            k1 = max(0, int(round((t1 - t_start) * sample_fps)))
            k2 = max(0, int(round((t2 - t_start) * sample_fps)))
            targets.append((idx, k1, k2))
            needed.add(k1)
            needed.add(k2)

        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error"]
        if decoder:
            cmd += ["-c:v", decoder]
        cmd += [
            "-ss", f"{t_start:.3f}",
            "-t", f"{t_len:.3f}",
            "-i", SRC,
            "-vf", f"fps={sample_fps},format=gray",
            "-f", "rawvideo",
            "pipe:1",
        ]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=fsize * 4)
        scores = {}
        frame_idx = 0
        last_k = -1
        while True:
            chunks_b = []
            rem = fsize
            while rem > 0:
                part = p.stdout.read(rem)
                if not part:
                    break
                chunks_b.append(part)
                rem -= len(part)
            if rem > 0:
                break
            buf = chunks_b[0] if len(chunks_b) == 1 else b"".join(chunks_b)
            if frame_idx in needed:
                g = np.frombuffer(buf, dtype=np.uint8).reshape((src_h, src_w))
                scores[frame_idx] = score_gray(g)
                last_k = frame_idx
            frame_idx += 1
        err = p.stderr.read().decode("utf-8", errors="ignore")
        p.wait()
        if p.returncode != 0 or frame_idx == 0:
            raise RuntimeError(f"ffmpeg chunk {bi} failed (rc={p.returncode}, frames={frame_idx}): {err[-400:]}")

        res = {}
        max_k = frame_idx - 1
        for idx, k1, k2 in targets:
            sc = []
            for k in (k1, k2):
                kk = min(k, max_k)
                if kk in scores:
                    sc.append(scores[kk])
                elif last_k >= 0 and last_k in scores:
                    sc.append(scores[last_k])
            res[idx] = sc
        print(
            f"[overlay_text] chunk {bi + 1}/{n_workers} done ({len(items)} shots, "
            f"{frame_idx} frames, {time.time() - t0_all:.1f}s)",
            flush=True,
        )
        return res

    combined = {}
    with ThreadPoolExecutor(max_workers=n_workers) as ex:
        for part in ex.map(_chunk_worker, range(n_workers)):
            combined.update(part)

    return [combined.get(i, []) for i in range(len(shots))]


def _run_cv2_fallback():
    n_workers = min(4 if src_h >= 1440 else 8, max(1, len(shots) // 100))
    step = (len(shots) + n_workers - 1) // n_workers
    chunks = [(i, shots[i : i + step]) for i in range(0, len(shots), step)]

    def _worker(chunk):
        idx_start, sub_shots = chunk
        c = cv2.VideoCapture(SRC)
        out = []
        for a, b in sub_shots:
            sc = []
            for f in (0.25, 0.75):
                c.set(cv2.CAP_PROP_POS_MSEC, (a + (b - a) * f) * 1000)
                ok, img = c.read()
                if ok and img is not None:
                    sc.append(score(img))
            out.append(sc)
        c.release()
        return idx_start, out

    flags = []
    with ThreadPoolExecutor(n_workers) as ex:
        for _, part in sorted(ex.map(_worker, chunks), key=lambda x: x[0]):
            flags.extend(part)
    return flags


t_start = time.time()
codec = _probe_codec()
dec = _pick_cuvid_decoder(codec)
print(f"[overlay_text] shots={len(shots)} | {src_w}x{src_h} | codec={codec} | decoder={dec or 'ffmpeg-sw'}", flush=True)
try:
    flags = _run_ffmpeg_pipe(dec)
except Exception as exc:
    print(f"[overlay_text] ffmpeg pipe failed ({exc}), falling back to cv2...", flush=True)
    flags = _run_cv2_fallback()

json.dump(flags, open(os.path.join(WORK, "shot_flags.json"), "w"))
print(f"done {len(flags)} in {time.time() - t_start:.1f}s", flush=True)
