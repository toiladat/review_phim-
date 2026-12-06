# -*- coding: utf-8 -*-
"""Mandatory scene-alignment verification & audit tool for review_tool.

Guarantees every episode's INTRO_DUB and BEATS windows are anchored to the REAL
source SRT/ASR timeline (preventing mechanical uniform-interval drift like the
Episode 25 incident) and provides post-plan footage-vs-SRT audit reports.

Commands:
  python pipeline/verify_anchors.py check [--allow-no-evidence]
      Validate pipeline/script_beats.py against input/*.srt (+ work/asr.json,
      work/shots.json, work/shot_flags.json, work/beats_audio.json).
      Exits non-zero if any alignment, uniformity, coverage, or text error exists.

  python pipeline/verify_anchors.py srt START END
      Print real SRT/ASR lines between START and END (h:mm:ss).

  python pipeline/verify_anchors.py grep KW1 [KW2 ...]
      Search real SRT/ASR lines matching any keyword (up to 80 hits).

  python pipeline/verify_anchors.py suggest BEAT_N [TOP]
      Rank SRT/ASR timestamps for beat N using Hán-Việt bigram TF-IDF overlap.

  python pipeline/verify_anchors.py sheet TIME
      Print the work/sheets/sheet_*.jpg path covering timestamp TIME (h:mm:ss).

  python pipeline/verify_anchors.py audit [FROM] [TO] [--flagged] [--out PATH]
      After `assemble.py plan`, compare every beat's narration text against the
      actual Chinese SRT/ASR lines under the footage segments chosen in plan.json.
"""
from __future__ import annotations

import ast
import glob
import importlib.util
import io
import json
import math
import os
import re
import statistics
import sys
import tokenize
import unicodedata

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_WORK = os.path.join(ROOT, "work")
DEFAULT_SCRIPT = os.path.join(ROOT, "pipeline", "script_beats.py")
HANVIET_MAP_PATH = os.path.join(ROOT, "tools", "hanviet_map.json")

# Speaking rates (before 1.1x export):
#   vi: VieNeu-TTS-v3-Turbo ("Ngọc Huyền") ~0.21 s/syllable
#   es: Microsoft Edge-TTS ("es-MX-DaliaNeural", rate +0%) ~0.36 s/word
SEC_PER_WORD_BY_LANG = {"vi": 0.21, "es": 0.36}
SEC_PER_WORD = SEC_PER_WORD_BY_LANG["vi"]
BEAT_PAUSE = 0.14

FORBIDDEN_RE = re.compile(r'[:;0-9"\'()\u4e00-\u9fff]')
FORBIDDEN_ES_BEATS_RE = re.compile(r'[:;0-9"\'()—–\u4e00-\u9fff]')  # also disallow dialogue em-dash in ES 3rd-person narration
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def lang_paths(lang: str = "vi", root: str = ROOT) -> tuple[str, str, str]:
    """Return (script_path, lang_work_dir, shared_work_dir) for a language ('vi' or 'es')."""
    lang = (lang or "vi").strip().lower()
    shared_work = os.path.join(root, "work")
    if lang == "vi":
        return os.path.join(root, "pipeline", "script_beats.py"), shared_work, shared_work
    return os.path.join(root, "pipeline", f"script_beats_{lang}.py"), os.path.join(shared_work, lang), shared_work
TS_RE = re.compile(r"\b(\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)\b")
EXCL_KEYS = ("待续", "法续", "佳续", "未完", "剧终", "完结")

_HV_CACHE: dict | None = None
_HV_FIX = {
    "婚": ["hôn"], "离": ["ly", "li"], "苏": ["tô"], "旭": ["húc"],
    "张": ["trương"], "陈": ["trần"], "刘": ["lưu"], "赵": ["triệu"],
    "周": ["chu"], "孙": ["tôn"], "沈": ["thẩm"], "顾": ["cố"], "陆": ["lục"],
}


def _find_input(ext: str, default_name: str, root: str = ROOT) -> str:
    inp_dir = os.path.join(root, "input")
    p1 = os.path.join(inp_dir, default_name)
    if os.path.exists(p1):
        return p1
    cands = sorted(glob.glob(os.path.join(inp_dir, f"*.{ext}")))
    return cands[0] if cands else os.path.join(root, default_name)


