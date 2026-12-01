"""Editorul automat: din materialele tale face mai multe variante, fiecare cu alt format și alt hook (ca agentul să învețe ce merge).
Montaj de tip profesionist: slow-motion pe momentul-cheie, punch-in-uri alternate, mișcare de cameră, tranziții cu whoosh."""
import logging
import random
from pathlib import Path

import numpy as np

from ..config import MUSIC, OUT
from .analyze import best_window, pick_segments
from .render import TRANS_CYCLE, Edit, Part, _td, render, timeline
from .transcribe import subs_for

IMG = (".jpg", ".jpeg", ".png", ".webp")
log = logging.getLogger(__name__)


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
    try:
        return _finish_once(e, name, words_by_src)
    except Exception as err:
        log.warning("Montaj %s eșuat (%s), reîncerc în varianta simplă", name, str(err)[:300])
    # plasă de siguranță: același montaj, fără efectele speciale
    for p in e.parts:
        p.frame, p.shake, p.freeze = "normal", False, 0.0
        if p.trans not in ("cut", "fade", "fadewhite", "zoomin", "smoothleft", "smoothright", "slideup", "circleopen"):
            p.trans = "fade"
    e.sfx, e.letterbox, e.look, e.whoosh = [], False, "auto", False
    return _finish_once(e, name, words_by_src)


def _finish_once(e: Edit, name: str, words_by_src: dict | None) -> dict:
    tl, _ = timeline(e.parts)
    if words_by_src:
        subs = []
        for src, words in words_by_src.items():
            idx = [i for i, p in enumerate(e.parts) if p.src == src and p.speed == 1.0]
            subs += subs_for(words, [e.parts[i] for i in idx], [tl[i] for i in idx])
        e.subtitles = sorted(subs, key=lambda s: s[0])
    out = str(OUT / f"{name}.mp4")
    return render(e, out)


VIDEO_FMTS = ("regizor", "teaser", "moment", "poveste")


def _plan_parts(src: str, an: dict, plan: dict, rnd: random.Random) -> list[Part]:
    """Bucățile alese de regizorul AI, verificate (în limitele clipului, lungimi rezonabile)."""
    d = an["duration"]
    out = []
    for k, sg in enumerate(logical_order(plan.get("segments", []))[:14]):
        try:
            a, b = max(0.0, float(sg["start"])), min(d - 0.05, float(sg["end"]))
        except (KeyError, TypeError, ValueError):
            continue
        if b - a < 0.6:
            continue
        b = min(b, a + 6.0)
        sp = 0.5 if float(sg.get("speed", 1) or 1) < 0.9 else 1.0
        if sp < 1:
            b = min(b, a + 2.2)
        fr = sg.get("frame", "normal")
        fr = fr if fr in ("normal", "macro", "reactie", "larg") else "normal"
        fo = sg.get("focus") if isinstance(sg.get("focus"), dict) else {}
        out.append(Part(src, a, b, speed=sp, frame=fr, text=str(sg.get("text", "") or "")[:40],
                        fx=float(fo.get("x", 0.5) or 0.5), fy=float(fo.get("y", 0.5) or 0.5),
                        zoom=1.15 if (sp < 1 or fo) else (1.12 if k % 2 else 1.0), push=0.05,
                        trans="cut" if k == 0 else rnd.choice(["auto", "cut", "auto"])))
    return out


def video_variant(fmt: str, brand: dict, asset_id: int, src: str, an: dict, hook: dict, words=None,
                  seed: int = 0, style: str = "auto", frame: str = "auto", look: str = "auto", plan: dict | None = None) -> dict:
    """O singură variantă. `seed` diferit = altă alegere de tăieturi, tranziții și zoom-uri (pentru Regenerează)."""
    rnd = random.Random(seed)
    words_by_src = {src: words} if words else None
    tag = f"_{seed}" if seed else ""
    name = f"{brand['key']}_{asset_id}_{fmt}{tag}"
    if fmt == "regizor":
        # montajul gândit de AI după ce a văzut scenele
        parts = _plan_parts(src, an, plan or {}, rnd)
        if len(parts) < 2:
            raise RuntimeError("Planul regizorului e incomplet")
        if style == "auto" and (plan or {}).get("style") in STYLES:
            style = plan["style"]
        music = False
        plan_mood = (plan or {}).get("music", "")
    elif fmt == "teaser":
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
    if style == "auto":
        style = auto_style(fmt, an, rnd)
    e0 = _edit(brand, parts, hook, with_music=music)
    if fmt == "regizor" and plan_mood in ("linistit", "suspans", "epic", "vesel", "fara"):
        e0.mood = plan_mood
    e = apply_style(e0, style, frame, look, rnd)
    r = _finish(e, name, words_by_src)
    return {**r, "fmt": fmt, "hook": hook["text"], "hook_style": hook["style"], "style": style, "frame": frame, "look": e.look}


