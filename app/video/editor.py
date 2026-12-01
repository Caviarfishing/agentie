"""Editorul automat: din materialele tale face mai multe variante, fiecare cu alt format și alt hook (ca agentul să învețe ce merge).
Montaj de tip profesionist: slow-motion pe momentul-cheie, punch-in-uri alternate, mișcare de cameră, tranziții cu whoosh."""
import random
from pathlib import Path

import numpy as np

from ..config import MUSIC, OUT
from .analyze import best_window, pick_segments
from .render import TRANS_CYCLE, Edit, Part, render, timeline
from .transcribe import subs_for

IMG = (".jpg", ".jpeg", ".png", ".webp")


def _music(brand_key: str) -> str:
    files = list((MUSIC / brand_key).glob("*.mp3")) + list((MUSIC / brand_key).glob("*.m4a"))
    return str(random.choice(files)) if files else ""


def _peak(an: dict, a: float, b: float) -> float:
    """Secunda cu cea mai multă acțiune dintr-un interval."""
    sc = np.array(an["score"])
    st = an["step"]
    i0, i1 = int(a / st), max(int(a / st) + 1, int(b / st))
    return round((i0 + int(np.argmax(sc[i0:i1]))) * st, 2)


def _slowmo_hook(src: str, an: dict) -> list[Part]:
    """Primele secunde: momentul-cheie în slow-motion, cu zoom (din video 60 fps iese curat)."""
    t0, t1 = best_window(an, 3)
    pk = _peak(an, t0, t1)
    s = max(0.0, pk - 0.8)
    return [Part(src, s, min(an["duration"], s + 1.6), speed=0.5, zoom=1.1, push=0.05)]


def _story(src: str, segs, first_trans="fadewhite", rnd: random.Random | None = None) -> list[Part]:
    """Bucățile vii, cu punch-in alternat (efect de „jump cut”) și mișcare lentă de cameră."""
    rnd = rnd or random.Random(0)
    flip = rnd.random() < 0.5
    cyc = TRANS_CYCLE[:]
    rnd.shuffle(cyc)
    out = []
    for k, (s, e) in enumerate(segs):
        odd = (k % 2 == 1) ^ flip
        out.append(Part(src, s, e, zoom=1.12 if odd else 1.0, push=0.0 if odd else 0.05,
                        trans=first_trans if k == 0 else cyc[k % len(cyc)]))
    return out


def _edit(brand, parts, hook, with_music=False):
    return Edit(parts=parts, hook=hook["text"], cta=brand["cta"], brand_tag=brand["cta_short"], accent=brand["accent"],
                music=_music(brand["key"]) if with_music else "")


def _finish(e: Edit, name: str, words_by_src: dict | None) -> dict:
    tl, _ = timeline(e.parts)
    if words_by_src:
        subs = []
        for src, words in words_by_src.items():
            idx = [i for i, p in enumerate(e.parts) if p.src == src and p.speed == 1.0]
            subs += subs_for(words, [e.parts[i] for i in idx], [tl[i] for i in idx])
        e.subtitles = sorted(subs, key=lambda s: s[0])
    out = str(OUT / f"{name}.mp4")
    return render(e, out)


VIDEO_FMTS = ("teaser", "moment", "poveste")


