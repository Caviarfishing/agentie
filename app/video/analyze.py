"""Analiza unui clip: unde se întâmplă ceva (mișcare + sunet), ce e „mort”, care e momentul-cheie."""
import json
import subprocess

import numpy as np

STEP = 0.5  # secunde per „felie” analizată


def probe(path: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True, text=True, check=True).stdout
    info = json.loads(out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = int(v.get("tags", {}).get("rotate", rot))
    if abs(rot) % 180 == 90:  # ffmpeg rotește automat la decodare
        w, h = h, w
    return {
        "duration": float(info["format"]["duration"]),
        "width": w, "height": h,
        "has_audio": any(s["codec_type"] == "audio" for s in info["streams"]),
    }


def _audio_rms(path: str, dur: float) -> np.ndarray:
    sr = 8000
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
                         capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    n = int(np.ceil(dur / STEP))
    hop = int(sr * STEP)
    rms = np.zeros(n)
    for i in range(n):
        seg = a[i * hop:(i + 1) * hop]
        rms[i] = np.sqrt(np.mean(seg ** 2)) if len(seg) else 0
    return rms


def _motion(path: str, dur: float, w: int, h: int) -> np.ndarray:
    fw = 64
    fh = int(round(fw * h / w / 2) * 2)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-an", "-vf",
                          f"fps={1 / STEP},scale={fw}:{fh},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True).stdout
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, fh, fw).astype(np.float32)
    n = int(np.ceil(dur / STEP))
    mot = np.zeros(n)
    if len(frames) > 1:
        d = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
        mot[1:1 + len(d)] = d[: n - 1]
    return mot


def _norm(x: np.ndarray) -> np.ndarray:
    if x.max() - x.min() < 1e-9:
        return np.zeros_like(x)
    return (x - x.min()) / (x.max() - x.min())


def analyze(path: str) -> dict:
    p = probe(path)
    dur = p["duration"]
    audio = _audio_rms(path, dur) if p["has_audio"] else np.zeros(int(np.ceil(dur / STEP)))
    motion = _motion(path, dur, p["width"], p["height"])
    n = min(len(audio), len(motion))
    audio, motion = audio[:n], motion[:n]
    # Mișcarea contează mai mult (peștele se zbate, se ridică captura); sunetul prinde reacțiile.
    score = 0.6 * _norm(motion) + 0.4 * _norm(audio)
    score = np.convolve(score, np.ones(3) / 3, mode="same")
    dead = score < max(0.12, np.percentile(score, 25))
    best = int(np.argmax(score))
    return {
        **p,
        "step": STEP,
        "score": [round(float(s), 4) for s in score],
        "dead": [bool(d) for d in dead],
        "best_t": round(best * STEP, 2),
    }


def pick_segments(an: dict, target: float, avoid: tuple | None = None,
                  min_len: float = 1.5, max_len: float = 4.0) -> list[tuple[float, float]]:
    """Alege cele mai „vii” bucăți (fără părțile moarte) până la durata țintă, în ordine cronologică."""
    score = np.array(an["score"])
    step = an["step"]
    dur = an["duration"]
    win = max(1, int(max_len / step))
    used = np.zeros(len(score), dtype=bool)
    # primele 0,5 s și ultima secundă sunt de obicei pornirea/oprirea camerei
    used[:1] = True
    used[max(0, len(score) - 2):] = True
    if avoid:
        used[int(avoid[0] / step): int(np.ceil(avoid[1] / step))] = True
    segs, total = [], 0.0
    while total < target:
        cand = np.where(used, -1, score)
        i = int(np.argmax(cand))
        if cand[i] <= 0.05:
            break
        a = b = i
        while b - a < win and (a > 0 and not used[a - 1] or b + 1 < len(score) and not used[b + 1]):
            if a > 0 and not used[a - 1] and (b + 1 >= len(score) or used[b + 1] or score[a - 1] >= score[b + 1]):
                a -= 1
            else:
                b += 1
        b += 1
        # strânge marginile cât timp sunt „moarte”
        while b - a > int(min_len / step) and an["dead"][a]:
            a += 1
        while b - a > int(min_len / step) and an["dead"][b - 1]:
            b -= 1
        used[a:b] = True
        s, e = a * step, min(dur, b * step)
        if e - s >= min_len:
            segs.append((round(s, 2), round(e, 2)))
            total += e - s
    segs.sort()
    merged: list[tuple[float, float]] = []
    for s, e in segs:  # bucăți lipite = o singură tăietură
        if merged and s - merged[-1][1] < 0.3:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def best_window(an: dict, length: float) -> tuple[float, float]:
    """Fereastra de `length` secunde cu cel mai mare scor total (momentul-cheie)."""
    score = np.array(an["score"]).copy()
    step = an["step"]
    score[max(0, len(score) - 2):] = 0  # oprirea camerei nu e „moment”
    k = max(1, int(length / step))
    if len(score) <= k:
        return (0.0, an["duration"])
    sums = np.convolve(score, np.ones(k), mode="valid")
    i = int(np.argmax(sums))
    return (round(i * step, 2), round(min(an["duration"], (i + k) * step), 2))