def ts(s: str) -> float:
    parts = [float(x) for x in s.strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def fmt(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 3600:d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


def parse_windows(spec: str) -> list[tuple[float, float]]:
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        a, b = part.split("-")
        out.append((float(ts(a)), float(ts(b))))
    if not out:
        raise ValueError(f"empty window spec: {spec!r}")
    return out


def _strip_accents(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _hv() -> dict:
    global _HV_CACHE
    if _HV_CACHE is None:
        if os.path.exists(HANVIET_MAP_PATH):
            _HV_CACHE = json.load(open(HANVIET_MAP_PATH, encoding="utf-8"))
        else:
            _HV_CACHE = {}
        _HV_CACHE.update(_HV_FIX)
    return _HV_CACHE


def _zh_bigrams(text: str) -> set[str]:
    hv = _hv()
    chars = CJK_RE.findall(text)
    out = set()
    for i in range(len(chars) - 1):
        r1, r2 = hv.get(chars[i]), hv.get(chars[i + 1])
        if r1 and r2:
            for x in r1:
                for y in r2:
                    out.add(_strip_accents(x) + " " + _strip_accents(y))
    return out


def _vi_bigrams(text: str) -> set[str]:
    toks = [_strip_accents(t) for t in re.findall(r"\w+", text)]
    return {toks[i] + " " + toks[i + 1] for i in range(len(toks) - 1)}


def load_script_module(script_path: str = DEFAULT_SCRIPT):
    spec = importlib.util.spec_from_file_location("_verify_sb", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_inline_evidence(script_path: str = DEFAULT_SCRIPT) -> tuple[dict[int, str], dict[int, str]]:
    """Extract inline `# @ev ...` comments for each element of INTRO_DUB and BEATS.

    Returns (intro_ev, beat_ev) mapping 1-based item index -> evidence string.
    Supports `# @ev ...` on the same line(s) as the tuple OR on the line directly
    preceding a tuple entry.
    """
    src = open(script_path, encoding="utf-8-sig").read()
    comments_by_line: dict[int, str] = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                m = re.search(r"@ev\b[:\s]*(.+)", tok.string, re.I)
                if m:
                    comments_by_line[tok.start[0]] = m.group(1).strip()
    except tokenize.TokenError:
        pass

    tree = ast.parse(src, filename=script_path)
    intro_ev: dict[int, str] = {}
    beat_ev: dict[int, str] = {}

    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if not names or not isinstance(node.value, (ast.List, ast.Tuple)):
            continue
        target_map = None
        if "INTRO_DUB" in names:
            target_map = intro_ev
        elif "BEATS" in names:
            target_map = beat_ev
        if target_map is None:
            continue
        prev_end = node.lineno
        for idx, elt in enumerate(node.value.elts, 1):
            start_ln = elt.lineno
            end_ln = getattr(elt, "end_lineno", start_ln)
            found = None
            for ln in range(start_ln, end_ln + 1):
                if ln in comments_by_line:
                    found = comments_by_line[ln]
                    break
            if found is None and start_ln - 1 > prev_end and (start_ln - 1) in comments_by_line:
                found = comments_by_line[start_ln - 1]
            if found:
                target_map[idx] = found
            prev_end = end_ln

    return intro_ev, beat_ev


def load_anchors_json(work_dir: str = DEFAULT_WORK) -> tuple[dict[int, str], dict[int, str]]:
    """Optionally load evidence from work/anchors.json (same format as anchor_tool.py)."""
    p = os.path.join(work_dir, "anchors.json")
    if not os.path.exists(p):
        return {}, {}
    data = json.load(open(p, encoding="utf-8"))
    intro_ev = {int(x["n"]): str(x.get("evidence", "")).strip() for x in data.get("intro", []) if x.get("evidence")}
    beat_ev = {int(x["n"]): str(x.get("evidence", "")).strip() for x in data.get("beats", []) if x.get("evidence")}
    return intro_ev, beat_ev


def load_dialogue(srt_path: str | None = None, work_dir: str = DEFAULT_WORK) -> list[tuple[float, float, str]]:
    """Load real Chinese dialogue timeline from raw SRT (+ work/asr.json if available)."""
    srt_p = srt_path or _find_input("srt", "1.srt")
    lines: list[tuple[float, float, str]] = []
    if srt_p and os.path.exists(srt_p):
        raw = open(srt_p, encoding="utf-8-sig", errors="ignore").read()
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        for blk in re.split(r"\n\s*\n", raw.strip()):
            ls = [x.strip() for x in blk.split("\n") if x.strip()]
            ti = next((i for i, l in enumerate(ls) if "-->" in l), None)
            if ti is None:
                continue
            m = re.match(
                r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)",
                ls[ti],
            )
            if not m:
                continue
            g = [int(x) for x in m.groups()]
            a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
            b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
            txt = " ".join(ls[ti + 1:]).strip()
            if txt:
                lines.append((a, b, txt))
    else:
        cond_json = os.path.join(work_dir, "srt_condensed.json")
        if os.path.exists(cond_json):
            for a, b, txt in json.load(open(cond_json, encoding="utf-8")):
                if txt:
                    lines.append((float(a), float(b), str(txt)))

    asr_json = os.path.join(work_dir, "asr.json")
    if os.path.exists(asr_json):
        for item in json.load(open(asr_json, encoding="utf-8")):
            if len(item) >= 3 and item[2]:
                lines.append((float(item[0]), float(item[1]), str(item[2]).strip()))

    lines.sort(key=lambda x: (x[0], x[1]))
    return lines


def load_exclusions(dialogue: list[tuple[float, float, str]]) -> list[tuple[float, float]]:
    ex = []
    for a, b, txt in dialogue:
        if any(k in txt for k in EXCL_KEYS) or (len(txt) <= 4 and "续" in txt):
            ex.append((a - 2.2, b + 1.5))
    return ex


def get_video_duration(video_path: str | None = None, work_dir: str = DEFAULT_WORK,
                       dialogue: list[tuple[float, float, str]] | None = None) -> float:
    meta_p = os.path.join(work_dir, "video_meta.json")
    if os.path.exists(meta_p):
        meta = json.load(open(meta_p, encoding="utf-8"))
        if meta.get("duration") and float(meta["duration"]) > 10.0:
            return float(meta["duration"])
    vid_p = video_path or _find_input("mp4", "1.mp4")
    if vid_p and os.path.exists(vid_p):
        try:
            import cv2
            cap = cv2.VideoCapture(vid_p)
            fps = cap.get(cv2.CAP_PROP_FPS) or 29.97
            n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
            cap.release()
            if n > 0:
                return float(n / fps)
        except Exception:
            pass
    shots_p = os.path.join(work_dir, "shots.json")
    if os.path.exists(shots_p):
        shots = json.load(open(shots_p, encoding="utf-8"))
        if shots:
            return float(max(b for _, b in shots))
    if dialogue:
        return float(max(b for _, b, _ in dialogue) + 10.0)
    return 0.0


def load_clean_shots(work_dir: str = DEFAULT_WORK):
    sp = os.path.join(work_dir, "shots.json")
    if not os.path.exists(sp):
        return None, None
    shots = json.load(open(sp, encoding="utf-8"))
    fp = os.path.join(work_dir, "shot_flags.json")
    clean = shots
    if os.path.exists(fp):
        flags = json.load(open(fp, encoding="utf-8"))
        if len(flags) == len(shots):
            clean = [s for s, f in zip(shots, flags) if not any(x[0] >= 1500 for x in f)]
    return clean, shots


def _subtract(intervals: list[tuple[float, float]], cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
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


def _footage_coverage(segs: list[tuple[float, float]], shots: list[list[float]],
                      excl: list[tuple[float, float]], min_len: float = 1.0) -> float:
    out = []
    for wa, wb in segs:
        for sa, sb in shots:
            a, b = max(sa + 0.07, wa), min(sb - 0.07, wb)
            if b - a >= min_len:
                out.append((a, b))
    out = [p for p in _subtract(out, excl) if p[1] - p[0] >= min_len]
    return sum(b - a for a, b in out)


def _quote_exists_near(quote_cjk: list[str], dialogue: list[tuple[float, float, str]],
                       t_evs: list[float], win_segs: list[tuple[float, float]]) -> bool:
    """Verify Chinese quote characters actually appear in real SRT/ASR near t_ev or inside window."""
    if not dialogue or len(quote_cjk) < 2:
        return True
    # Check tight band around evidence timestamp(s) first, then inside the beat window
    search_spans = [(t - 15.0, t + 15.0) for t in t_evs] + [(a - 8.0, b + 8.0) for a, b in win_segs]
    pool_chars = set()
    pool_text_parts = []
    for s, e, txt in dialogue:
        if any(e >= sa and s <= sb for sa, sb in search_spans):
            pool_text_parts.append(txt)
            pool_chars.update(CJK_RE.findall(txt))
    if not pool_chars:
        return False
    pool_joined = "".join(pool_text_parts)
    q_str = "".join(quote_cjk)
    # Direct substring match (fast path)
    if q_str in pool_joined:
        return True
    # OCR-tolerant character overlap: require >= 60% of quote's CJK chars (and at least 2)
    hits = sum(1 for c in quote_cjk if c in pool_chars)
    need = max(2, math.ceil(len(quote_cjk) * 0.60))
    return hits >= need


def _build_hv_index(dialogue: list[tuple[float, float, str]], content_end: float,
                    step: float = 10.0, width: float = 40.0):
    cells = []
    t = 0.0
    while t < content_end:
        txt = "".join(s[2] for s in dialogue if s[1] >= t and s[0] <= t + width)
        cells.append((t, _zh_bigrams(txt)))
        t += step
    df: dict[str, int] = {}
    for _, bg in cells:
        for g in bg:
            df[g] = df.get(g, 0) + 1
    return cells, df


def _hv_score(vi_bg: set[str], zh_bg: set[str], df: dict[str, int], n_cells: int) -> tuple[float, list[str]]:
    hit = vi_bg & zh_bg
    if not hit:
        return 0.0, []
    sc = sum(math.log(max(1.0, n_cells / max(1, df.get(g, 1)))) for g in hit)
    return sc, sorted(hit)


def sheet_for_time(t_sec: float, work_dir: str = DEFAULT_WORK) -> str | None:
    d = os.path.join(work_dir, "sheets")
    files = sorted(glob.glob(os.path.join(d, "sheet_*.jpg")))
    if not files:
        return None
    best = files[0]
    for f in files:
        m = re.search(r"sheet_(\d+)", os.path.basename(f))
        if m and int(m.group(1)) <= t_sec + 1:
            best = f
    return best


def verify_current_episode(
    script_path: str | None = None,
    srt_path: str | None = None,
    video_path: str | None = None,
    work_dir: str | None = None,
    shared_work_dir: str | None = None,
    lang: str = "vi",
    strict_evidence: bool = True,
    verbose: bool = True,
) -> tuple[list[str], list[str], dict]:
    """Run full scene-alignment, anti-uniformity, coverage, and text hygiene checks.

    Supports both Vietnamese (`lang='vi'`, script_beats.py, work/) and Spanish
    (`lang='es'`, script_beats_es.py, work/es/ sharing preprocessing in work/).
    Returns (errors, warnings, stats).
    """
    lang = (lang or "vi").strip().lower()
    def_script, def_lang_work, def_shared_work = lang_paths(lang)
    script_path = script_path or def_script
    work_dir = work_dir or def_lang_work
    shared_work_dir = shared_work_dir or (work_dir if work_dir != def_lang_work else def_shared_work)
    sec_per_word = SEC_PER_WORD_BY_LANG.get(lang, 0.32)
    max_clause_warn = 22 if lang == "es" else 24
    max_clause_err = 30 if lang == "es" else 32
    beats_forbidden_re = FORBIDDEN_ES_BEATS_RE if lang == "es" else FORBIDDEN_RE

    errs: list[str] = []
    warns: list[str] = []

    if not os.path.exists(script_path):
        errs.append(f"missing script file: {script_path}")
        return errs, warns, {}

    mod = load_script_module(script_path)
    intro_dub = list(getattr(mod, "INTRO_DUB", []))
    beats = list(getattr(mod, "BEATS", []))
    if not beats:
        errs.append(f"BEATS is empty in {os.path.basename(script_path)}")
        return errs, warns, {}

    dialogue = load_dialogue(srt_path, shared_work_dir)
    excl = load_exclusions(dialogue)
    content_end = get_video_duration(video_path, shared_work_dir, dialogue)
    clean_shots, all_shots = load_clean_shots(shared_work_dir)

    # Measured beat durations if audio stage already ran for this language
    aud_durs: dict[int, float] = {}
    aud_p = os.path.join(work_dir, "beats_audio.json")
    if os.path.exists(aud_p):
        try:
            for item in json.load(open(aud_p, encoding="utf-8")):
                aud_durs[int(item["i"])] = float(item["dur"])
        except Exception:
            pass

    # Merge inline `# @ev` comments + optional anchors.json
    in_ev_inline, bt_ev_inline = parse_inline_evidence(script_path)
    in_ev_json, bt_ev_json = load_anchors_json(work_dir)
    intro_ev = {**in_ev_json, **in_ev_inline}
    beat_ev = {**bt_ev_json, **bt_ev_inline}

    # --- 1. Text hygiene ---
    for idx, item in enumerate(intro_dub, 1):
        txt = item[4]
        if FORBIDDEN_RE.search(txt):
            errs.append(f"intro #{idx}: forbidden chars (: ; 0-9 \" ' () or CJK) in {txt!r}")
        if not txt.strip():
            errs.append(f"intro #{idx}: empty text")
    for idx, (_, txt) in enumerate(beats, 1):
        if beats_forbidden_re.search(txt):
            errs.append(f"beat #{idx}: forbidden chars (: ; 0-9 \" ' () — or CJK) in {txt[:60]!r}")
        clauses = [c.strip() for c in txt.split(",") if c.strip()]
        for ci, cl in enumerate(clauses, 1):
            wc = len(cl.split())
            if wc > max_clause_err:
                errs.append(f"beat #{idx} clause {ci}: too long ({wc} words > {max_clause_err}), split with comma")
            elif wc > max_clause_warn:
                warns.append(f"beat #{idx} clause {ci}: long clause ({wc} words > {max_clause_warn})")

    # --- 2. INTRO_DUB sync & evidence checks ---
    intro_blocks: list[dict] = []
    est_intro_total = 0.0
    for idx, item in enumerate(intro_dub, 1):
        blk_id, src_ts, sfx_lead, post_pause, txt = item
        try:
            t_src = ts(str(src_ts))
        except Exception:
            errs.append(f"intro #{idx}: invalid timestamp {src_ts!r}")
            continue
        if content_end > 0 and not (0 <= t_src <= content_end):
            errs.append(f"intro #{idx}: src_ts {src_ts} outside 0..{fmt(content_end)}")
        est_line = float(sfx_lead) + len(txt.split()) * sec_per_word + float(post_pause)
        est_intro_total += est_line
        if not intro_blocks or intro_blocks[-1]["blk_id"] != blk_id:
            intro_blocks.append({"blk_id": blk_id, "src_s": t_src, "lines": 1, "words": len(txt.split()), "est_dur": est_line})
        else:
            intro_blocks[-1]["lines"] += 1
            intro_blocks[-1]["words"] += len(txt.split())
            intro_blocks[-1]["est_dur"] += est_line

        ev = intro_ev.get(idx, "")
        if strict_evidence:
            if not ev:
                errs.append(f"intro #{idx}: missing `# @ev h:mm:ss <trích thoại gốc>` anchor evidence")
            else:
                ev_ts = [ts(m) for m in TS_RE.findall(ev)]
                if not ev_ts:
                    errs.append(f"intro #{idx}: `# @ev` missing timestamp h:mm:ss ({ev!r})")
                else:
                    blk_start = intro_blocks[-1]["src_s"]
                    if not any(blk_start - 6.0 <= te <= blk_start + 18.0 for te in ev_ts):
                        errs.append(f"intro #{idx}: `# @ev` timestamp {[fmt(x) for x in ev_ts]} does not match block start {fmt(blk_start)}")
                    is_visual = bool(re.search(r"\[(visual|asr)\]", ev, re.I))
                    q_cjk = CJK_RE.findall(ev)
                    if dialogue and not is_visual:
                        if len(q_cjk) < 2:
                            errs.append(f"intro #{idx}: `# @ev` needs >=2 Chinese chars from real SRT/ASR (or `[visual]` tag)")
                        elif not _quote_exists_near(q_cjk, dialogue, ev_ts, [(blk_start, blk_start + 15.0)]):
                            errs.append(f"intro #{idx}: `# @ev` quote {''.join(q_cjk)!r} NOT found in real SRT/ASR near {[fmt(x) for x in ev_ts]}")

    max_blk_words = 28 if lang == "es" else 40
    for bi, blk in enumerate(intro_blocks):
        if blk["lines"] > 3 or blk["words"] > max_blk_words:
            warns.append(f"intro block {blk['blk_id']!r}: {blk['lines']} lines / {blk['words']} words (~{blk['est_dur']:.1f}s) — consider splitting block_id at speaker/scene cut for tighter lip-sync")
        if bi > 0:
            prev = intro_blocks[bi - 1]
            if prev["src_s"] < blk["src_s"] < prev["src_s"] + max(0.0, prev["est_dur"] - 0.8):
                warns.append(f"intro block {blk['blk_id']!r} ({fmt(blk['src_s'])}) overlaps end of previous block {prev['blk_id']!r} ({fmt(prev['src_s'])}+{prev['est_dur']:.1f}s)")
    if intro_dub and (est_intro_total < 20.0 or est_intro_total > 48.0):
        warns.append(f"INTRO_DUB estimated duration {est_intro_total:.1f}s (target ~28-38s)")

    # --- 3. BEATS window geometry, coverage, evidence, anti-uniformity ---
    starts_b3: list[float] = []
    spans_b3: list[tuple[int, float, float]] = []
    widths: list[float] = []
    visual_ev_count = 0
    max_end_seen = 0.0
    parsed_beats: list[tuple[int, list[tuple[float, float]], str]] = []

    for idx, (spec, txt) in enumerate(beats, 1):
        try:
            segs = parse_windows(spec)
        except Exception:
            errs.append(f"beat #{idx}: malformed window {spec!r}")
            continue
        parsed_beats.append((idx, segs, txt))

        bad_seg = False
        for a, b in segs:
            if content_end > 0 and not (0 <= a < b <= content_end + 1.5):
                errs.append(f"beat #{idx}: sub-window {fmt(a)}-{fmt(b)} outside 0..{fmt(content_end)} or reversed")
                bad_seg = True
            elif a >= b:
                errs.append(f"beat #{idx}: reversed sub-window {fmt(a)}-{fmt(b)}")
                bad_seg = True
            if b - a < 3.0:
                errs.append(f"beat #{idx}: sub-window {fmt(a)}-{fmt(b)} shorter than 3s")
            max_end_seen = max(max_end_seen, b)

        width = sum(b - a for a, b in segs)
        widths.append(width)
        if idx >= 3:
            starts_b3.append(segs[0][0])
            spans_b3.append((idx, segs[0][0], segs[-1][1]))

        est_dur = (aud_durs[idx - 1] + BEAT_PAUSE) if (idx - 1) in aud_durs else (len(txt.split()) * sec_per_word + BEAT_PAUSE)
        if width < est_dur * 1.05:
            errs.append(f"beat #{idx}: window width {width:.0f}s < audio ~{est_dur:.1f}s (will cause slow-motion)")
        if width > 90.0:
            errs.append(f"beat #{idx}: window width {width:.0f}s > 90s hard limit (too loose, tighten around exact scene)")
        elif width > 75.0:
            warns.append(f"beat #{idx}: window width {width:.0f}s > 75s (consider tightening)")

        # Clean footage coverage check
        if clean_shots is not None and not bad_seg:
            cov_c = _footage_coverage(segs, clean_shots, excl)
            cov_a = _footage_coverage(segs, all_shots, excl)
            best_cov = max(cov_c, cov_a)
            if best_cov < est_dur * 1.05:
                errs.append(f"beat #{idx}: usable footage {best_cov:.1f}s < audio ~{est_dur:.1f}s (widen slightly around exact action)")
            elif cov_c < est_dur * 1.10:
                warns.append(f"beat #{idx}: clean (no-overlay) footage {cov_c:.1f}s tight vs audio ~{est_dur:.1f}s")

        # Mandatory real SRT/ASR anchor evidence check
        ev = beat_ev.get(idx, "")
        if strict_evidence:
            if not ev:
                errs.append(f"beat #{idx}: missing `# @ev h:mm:ss <trích thoại gốc>` anchor evidence")
            else:
                ev_ts = [ts(m) for m in TS_RE.findall(ev)]
                if not ev_ts:
                    errs.append(f"beat #{idx}: `# @ev` missing timestamp h:mm:ss ({ev!r})")
                else:
                    if not all(any(a - 6.0 <= te <= b + 6.0 for a, b in segs) for te in ev_ts):
                        errs.append(f"beat #{idx}: `# @ev` timestamp {[fmt(x) for x in ev_ts]} outside window {spec!r}")
                    is_visual = bool(re.search(r"\[(visual|asr)\]", ev, re.I))
                    if is_visual:
                        visual_ev_count += 1
                    q_cjk = CJK_RE.findall(ev)
                    if dialogue and not is_visual:
                        if len(q_cjk) < 2:
                            errs.append(f"beat #{idx}: `# @ev` needs >=2 Chinese chars from real SRT/ASR (or `[visual]` tag for silent action)")
                        elif not _quote_exists_near(q_cjk, dialogue, ev_ts, segs):
                            errs.append(f"beat #{idx}: `# @ev` quote {''.join(q_cjk)!r} NOT found in real SRT/ASR near {[fmt(x) for x in ev_ts]}")

    # Cap `[visual]` abuse when SRT covers the movie well
    if strict_evidence and len(beats) >= 20 and dialogue and content_end > 0:
        srt_span_ratio = min(1.0, len(dialogue) * 2.5 / max(1.0, content_end))
        if srt_span_ratio >= 0.45 and visual_ev_count > max(8, int(len(beats) * 0.30)):
            errs.append(f"too many `[visual]` tags ({visual_ev_count}/{len(beats)} beats); anchor dialogue scenes with real Chinese SRT quotes")

    # Median width check
    med_w = statistics.median(widths) if widths else 0.0
    if med_w > 65.0:
        errs.append(f"median window width {med_w:.1f}s > 65s (windows are too loose across the episode)")
    elif med_w > 55.0:
        warns.append(f"median window width {med_w:.1f}s > 55s (recommended 35-50s)")

    # Anti-mechanical-uniformity + overlap + chronological checks (Beat 3+)
    step_sd = 0.0
    distinct_w = len(set(round(w) for w in widths))
    overlap_gt_12 = 0
    if len(starts_b3) > 10:
        steps = [starts_b3[i + 1] - starts_b3[i] for i in range(len(starts_b3) - 1)]
        step_sd = statistics.pstdev(steps)
        # Largest cluster of widths within +-1s
        mode_count = max(sum(1 for w2 in widths if abs(w2 - w1) <= 1.0) for w1 in widths)
        mode_ratio = mode_count / len(widths)
        if step_sd < 5.0 or distinct_w < 6 or mode_ratio >= 0.65:
            errs.append(
                f"MECHANICAL UNIFORM WINDOWS DETECTED (step_stdev={step_sd:.1f}s, "
                f"distinct_widths={distinct_w}, same_width_ratio={mode_ratio:.0%}) — "
                f"re-anchor every beat to its real SRT scene!"
            )

        back_jumps = []
        for i in range(len(spans_b3) - 1):
            n1, s1, e1 = spans_b3[i]
            n2, s2, e2 = spans_b3[i + 1]
            if s2 - s1 < -90.0:
                back_jumps.append(n2)
                continue
            ov = e1 - s2
            if ov > 20.0:
                errs.append(f"beat #{n1}->#{n2}: excessive overlap {ov:.0f}s (> 20s hard limit)")
            elif ov > 12.0:
                overlap_gt_12 += 1
                warns.append(f"beat #{n1}->#{n2}: overlap {ov:.0f}s (> 10s recommended)")
        if overlap_gt_12 > max(5, int(len(spans_b3) * 0.15)):
            errs.append(f"too many consecutive beats overlap > 12s ({overlap_gt_12}/{len(spans_b3)})")
        if back_jumps:
            warns.append(f"large backward jumps (>90s) before beats {back_jumps} (OK only for real flashbacks)")

    if content_end > 0 and max_end_seen < content_end * 0.78:
        warns.append(f"beats only cover up to {fmt(max_end_seen)} of {fmt(content_end)} ({max_end_seen/content_end:.0%}) — check if ending was missed")

    # --- 4. Automatic Hán-Việt full-movie drift cross-check (Vietnamese only) ---
    drift_suspects: list[tuple[int, float, float, list[str]]] = []
    if lang == "vi" and dialogue and content_end > 0 and _hv():
        cells, df = _build_hv_index(dialogue, content_end)
        n_cells = len(cells)
        for idx, segs, txt in parsed_beats:
            if idx <= 2:
                continue  # Beat 1-2 may bridge back to Intro/climax
            vbg = _vi_bigrams(txt)
            if not vbg:
                continue
            win_txt = "".join(
                t for s, e, t in dialogue if any(e >= a - 3.0 and s <= b + 3.0 for a, b in segs)
            )
            win_sc, _ = _hv_score(vbg, _zh_bigrams(win_txt), df, n_cells)
            if win_sc > 0:
                continue
            best_sc, best_t, best_hit = 0.0, 0.0, []
            for t0, zbg in cells:
                sc, hit = _hv_score(vbg, zbg, df, n_cells)
                if sc > best_sc:
                    best_sc, best_t, best_hit = sc, t0, hit
            if best_sc >= 7.5 and len(best_hit) >= 2:
                # Check distance from assigned window
                dist = min(min(abs(best_t + 20.0 - a), abs(best_t + 20.0 - b)) for a, b in segs)
                if dist > 120.0:
                    drift_suspects.append((idx, best_t, best_sc, best_hit[:4]))

        for idx, bt, sc, hits in drift_suspects:
            warns.append(
                f"beat #{idx}: 0 Hán-Việt overlap in window, but strong match (score={sc:.1f}, {hits}) "
                f"near {fmt(bt)}-{fmt(bt+40)} — verify with `suggest {idx}`"
            )
        if len(beats) >= 20 and len(drift_suspects) > max(8, int(len(beats) * 0.20)):
            errs.append(
                f"SYSTEMATIC DRIFT SUSPECTED: {len(drift_suspects)}/{len(beats)} beats have 0 overlap in "
                f"their window while strongly matching elsewhere in SRT!"
            )

    stats = {
        "lang": lang,
        "intro_lines": len(intro_dub),
        "beats": len(beats),
        "words": sum(len(t.split()) for _, t in beats),
        "median_width": round(med_w, 1),
        "step_stdev": round(step_sd, 1),
        "distinct_widths": distinct_w,
        "evidence_present": len(beat_ev),
        "drift_suspects": len(drift_suspects),
        "errors": len(errs),
        "warnings": len(warns),
    }

    if verbose:
        print(
            f"[verify_anchors:{lang}] intro={stats['intro_lines']} beats={stats['beats']} "
            f"words={stats['words']} median_win={stats['median_width']}s "
            f"step_sd={stats['step_stdev']}s distinct_w={stats['distinct_widths']} "
            f"evidence={stats['evidence_present']}/{stats['beats']} "
            f"drift_flags={stats['drift_suspects']}"
        )
        for w in warns:
            print("  WARN ", w)
        for e in errs:
            print("  ERROR", e)
        print(f"== RESULT: {len(errs)} errors, {len(warns)} warnings ==")

    return errs, warns, stats


def cmd_srt(a: str, b: str, srt_path: str | None = None, work_dir: str = DEFAULT_WORK):
    A, B = ts(a), ts(b)
    for s, e, t in load_dialogue(srt_path, work_dir):
        if e >= A and s <= B:
            print(f"{fmt(s)} {t}")


def cmd_grep(kws: list[str], srt_path: str | None = None, work_dir: str = DEFAULT_WORK):
    n = 0
    for s, e, t in load_dialogue(srt_path, work_dir):
        if any(k in t for k in kws):
            print(f"{fmt(s)} {t}")
            n += 1
            if n >= 80:
                print("... (truncated at 80)")
                break
    if n == 0:
        print("(no match)")


def cmd_suggest(beat_n: int, top: int = 8, script_path: str = DEFAULT_SCRIPT,
                srt_path: str | None = None, video_path: str | None = None, work_dir: str = DEFAULT_WORK):
    mod = load_script_module(script_path)
    beats = mod.BEATS
    if not (1 <= beat_n <= len(beats)):
        raise SystemExit(f"beat_n out of range 1..{len(beats)}")
    cur_win, text = beats[beat_n - 1]
    dialogue = load_dialogue(srt_path, work_dir)
    content_end = get_video_duration(video_path, work_dir, dialogue)
    cells, df = _build_hv_index(dialogue, content_end)
    vbg = _vi_bigrams(text)
    n_cells = len(cells)
    scored = []
    for t0, zbg in cells:
        sc, hit = _hv_score(vbg, zbg, df, n_cells)
        if sc > 0:
            scored.append((sc, t0, hit))
    scored.sort(reverse=True)
    print(f"Beat #{beat_n} [current {cur_win}]: {text}")
    shown = []
    for sc, t0, hit in scored:
        if any(abs(t0 - s) < 35.0 for s in shown):
            continue
        shown.append(t0)
        print(f"  {fmt(t0)}-{fmt(t0 + 40)}  score={sc:.1f}  match={hit[:8]}")
        if len(shown) >= top:
            break
    if not shown:
        print("  (no Hán-Việt overlap; search by meaning with `grep`)")


def cmd_sheet(t_str: str, work_dir: str = DEFAULT_WORK):
    p = sheet_for_time(ts(t_str), work_dir)
    print(p or "(no work/sheets/sheet_*.jpg found yet)")


def cmd_audit(
    a: int | None = None,
    b: int | None = None,
    flagged_only: bool = False,
    out_path: str | None = None,
    srt_path: str | None = None,
    work_dir: str | None = None,
    shared_work_dir: str | None = None,
    lang: str = "vi",
):
    lang = (lang or "vi").strip().lower()
    _, def_lang_work, def_shared_work = lang_paths(lang)
    work_dir = work_dir or def_lang_work
    shared_work_dir = shared_work_dir or (work_dir if work_dir != def_lang_work else def_shared_work)
    plan_p = os.path.join(work_dir, "plan.json")
    if not os.path.exists(plan_p):
        raise SystemExit(f"missing {plan_p} — run `python pipeline/assemble.py --lang {lang} audio plan` first")
    plan = json.load(open(plan_p, encoding="utf-8"))
    dialogue = load_dialogue(srt_path, shared_work_dir)
    hv_ok = (lang == "vi") and bool(_hv())
    lo = (a or 1) - 1
    hi = b or len(plan)

    lines_out = []
    n_hv_match = 0
    n_no_srt = 0
    n_slow = 0
    lang_label = lang.upper()

    for p in plan[lo:hi]:
        bi = p["i"] + 1
        segs = [(float(s[0]), float(s[1]), float(s[2])) for s in p["segs"]]
        is_slow = any(sp < 0.95 for _, _, sp in segs)
        if is_slow:
            n_slow += 1

        srt_hits = []
        seen = set()
        for x, y, _ in segs:
            for s, e, t in dialogue:
                if e >= x - 1.5 and s <= y + 1.5 and (s, t) not in seen:
                    seen.add((s, t))
                    srt_hits.append((s, t))

        if not srt_hits:
            n_no_srt += 1

        hv_hits = []
        if hv_ok and srt_hits:
            vbg = _vi_bigrams(p["text"])
            zbg = _zh_bigrams("".join(t for _, t in srt_hits))
            hv_hits = sorted(vbg & zbg)
            if hv_hits:
                n_hv_match += 1

        is_flagged = is_slow or (not srt_hits) or (hv_ok and not hv_hits)
        if flagged_only and not is_flagged:
            continue

        mid_src = segs[len(segs) // 2][0] if segs else 0.0
        sh = sheet_for_time(mid_src, shared_work_dir)
        sh_name = os.path.basename(sh) if sh else "-"
        cut_str = ", ".join(f"{fmt(x)}-{fmt(y)}" + (f"@{sp:.2f}x" if sp < 0.95 else "") for x, y, sp in segs)
        tag = "SLOW!" if is_slow else ("OK" if (hv_hits or (not hv_ok and srt_hits)) else ("VISUAL/NO-SRT" if not srt_hits else "CHECK"))
        lines_out.append(f"#{bi:03d} [{tag}] cuts: {cut_str} | {sh_name}")
        lines_out.append(f"     {lang_label:<2} : {p['text']}")
        if hv_hits:
            lines_out.append(f"     HV : {', '.join(hv_hits[:8])}")
        for s, t in srt_hits[:6]:
            lines_out.append(f"     SRT: {fmt(s)} {t}")
        if len(srt_hits) > 6:
            lines_out.append(f"     SRT: ... (+{len(srt_hits) - 6} more lines)")

    hv_str = f"Direct Hán-Việt matched: {n_hv_match}/{hi - lo} | " if hv_ok else ""
    header = (
        f"=== FOOTAGE vs SRT AUDIT [{lang_label}] ({hi - lo} beats) ===\n"
        f"{hv_str}Visual/No-SRT segments: {n_no_srt} | Slow-motion beats: {n_slow}\n"
    )
    report = header + "\n" + "\n".join(lines_out) + "\n"
    if out_path is None:
        out_path = os.path.join(work_dir, "audit_report.txt")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    open(out_path, "w", encoding="utf-8").write(report)
    print(header.strip())
    print(f"Saved full audit report -> {out_path}")
    if flagged_only or (hi - lo <= 30):
        print("\n".join(lines_out))


def main(argv: list[str] | None = None):
    args = list(sys.argv[1:] if argv is None else argv)
    lang = os.environ.get("REVIEW_LANG", "vi").strip().lower()
    script_path = None
    srt_path = None
    video_path = None
    work_dir = None
    allow_no_evidence = False
    flagged_only = False
    out_path = None

    pos = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--lang" and i + 1 < len(args):
            lang = args[i + 1].strip().lower(); i += 2
        elif a == "--script" and i + 1 < len(args):
            script_path = args[i + 1]; i += 2
        elif a == "--srt" and i + 1 < len(args):
            srt_path = args[i + 1]; i += 2
        elif a == "--video" and i + 1 < len(args):
            video_path = args[i + 1]; i += 2
        elif a == "--work" and i + 1 < len(args):
            work_dir = args[i + 1]; i += 2
        elif a == "--out" and i + 1 < len(args):
            out_path = args[i + 1]; i += 2
        elif a == "--allow-no-evidence":
            allow_no_evidence = True; i += 1
        elif a == "--flagged":
            flagged_only = True; i += 1
        else:
            pos.append(a); i += 1

    if not pos or pos[0] in ("-h", "--help", "help"):
        print(__doc__)
        sys.exit(0)

    def_script, def_lang_work, def_shared_work = lang_paths(lang)
    eff_script = script_path or def_script
    eff_work = work_dir or def_lang_work
    eff_shared = work_dir if work_dir is not None else def_shared_work

    cmd, *rest = pos
    if cmd == "check":
        errs, _, _ = verify_current_episode(
            script_path=eff_script,
            srt_path=srt_path,
            video_path=video_path,
            work_dir=eff_work,
            shared_work_dir=eff_shared,
            lang=lang,
            strict_evidence=not allow_no_evidence,
            verbose=True,
        )
        if errs:
            sys.exit(1)
    elif cmd == "srt":
        if len(rest) < 2:
            raise SystemExit("usage: verify_anchors.py srt START END")
        cmd_srt(rest[0], rest[1], srt_path=srt_path, work_dir=eff_shared)
    elif cmd == "grep":
        if not rest:
            raise SystemExit("usage: verify_anchors.py grep KW1 [KW2 ...]")
        cmd_grep(rest, srt_path=srt_path, work_dir=eff_shared)
    elif cmd == "suggest":
        if not rest:
            raise SystemExit("usage: verify_anchors.py suggest BEAT_N [TOP]")
        top = int(rest[1]) if len(rest) > 1 else 8
        cmd_suggest(int(rest[0]), top=top, script_path=eff_script, srt_path=srt_path,
                    video_path=video_path, work_dir=eff_shared)
    elif cmd == "sheet":
        if not rest:
            raise SystemExit("usage: verify_anchors.py sheet TIME")
        cmd_sheet(rest[0], work_dir=eff_shared)
    elif cmd == "audit":
        a = int(rest[0]) if len(rest) >= 1 else None
        b = int(rest[1]) if len(rest) >= 2 else None
        cmd_audit(a, b, flagged_only=flagged_only, out_path=out_path,
                  srt_path=srt_path, work_dir=eff_work, shared_work_dir=eff_shared, lang=lang)
    else:
        raise SystemExit(f"unknown command: {cmd!r}")


if __name__ == "__main__":
    main()
