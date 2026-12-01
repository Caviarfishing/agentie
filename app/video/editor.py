"""Editorul automat: din materialele tale face mai multe variante, fiecare cu alt format și alt hook (ca agentul să învețe ce merge)."""
import random
from pathlib import Path

from ..config import MUSIC, OUT
from .analyze import best_window, pick_segments
from .render import Edit, Part, render
from .transcribe import subs_for


def _music(brand_key: str) -> str:
    files = list((MUSIC / brand_key).glob("*.mp3")) + list((MUSIC / brand_key).glob("*.m4a"))
    return str(random.choice(files)) if files else ""


def _edit(brand, parts, hook, words_by_src=None, with_music=False):
    e = Edit(parts=parts, hook=hook["text"], cta=brand["cta"], brand_tag=brand["cta_short"], accent=brand["accent"],
             music=_music(brand["key"]) if with_music else "")
    return e


def _finish(e: Edit, name: str, words_by_src: dict | None) -> dict:
    # timeline e nevoie pentru subtitrări: îl calculăm înainte de randare
    t, tl = 0.0, []
    for p in e.parts:
        tl.append((t, t + p.length))
        t += p.length
    if words_by_src:
        subs = []
        for src, words in words_by_src.items():
            idx = [i for i, p in enumerate(e.parts) if p.src == src]
            subs += subs_for(words, [e.parts[i] for i in idx], [tl[i] for i in idx])
        # nu suprapunem subtitrările peste hook și peste final
        total = t
        e.subtitles = [s for s in subs if s[0] >= e.hook_secs - 0.2 and s[1] <= total - 2.4]
    out = str(OUT / f"{name}.mp4")
    return render(e, out)


def video_variants(brand: dict, asset_id: int, src: str, an: dict, ideas: dict, words=None) -> list[dict]:
    hooks = ideas["hooks"]
    words_by_src = {src: words} if words else None
    res = []
    # 1) TEASER: cel mai tare moment în primele 3 secunde, apoi povestea
    t0, t1 = best_window(an, 3)
    rest = pick_segments(an, 16, avoid=(t0, t1))
    parts = [Part(src, t0, t1, zoom=1.12)] + [Part(src, s, e) for s, e in rest]
    r = _finish(_edit(brand, parts, hooks[0]), f"{brand['key']}_{asset_id}_teaser", words_by_src)
    res.append({**r, "fmt": "teaser", "hook": hooks[0]["text"], "hook_style": hooks[0]["style"]})
    # 2) MOMENT: doar momentul-cheie, scurt, se revede în buclă
    m0, m1 = best_window(an, 8)
    parts = [Part(src, m0, m1)]
    r = _finish(_edit(brand, parts, hooks[1 % len(hooks)], with_music=True), f"{brand['key']}_{asset_id}_moment", words_by_src)
    res.append({**r, "fmt": "moment", "hook": hooks[1 % len(hooks)]["text"], "hook_style": hooks[1 % len(hooks)]["style"]})
    # 3) POVESTE: părțile vii, în ordine, fără timpi morți
    segs = pick_segments(an, 24)
    parts = [Part(src, s, e) for s, e in segs]
    r = _finish(_edit(brand, parts, hooks[2 % len(hooks)]), f"{brand['key']}_{asset_id}_poveste", words_by_src)
    res.append({**r, "fmt": "poveste", "hook": hooks[2 % len(hooks)]["text"], "hook_style": hooks[2 % len(hooks)]["style"]})
    return res


def story_variant(brand: dict, name: str, items: list[tuple[str, dict]], hook: dict, words_by_src=None) -> dict:
    """Mai multe clipuri din aceeași ieșire (lupta → captura → eliberarea) într-o singură poveste."""
    per = max(5.0, 24.0 / len(items))
    parts = []
    for k, (src, an) in enumerate(items):
        if k == 0:
            t0, t1 = best_window(an, 2.5)
            parts.append(Part(src, t0, t1, zoom=1.1))
        for s, e in pick_segments(an, per, max_len=3.0):
            parts.append(Part(src, s, e))
    r = _finish(_edit(brand, parts, hook), name, words_by_src)
    return {**r, "fmt": "poveste-multi", "hook": hook["text"], "hook_style": hook["style"]}


def photo_variant(brand: dict, name: str, photos: list[str], hook: dict, lines: list[str] | None = None) -> dict:
    """Poze → clip cu mișcare (zoom lent), text pe fiecare cadru și final cu îndemn."""
    lines = lines or []
    parts = []
    for i, ph in enumerate(photos):
        parts.append(Part(ph, dur=3.2 if i else 3.6, kenburns="in" if i % 2 == 0 else "out",
                          text=lines[i] if i < len(lines) else ""))
    parts.append(Part(photos[0], dur=2.6, kenburns="out"))  # sub ecranul final
    e = _edit(brand, parts, hook, with_music=True)
    r = _finish(e, name, None)
    return {**r, "fmt": "poze", "hook": hook["text"], "hook_style": hook["style"]}


def slides_variant(brand: dict, name: str, broll: list[tuple[str, float, float]], hook: dict, slides: list[str], fmt: str) -> dict:
    """Fraze sau date (nivelul Dunării etc.) → text mare peste imagini din biblioteca brandului."""
    def _img(p):
        return Path(p).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")
    # primul cadru poartă doar hook-ul, apoi câte un cadru pe frază
    s0, a0, b0 = broll[0]
    parts = [Part(s0, dur=2.8) if _img(s0) else Part(s0, a0, min(b0, a0 + 2.8), zoom=1.08)]
    for i, text in enumerate(slides):
        src, s, e = broll[(i + 1) % len(broll)]
        if Path(src).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            parts.append(Part(src, dur=3.0, kenburns="in" if i % 2 == 0 else "out", text=text))
        else:
            parts.append(Part(src, s, min(e, s + 3.0), text=text))
    src, s, e = broll[0]
    parts.append(Part(src, dur=2.6) if src.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) else Part(src, s, min(e, s + 2.6)))
    e_ = _edit(brand, parts, hook, with_music=True)
    r = _finish(e_, name, None)
    return {**r, "fmt": fmt, "hook": hook["text"], "hook_style": hook["style"]}