def video_variants(brand: dict, asset_id: int, src: str, an: dict, ideas: dict, words=None,
                   style: str = "auto", frame: str = "auto", look: str = "auto") -> list[dict]:
    hooks = ideas["hooks"]
    plan = ideas.get("plan")
    # cu regizor AI: varianta lui + două alternative; fără: cele trei formate clasice
    fmts = ("regizor", "teaser", "moment") if plan else ("teaser", "moment", "poveste")
    out, errs = [], []
    for i, f in enumerate(fmts):   # o variantă care pică nu le strică pe celelalte
        try:
            out.append(video_variant(f, brand, asset_id, src, an, hooks[i % len(hooks)], words, seed=i * 7 + 1,
                                     style=style if (f != "regizor" or style != "auto") else "auto",
                                     frame=frame, look=look, plan=plan))
        except Exception as e:
            log.error("Varianta %s a eșuat: %s", f, str(e)[:500])
            errs.append(str(e))
    if not out:
        raise RuntimeError(errs[0] if errs else "Montajul a eșuat")
    return out


def story_variant(brand: dict, name: str, items: list[tuple[str, dict]], hook: dict, words_by_src=None, seed: int = 0,
                  style: str = "auto", frame: str = "auto", look: str = "auto") -> dict:
    """Colaj din mai multe clipuri ale aceleiași ieșiri (lupta → captura → eliberarea) într-o singură poveste."""
    rnd = random.Random(seed)
    per = max(5.0, rnd.uniform(18, 25) / len(items))
    parts = _slowmo_hook(*items[rnd.choice([-1, 0]) if seed else -1])  # începe cu cel mai tare moment
    for src, an in items:
        parts += _story(src, pick_segments(an, per, max_len=rnd.choice([2.5, 3.0, 3.5])),
                        first_trans="fadewhite" if len(parts) == 1 else "zoomin", rnd=rnd)
    if style == "auto":
        style = auto_style("poveste", items[0][1], rnd)
    e = apply_style(_edit(brand, parts, hook), style, frame, look, rnd)
    r = _finish(e, name, words_by_src)
    return {**r, "fmt": "poveste-multi", "hook": hook["text"], "hook_style": hook["style"], "style": style, "frame": frame, "look": e.look}


def photo_variant(brand: dict, name: str, photos: list[str], hook: dict, lines: list[str] | None = None, seed: int = 0,
                  style: str = "auto", frame: str = "auto", look: str = "auto") -> dict:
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
    rnd = random.Random(seed)
    if style == "auto":
        style = auto_style("poze", None, rnd)
    e = apply_style(_edit(brand, parts, hook, with_music=True), style, frame, look, rnd)
    r = _finish(e, name, None)
    return {**r, "fmt": "poze", "hook": hook["text"], "hook_style": hook["style"], "style": style, "frame": frame, "look": e.look}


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


PHASES = ["pregatire", "nadire", "lansare", "asteptare", "trasa", "lupta", "mincior", "captura", "poze", "cantar",
          "eliberare", "peisaj", "final"]


def _phase_rank(sg: dict) -> int:
    ph = str(sg.get("phase", "")).lower().replace("ă", "a").replace("â", "a").replace("î", "i").replace("ș", "s").replace("ț", "t")
    for i, name in enumerate(PHASES):
        if name in ph:
            return i
    return -1