def video_variant(fmt: str, brand: dict, asset_id: int, src: str, an: dict, hook: dict, words=None,
                  seed: int = 0) -> dict:
    """O singură variantă. `seed` diferit = altă alegere de tăieturi, tranziții și zoom-uri (pentru Regenerează)."""
    rnd = random.Random(seed)
    words_by_src = {src: words} if words else None
    tag = f"_{seed}" if seed else ""
    name = f"{brand['key']}_{asset_id}_{fmt}{tag}"
    if fmt == "teaser":
        # momentul-cheie în slow-motion, flash, apoi povestea cu tăieturi dinamice
        head = _slowmo_hook(src, an)
        rest = pick_segments(an, rnd.uniform(12, 18), avoid=(head[0].start - 1, head[0].end + 1), max_len=rnd.choice([3.0, 3.5, 4.0]))
        parts = head + _story(src, rest, first_trans=rnd.choice(["fadewhite", "zoomin"]), rnd=rnd)
        music = False
    elif fmt == "moment":
        # momentul-cheie cu „speed ramp”: normal → slow-motion pe vârf → normal
        m0, m1 = best_window(an, rnd.choice([7, 8, 9]))
        pk = _peak(an, m0, m1)
        a, b = max(m0, pk - 0.7), min(m1, pk + 0.7)
        parts = [Part(src, m0, a, push=0.04), Part(src, a, b, speed=0.5, zoom=rnd.choice([1.1, 1.15]), trans="cut"),
                 Part(src, b, m1, push=0.04, trans="cut")]
        parts = [p for p in parts if p.end - p.start > 0.3]
        music = True
    else:
        # părțile vii, în ordine, fără timpi morți, cu tranziții
        segs = pick_segments(an, rnd.uniform(18, 25), max_len=rnd.choice([3.0, 3.5, 4.0]))
        parts = _story(src, segs, first_trans="fade", rnd=rnd)
        music = False
    r = _finish(_edit(brand, parts, hook, with_music=music), name, words_by_src)
    return {**r, "fmt": fmt, "hook": hook["text"], "hook_style": hook["style"]}


def video_variants(brand: dict, asset_id: int, src: str, an: dict, ideas: dict, words=None) -> list[dict]:
    hooks = ideas["hooks"]
    return [video_variant(f, brand, asset_id, src, an, hooks[i % len(hooks)], words) for i, f in enumerate(VIDEO_FMTS)]


def story_variant(brand: dict, name: str, items: list[tuple[str, dict]], hook: dict, words_by_src=None, seed: int = 0) -> dict:
    """Colaj din mai multe clipuri ale aceleiași ieșiri (lupta → captura → eliberarea) într-o singură poveste."""
    rnd = random.Random(seed)
    per = max(5.0, rnd.uniform(18, 25) / len(items))
    parts = _slowmo_hook(*items[rnd.choice([-1, 0]) if seed else -1])  # începe cu cel mai tare moment
    for src, an in items:
        parts += _story(src, pick_segments(an, per, max_len=rnd.choice([2.5, 3.0, 3.5])),
                        first_trans="fadewhite" if len(parts) == 1 else "zoomin", rnd=rnd)
    r = _finish(_edit(brand, parts, hook), name, words_by_src)
    return {**r, "fmt": "poveste-multi", "hook": hook["text"], "hook_style": hook["style"]}


def photo_variant(brand: dict, name: str, photos: list[str], hook: dict, lines: list[str] | None = None, seed: int = 0) -> dict:
    """Poze → clip cu mișcare de cameră, tranziții și text animat."""
    lines = lines or []
    if seed:
        photos = photos[:]
        random.Random(seed).shuffle(photos)
    parts = []
    for i, ph in enumerate(photos):
        parts.append(Part(ph, dur=3.4, kenburns="in" if i % 2 == 0 else "out",
                          text=lines[i] if i < len(lines) else ""))
    parts.append(Part(photos[0], dur=2.8, kenburns="out", trans="fade"))  # sub ecranul final
    r = _finish(_edit(brand, parts, hook, with_music=True), name, None)
    return {**r, "fmt": "poze", "hook": hook["text"], "hook_style": hook["style"]}


def slides_variant(brand: dict, name: str, broll: list[tuple[str, float, float]], hook: dict, slides: list[str], fmt: str, seed: int = 0) -> dict:
    """Fraze sau date → text mare animat peste imagini din biblioteca brandului."""
    if seed:
        broll = broll[:]
        random.Random(seed).shuffle(broll)
    def part(src, s, e, length, **kw):
        if Path(src).suffix.lower() in IMG:
            return Part(src, dur=length, **kw)
        return Part(src, s, min(e, s + length), **{k: v for k, v in kw.items() if k != "kenburns"})
    s0, a0, b0 = broll[0]
    parts = [part(s0, a0, b0, 2.8, zoom=1.08)]
    for i, text in enumerate(slides):
        src, s, e = broll[(i + 1) % len(broll)]
        parts.append(part(src, s, e, 3.0, text=text, kenburns="in" if i % 2 == 0 else "out"))
    parts.append(part(s0, a0, b0, 2.6, trans="fade"))
    r = _finish(_edit(brand, parts, hook, with_music=True), name, None)
    return {**r, "fmt": fmt, "hook": hook["text"], "hook_style": hook["style"]}