def logical_order(segs: list[dict], asset_order: dict | None = None) -> list[dict]:
    """Păstrează povestea logică: flash-ul (dacă e) primul, apoi etapele în ordinea reală,
    iar în aceeași etapă după dată/clip și secundă. Elimină bucățile repetate."""
    flash = [s for s in segs if s.get("flash")][:1]
    rest = [s for s in segs if not s.get("flash")]
    ao = asset_order or {}
    known = [s for s in rest if _phase_rank(s) >= 0]
    if len(known) >= max(2, len(rest) // 2):
        ranks, last = [], 0
        for s in rest:      # etapele necunoscute stau lângă vecinul lor
            r = _phase_rank(s)
            last = r if r >= 0 else last
            ranks.append(last)
        order = sorted(range(len(rest)), key=lambda i: (ranks[i], ao.get(rest[i].get("asset"), 0), float(rest[i].get("start", 0))))
        rest = [rest[i] for i in order]
    out, seen = [], set()
    for s in flash + rest:
        key = (s.get("asset"), round(float(s.get("start", 0)), 1))
        if key in seen and not s.get("flash"):
            continue
        seen.add(key)
        out.append(s)
    return out


# ================= STILURI DE MONTAJ =================
# Agentul alege singur stilul (pe „auto”), dar poți cere oricând altul la „Refă”.
STYLES = ("cinematic", "comedy", "actiune", "documentar", "emotional", "viral")
FRAMES = ("auto", "normal", "macro", "larg", "reactie", "split")
LOOK_NAMES = ("auto", "natural", "cald", "rece", "vintage", "albnegru", "hdr")


def auto_style(fmt: str, an: dict | None, rnd: random.Random) -> str:
    """Alegerea agentului: după cât de multă acțiune are clipul + puțină explorare."""
    if rnd.random() < 0.25:
        return rnd.choice(STYLES)
    if not an:
        return rnd.choice(["cinematic", "emotional"])
    sc = np.array(an["score"])
    energy = float(np.mean(sc > 0.5)) if len(sc) else 0
    if fmt == "moment":
        return "cinematic" if energy < 0.35 else "actiune"
    if energy > 0.45:
        return rnd.choice(["actiune", "viral"])
    if energy < 0.2:
        return rnd.choice(["cinematic", "emotional", "documentar"])
    return rnd.choice(["viral", "cinematic", "comedy"])


def apply_style(e: Edit, style: str, frame: str = "auto", look: str = "auto", rnd: random.Random | None = None) -> Edit:
    rnd = rnd or random.Random(0)
    P = e.parts
    slow = [p for p in P if p.speed < 1.0]
    if style == "cinematic":
        e.letterbox, e.look, e.text_style, e.whoosh = True, "cald", "cinema", False
        for k, p in enumerate(P):
            if k and p.trans not in ("cut",):
                p.trans, p.td = rnd.choice(["fade", "fadeblack", "dissolve"]), 0.55
            p.push = max(p.push, 0.06)
        for p in slow:
            p.speed, p.speed_audio = 0.4, False
            p.end = p.start + (p.end - p.start) * 1.0
        e.music = e.music or _music_any()
    elif style == "comedy":
        e.look, e.text_style = "hdr", "comedy"
        for k, p in enumerate(P):
            if p.speed == 1.0 and not p.is_image:
                p.speed = 1.15
            if k:
                p.trans = "cut"
            p.zoom = 1.28 if k % 2 else 1.0
            p.push = 0.0
        if len(P) > 2:
            P[-2].freeze = 0.7
            tl, _ = timeline(P)
            e.sfx.append((tl[-2][1] - 0.7 - _td(P[-1]), "boing"))
    elif style == "actiune":
        e.look, e.text_style = "hdr", "box"
        for k, p in enumerate(P):
            if k:
                p.trans, p.td = rnd.choice(["fadewhite", "zoomin", "smoothleft", "cut"]), 0.2
        for p in slow:
            p.shake = True
        tl, _ = timeline(P)
        for k in range(1, len(P)):
            if P[k].trans == "fadewhite":
                e.sfx.append((max(0.0, tl[k][0]), "impact"))
    elif style == "documentar":
        e.look, e.text_style, e.whoosh = "natural", "doc", False
        for k, p in enumerate(P):
            if p.speed < 1.0:
                p.speed, p.speed_audio = 1.0, True
            p.zoom, p.push = 1.0, 0.03
            if k:
                p.trans, p.td = "fade", 0.4
    elif style == "emotional":
        e.look, e.text_style, e.whoosh = "cald", "cinema", False
        for k, p in enumerate(P):
            if not p.is_image:
                p.speed, p.speed_audio = 0.8, False
            if k:
                p.trans, p.td = "fade", 0.7
            p.push = 0.05
        e.music = e.music or _music_any()
    # frame + culori alese de tine (sau automat)
    if frame == "auto":
        if style == "cinematic":
            for p in slow:
                p.frame = "macro"
        elif style == "comedy" and len(P) > 2 and not P[-2].is_image:
            P[-2].frame = "reactie"
    elif frame != "normal":
        for k, p in enumerate(P):
            if p.is_image:
                continue
            if frame in ("macro", "reactie", "split"):
                if k % 2 == 0:   # alternat, să nu obosească ochiul
                    p.frame = frame
            else:
                p.frame = frame
    if look != "auto":
        e.look = look
    # sunetul: atmosfera potrivită stilului (regizorul AI o poate alege altfel) + riser înainte de slow-motion
    if not e.mood:
        e.mood = {"cinematic": "linistit", "emotional": "linistit", "documentar": "linistit",
                  "actiune": "epic", "viral": "epic", "comedy": "vesel"}.get(style, "")
        if style in ("cinematic", "actiune", "viral") and slow:
            e.mood = "suspans"
    tl, _ = timeline(P)
    for k, p in enumerate(P):
        if k and p.speed < 1.0:
            e.sfx.append((max(0.0, tl[k][0] - 1.2), "riser"))
            e.sfx.append((tl[k][0] + 0.05, "impact"))
            break
    return e


def _music_any() -> str:
    files = list(MUSIC.glob("**/*.mp3")) + list(MUSIC.glob("**/*.m4a"))
    return str(random.choice(files)) if files else ""


# ================= COLAJ „RECAP” (stil trailer) =================
def _top_moments(an: dict, n: int, gap: float = 2.0) -> list[float]:
    sc = np.array(an["score"], dtype=float)
    st = an["step"]
    out = []
    for i in np.argsort(-sc):
        t = i * st
        if all(abs(t - o) > gap for o in out) and t > 0.6 and t < an["duration"] - 1.5:
            out.append(round(float(t), 2))
        if len(out) >= n:
            break
    return out


def recap_variant(brand: dict, name: str, items: list[tuple[str, dict]], hook: dict, title: str,
                  photos: list[str] | None = None, seed: int = 0, look: str = "auto") -> dict:
    """„Ce s-a întâmplat vara asta”: tăieturi tot mai rapide, flash-uri, impact, apoi se oprește pe cea mai tare captură
    (imagine înghețată) cu titlul mare peste ea."""
    rnd = random.Random(seed)
    moments = []
    for src, an in items:
        for t in sorted(_top_moments(an, 4 if len(items) < 4 else 2)):
            moments.append((src, t, an["duration"]))
    moments = moments[:18]   # în ordinea reală: clipurile în ordinea încărcării, momentele în ordinea din clip
    best_src, best_an = max(items, key=lambda it: max(it[1]["score"]) if it[1]["score"] else 0)
    n = len(moments) + len(photos or [])
    parts: list[Part] = []
    pics = list(photos or [])
    for k, (src, t, d) in enumerate(moments):
        L = 0.95 - 0.6 * (k / max(1, n - 1))          # accelerează: de la ~1s la ~0.35s
        s = max(0.0, min(d - L - 0.05, t - L / 2))
        parts.append(Part(src, s, s + L, zoom=rnd.choice([1.0, 1.15, 1.3]), push=0.08,
                          trans=rnd.choice(["fadewhite", "cut", "cut", "zoomin"]) if k else "cut", td=0.12,
                          shake=rnd.random() < 0.25))
        if pics and k % 3 == 2:
            parts.append(Part(pics.pop(), dur=0.6, kenburns="in", trans="fadewhite", td=0.12))
    for ph in pics[:3]:
        parts.append(Part(ph, dur=0.55, kenburns="in", trans="cut", td=0.04))
    # finalul: cea mai tare captură, înghețată
    pk = _peak(best_an, 0, best_an["duration"])
    s = max(0.0, pk - 0.6)
    parts.append(Part(best_src, s, s + 1.2, speed=0.5, zoom=1.15, push=0.06, trans="fadewhite", td=0.2,
                      freeze=3.2, speed_audio=False))
    e = _edit(brand, parts, hook, with_music=True)
    e.music = e.music or _music_any()
    e.look = look if look != "auto" else rnd.choice(["hdr", "cald"])
    e.mood = "epic"
    e.whoosh = False
    e.letterbox = True
    tl, total = timeline(parts)
    e.title = title
    e.cta = ""
    e.title_at = total - 3.2
    e.sfx = [(a, "impact") for (a, b), p in zip(tl[1:], parts[1:]) if p.trans == "fadewhite"][:8]
    e.sfx.append((e.title_at, "impact"))
    e.hook_secs = 1.8
    r = _finish(e, name, None)
    return {**r, "fmt": "recap", "hook": hook["text"], "hook_style": hook["style"], "style": "trailer"}


# ================= REGIZOR PE MAI MULTE CLIPURI =================
TRANS_OK = {"cut", "fade", "fadewhite", "zoomin", "smoothleft", "smoothright", "dissolve", "fadeblack", "slideup", "circleopen"}


def multi_variant(brand: dict, name: str, sources: dict, plan: dict, seed: int = 0, style: str = "auto",
                  look: str = "auto", fmt: str = "film") -> dict:
    """sources: {asset_id: (cale, analiză)}. Planul vine de la regizorul AI."""
    rnd = random.Random(seed)
    parts: list[Part] = []
    order = {aid: i for i, aid in enumerate(sorted(sources))}   # id mai mic = încărcat mai devreme
    for k, sg in enumerate(logical_order(plan.get("segments", []), order)[:24]):
        try:
            src, an = sources[int(sg["asset"])]
            d = an["duration"]
            a, b = max(0.0, float(sg["start"])), min(d - 0.05, float(sg["end"]))
        except (KeyError, TypeError, ValueError):
            continue
        if b - a < 0.5:
            continue
        b = min(b, a + 5.0)
        sp = 0.5 if float(sg.get("speed", 1) or 1) < 0.9 else 1.0
        if sp < 1:
            b = min(b, a + 2.2)
        fr = sg.get("frame", "normal") if sg.get("frame") in ("normal", "macro", "reactie", "larg") else "normal"
        tr = sg.get("transition", "auto")
        fo = sg.get("focus") if isinstance(sg.get("focus"), dict) else {}
        parts.append(Part(src, a, b, speed=sp, frame=fr, text=str(sg.get("text", "") or "")[:40], push=0.05,
                          fx=float(fo.get("x", 0.5) or 0.5), fy=float(fo.get("y", 0.5) or 0.5),
                          zoom=1.15 if (sp < 1 or fo) else 1.0, trans=("cut" if not parts else (tr if tr in TRANS_OK else "auto")),
                          freeze=2.5 if sg.get("freeze") else 0.0, speed_audio=sp == 1.0))
    if len(parts) < 2:
        raise RuntimeError("Regizorul nu a găsit destule momente potrivite.")
    hook = plan.get("hook") or {"text": "", "style": "curiozitate"}
    e = _edit(brand, parts, hook, with_music=True)
    if plan.get("music") in ("linistit", "suspans", "epic", "vesel", "fara"):
        e.mood = plan["music"]
    if style == "auto":
        style = plan.get("style") if plan.get("style") in STYLES else "cinematic"
    e = apply_style(e, style, "auto", look, rnd)
    # apply_style poate schimba vitezele; păstrăm slow-motion-ul ales de regizor
    if plan.get("title") and parts[-1].freeze:
        tl, total = timeline(e.parts)
        e.title, e.title_at, e.cta = plan["title"], total - parts[-1].freeze, ""
        e.sfx.append((e.title_at, "impact"))
    r = _finish(e, name, None)
    return {**r, "fmt": fmt, "hook": hook.get("text", ""), "hook_style": hook.get("style", ""), "style": style,
            "frame": "auto", "look": e.look}
