"""Fluxul complet pentru ce încarci: analiză → idei AI → montaje → clipuri gata de postat."""
import json
import logging
import random
import traceback

import httpx
from sqlmodel import select

from .ai import brain
from .config import brand as get_brand
from .db import Asset, Clip, session
from .video.analyze import analyze, best_window
from .video.editor import (VIDEO_FMTS, multi_variant, photo_variant, recap_variant, slides_variant, story_variant, video_variant,
                           video_variants)
from .video.transcribe import transcribe

log = logging.getLogger(__name__)


def _save_clips(brand_key: str, asset_id, results: list[dict], ideas: dict):
    with session() as s:
        for r in results:
            if not ideas.get("caption") and r.get("caption"):
                ideas = {**ideas, "caption": r["caption"]}
            meta = dict(r.get("meta") or {})
            if r.get("edit"):
                meta["edit"] = r["edit"]
            s.add(Clip(brand=brand_key, asset_id=asset_id, path=r["path"], thumb=r["thumb"], duration=r["duration"],
                       hook=r["hook"], hook_style=r["hook_style"], fmt=r["fmt"],
                       style=r.get("style", ""), frame=r.get("frame", "auto"), look=r.get("look", "auto"),
                       meta=json.dumps(meta, ensure_ascii=False) if meta else "",
                       caption=ideas.get("caption", ""), hashtags=" ".join(ideas.get("hashtags", []))))
        s.commit()


def recent_hooks(brand_key: str, n: int = 40) -> list[str]:
    """Hook-urile deja folosite: agentul nu le mai repetă (text nou la fiecare video)."""
    with session() as s:
        return [c.hook for c in s.exec(select(Clip).where(Clip.brand == brand_key).order_by(Clip.id.desc()).limit(n)).all() if c.hook]


def _set(asset_id, **kw):
    with session() as s:
        a = s.get(Asset, asset_id)
        for k, v in kw.items():
            setattr(a, k, v)
        s.add(a)
        s.commit()


def process_asset(asset_id: int, force: bool = False):
    with session() as s:
        a = s.get(Asset, asset_id)
    if not a or (a.status == "done" and not force):
        return   # deja procesat (ex. l-a luat înainte un film din materialele bifate)
    b = get_brand(a.brand)
    _set(asset_id, status="processing")
    try:
        if a.kind == "video":
            from .video.render import proxy
            proxy(a.path)          # copia ușoară pentru montaj (o dată)
            an = analyze(a.path)
            words = transcribe(a.path)
            transcript = " ".join(w[2] for w in words)
            ideas = brain.video_ideas(b, a.path, an, transcript, avoid=recent_hooks(a.brand))
            from .strategy.growth import pick_style
            st = a.style if a.style != "auto" else pick_style(a.brand)
            res = video_variants(b, a.id, a.path, an, ideas, words, style=st, frame=a.frame, look=a.look)
            _save_clips(a.brand, a.id, res, ideas)
            _set(asset_id, status="done", analysis=json.dumps({"an": an, "ideas": ideas, "transcript": transcript},
                                                              ensure_ascii=False))
        elif a.kind == "phrase":
            sc = brain.phrase_script(b, a.text)
            broll = library(a.brand)
            if not broll:
                raise RuntimeError("Încarcă întâi măcar un video sau o poză: frazele se pun peste imaginile tale.")
            r = slides_variant(b, f"{a.brand}_{a.id}_fraza", broll, sc["hook"], sc["slides"], "fraza")
            _save_clips(a.brand, a.id, [r], sc)
            _set(asset_id, status="done", analysis=json.dumps(sc, ensure_ascii=False))
        elif a.kind == "photo":
            _set(asset_id, status="done")  # pozele se montează pe grupe, în process_batch
    except Exception as e:
        log.error(traceback.format_exc())
        _set(asset_id, status="error", error=str(e)[:500])


def process_batch(brand_key: str, batch: str):
    """După ce s-au procesat toate fișierele încărcate împreună: clip din poze + poveste din mai multe clipuri."""
    b = get_brand(brand_key)
    with session() as s:
        items = s.exec(select(Asset).where(Asset.brand == brand_key, Asset.batch == batch)).all()
    photos = [a for a in items if a.kind == "photo"]
    videos = [a for a in items if a.kind == "video" and a.status == "done"]
    if photos:
        p0 = photos[0]
        ideas = brain.photo_ideas(b, [p.path for p in photos], avoid=recent_hooks(brand_key))
        r = photo_variant(b, f"{brand_key}_{batch}_poze", [p.path for p in photos], ideas["hooks"][0], ideas.get("lines"),
                          style=p0.style, frame=p0.frame, look=p0.look)
        _save_clips(brand_key, photos[0].id, [r], ideas)
    if len(videos) >= 2:
        data = [json.loads(v.analysis) for v in videos]
        hook = data[0]["ideas"]["hooks"][3 % len(data[0]["ideas"]["hooks"])]
        v0 = videos[0]
        if brain.api_key():
            try:
                make_film(brand_key, "", [v.id for v in videos], style=v0.style, look=v0.look)
                return
            except Exception:
                log.error(traceback.format_exc())
        r = story_variant(b, f"{brand_key}_{batch}_poveste", [(v.path, d["an"]) for v, d in zip(videos, data)], hook,
                          style=v0.style, frame=v0.frame, look=v0.look)
        _save_clips(brand_key, videos[0].id, [r], data[0]["ideas"])
    if len(videos) >= 3 or (len(videos) >= 2 and photos):
        make_recap(brand_key, "", 0, [v.id for v in videos] + [p.id for p in photos])


def library(brand_key: str) -> list[tuple[str, float, float]]:
    """Imaginile de fundal ale brandului: cele mai bune momente din clipuri + pozele."""
    out = []
    with session() as s:
        for a in s.exec(select(Asset).where(Asset.brand == brand_key, Asset.status == "done")).all():
            if a.kind == "video" and a.analysis:
                an = json.loads(a.analysis)["an"]
                for L in (3, 6):
                    t0, t1 = best_window(an, L)
                    out.append((a.path, t0, t1))
            elif a.kind == "photo":
                out.append((a.path, 0, 0))
    random.shuffle(out)
    return out


def daily_data_clip(brand_key: str):
    """Clipul zilnic din datele aplicației (ex. nivelul Dunării). Sursa e setată în brands.json → data_source."""
    b = get_brand(brand_key)
    if not b.get("data_source"):
        return
    try:
        raw = httpx.get(b["data_source"], timeout=20).json()
    except Exception as e:
        log.warning("Date indisponibile: %s", e)
        return
    sc = brain.data_script(b, raw)
    broll = library(brand_key)
    if not broll:
        return
    from datetime import date
    r = slides_variant(b, f"{brand_key}_date_{date.today().isoformat()}", broll, sc["hook"], sc["slides"], "date")
    _save_clips(brand_key, None, [r], sc)


def remove_clip(clip_id: int):
    """Șterge fișierele clipului și postările lui nepublicate; păstrează rândul doar dacă a fost publicat (statistici)."""
    import os
    from .db import Post
    with session() as s:
        c = s.get(Clip, clip_id)
        if not c:
            return
        for f in (c.path, c.thumb):
            if f and os.path.exists(f):
                os.remove(f)
        published = False
        for p in s.exec(select(Post).where(Post.clip_id == clip_id)).all():
            if p.status == "published":
                published = True
            else:
                s.delete(p)
        if published:
            c.path, c.thumb, c.status = "", "", "sters"
            s.add(c)
        else:
            s.delete(c)
        s.commit()


def library_summary(brand_key: str, ids: list[int] | None = None, limit: int = 60) -> tuple[list[dict], dict]:
    """Ce știe agentul despre fiecare clip din galerie (scene, momente-cheie), pentru regizorul pe mai multe clipuri."""
    with session() as s:
        q = select(Asset).where(Asset.brand == brand_key, Asset.kind == "video", Asset.status == "done")
        if ids:
            q = q.where(Asset.id.in_(ids))
        rows = s.exec(q.order_by(Asset.id.desc()).limit(limit)).all()
    lib, sources = [], {}
    for a in rows:
        try:
            d = json.loads(a.analysis)
        except (ValueError, TypeError):
            continue
        an, ideas = d.get("an", {}), d.get("ideas", {})
        if not an:
            continue
        sources[a.id] = (a.path, an)
        lib.append({"asset": a.id, "data": a.created.strftime("%Y-%m-%d"), "durata": round(an["duration"], 1),
                    "descriere": ideas.get("description", ""), "scene": ideas.get("scenes", []),
                    "momente": ideas.get("key_moments", []) or [{"t": an.get("best_t"), "what": "cea mai multă acțiune"}],
                    "vorbit": d.get("transcript", "")[:300]})
    return lib, sources


VARIETY = ["cinematic", "actiune", "emotional", "viral", "comedy", "documentar"]


def remake_asset(asset_id: int, count: int = 3, style: str = "auto", frame: str = "auto", look: str = "auto") -> None:
    """Reface clipuri noi din același material încărcat (chiar dacă le-ai șters pe cele vechi).
    Fiecare are alt hook, altă tăietură și, pe „auto”, alt stil, ca să ai de unde alege."""
    with session() as s:
        a = s.get(Asset, asset_id)
    if not a:
        return
    b = get_brand(a.brand)
    count = max(1, min(10, int(count)))
    rnd = random.Random()
    if a.kind == "video" and a.analysis:
        d = json.loads(a.analysis)
        ideas = brain.video_ideas(b, a.path, d["an"], d.get("transcript", ""), avoid=recent_hooks(a.brand))
        hooks = ideas["hooks"] or brain._fallback_hooks(b)
        fmts = (["regizor"] if ideas.get("plan") else []) + ["teaser", "moment", "poveste"]
        styles = VARIETY[:]
        rnd.shuffle(styles)
        for i in range(count):
            seed = rnd.randint(1, 10 ** 6)
            st = style if style != "auto" else (styles[i % len(styles)] if i else "auto")
            try:
                r = video_variant(fmts[i % len(fmts)], b, a.id, a.path, d["an"], hooks[i % len(hooks)], seed=seed,
                                  style=st, frame=frame, look=look, plan=ideas.get("plan"))
                _save_clips(a.brand, a.id, [r], ideas)
            except Exception:
                log.error(traceback.format_exc())
    elif a.kind == "photo":
        with session() as s:
            photos = [p.path for p in s.exec(select(Asset).where(Asset.batch == a.batch, Asset.kind == "photo")).all()]
        for i in range(count):
            ideas = brain.photo_ideas(b, photos, avoid=recent_hooks(a.brand))
            seed = rnd.randint(1, 10 ** 6)
            r = photo_variant(b, f"{a.brand}_{a.batch}_poze_{seed}", photos, ideas["hooks"][0], ideas.get("lines"), seed=seed,
                              style=style if style != "auto" else VARIETY[i % len(VARIETY)], frame=frame, look=look)
            _save_clips(a.brand, a.id, [r], ideas)
    elif a.kind == "phrase":
        for i in range(count):
            sc = brain.phrase_script(b, a.text, avoid=recent_hooks(a.brand))
            seed = rnd.randint(1, 10 ** 6)
            r = slides_variant(b, f"{a.brand}_{a.id}_fraza_{seed}", library(a.brand), sc["hook"], sc["slides"], "fraza", seed=seed)
            _save_clips(a.brand, a.id, [r], sc)


def make_films(brand_key: str, request: str = "", count: int = 1) -> str:
    """„Generează 5 videoclipuri”: face atâtea filme câte ceri, fiecare cu altă idee."""
    import re as _re
    m = _re.search(r"\b(\d{1,2})\b", request or "")
    words = {"un": 1, "unul": 1, "doua": 2, "două": 2, "trei": 3, "patru": 4, "cinci": 5, "sase": 6, "șase": 6,
             "sapte": 7, "șapte": 7, "opt": 8, "noua": 9, "nouă": 9, "zece": 10}
    if count <= 1:
        if m:
            count = int(m.group(1))
        else:
            for w, n in words.items():
                if _re.search(rf"\b{w}\s+(clip|video|filme|filmulețe|postări)", (request or "").lower()):
                    count = n
                    break
    count = max(1, min(10, count))
    last = ""
    for i in range(count):
        try:
            last = make_film(brand_key, request, seed=random.randint(1, 10 ** 6),
                             style="auto" if i == 0 else VARIETY[i % len(VARIETY)])
        except Exception as e:
            log.error(traceback.format_exc())
            last = str(e)
    return f"{count} clipuri: {last}"[:200]


def propose_clips(brand_key: str, n: int = 3) -> str:
    """Propuneri de la agent: analizează toată galeria și face singur clipurile care i se par interesante."""
    from .db import get_setting, set_setting
    b = get_brand(brand_key)
    lib, sources = library_summary(brand_key)
    if not lib:
        return "Galeria e goală."
    done = json.loads(get_setting("propuneri_facute") or "[]")
    ideas = brain.propose(b, lib, n, done)
    made = 0
    for idea in ideas:
        ids = [int(x) for x in idea.get("assets", []) if int(x) in sources] or None
        try:
            make_film(brand_key, idea.get("request", idea.get("title", "")), ids, durata=idea.get("durata", ""))
            done.append(idea.get("title", ""))
            made += 1
        except Exception:
            log.error(traceback.format_exc())
    if not ideas:
        # fără regizor AI: alegem după analiza de mișcare/sunet — cele mai vii clipuri, ieșirile întregi și un recap
        rnd = random.Random()
        with session() as s:
            vids = s.exec(select(Asset).where(Asset.brand == brand_key, Asset.kind == "video", Asset.status == "done")).all()
        def energy(a):
            try:
                sc = json.loads(a.analysis)["an"]["score"]
                return sum(sorted(sc)[-20:])
            except Exception:
                return 0
        vids = sorted(vids, key=energy, reverse=True)
        batches = {}
        for v in vids:
            batches.setdefault(v.batch, []).append(v.id)
        plans = []
        if vids:
            plans.append(("remake", vids[0].id))
        for bt, ids in batches.items():
            if len(ids) >= 2:
                plans.append(("film", ids))
        if len(vids) >= 3:
            plans.append(("recap", None))
        while len(plans) < n and vids:
            plans.append(("remake", rnd.choice(vids[:5]).id))
        for kind, arg in plans[:n]:
            try:
                if kind == "remake":
                    remake_asset(arg, 1)
                elif kind == "film":
                    make_selected(brand_key, arg, 1, "30-60")
                else:
                    make_recap(brand_key, "", 90)
                made += 1
            except Exception:
                log.error(traceback.format_exc())
    set_setting("propuneri_facute", json.dumps(done[-60:], ensure_ascii=False))
    return f"{made} propuneri noi"


def make_selected(brand_key: str, ids: list[int], count: int = 2, durata: str = "30-60", request: str = "",
                  style: str = "auto", look: str = "auto") -> None:
    """Filme din materialele bifate de tine: fiecare variantă e altfel (altă poveste, alt stil, alt ritm)."""
    b = get_brand(brand_key)
    with session() as s:
        pending = [a.id for a in s.exec(select(Asset).where(Asset.id.in_(ids), Asset.status.in_(["new", "processing"]))).all()]
    for aid in pending:   # cele încă neanalizate se analizează acum, ca să intre în film
        process_asset(aid)
    with session() as s:
        rows = s.exec(select(Asset).where(Asset.id.in_(ids), Asset.status == "done")).all()
    vids = sorted([a for a in rows if a.kind == "video" and a.analysis], key=lambda a: a.id)
    pics = [a.path for a in rows if a.kind == "photo"]
    if not vids and pics:
        for i in range(count):
            ideas = brain.photo_ideas(b, pics, avoid=recent_hooks(brand_key))
            seed = random.randint(1, 10 ** 6)
            r = photo_variant(b, f"{brand_key}_sel_{seed}", pics, ideas["hooks"][0], ideas.get("lines"), seed=seed,
                              style=style if style != "auto" else VARIETY[i % len(VARIETY)], look=look)
            _save_clips(brand_key, rows[0].id, [r], ideas)
        return
    lo, hi = (int(x) for x in (durata if "-" in durata else "30-60").split("-"))
    for i in range(max(1, min(5, count))):
        seed = random.randint(1, 10 ** 6)
        st = style if style != "auto" else ("auto" if i == 0 else VARIETY[i % len(VARIETY)])
        try:
            if brain.api_key():
                make_film(brand_key, request, [a.id for a in vids], seed=seed, style=st, look=look, durata=durata)
                continue
            data = [json.loads(v.analysis) for v in vids]
            hooks = []
            for d in data:
                hooks += d.get("ideas", {}).get("hooks", [])
            hooks = [h for h in hooks if h.get("text") not in recent_hooks(brand_key)] or brain._fallback_hooks(b, recent_hooks(brand_key))
            r = story_variant(b, f"{brand_key}_sel_{seed}", [(v.path, d["an"]) for v, d in zip(vids, data)],
                              random.choice(hooks), seed=seed, style=st, look=look, total=random.uniform(lo, hi))
            r["fmt"] = "film"
            r["meta"] = {"assets": [a.id for a in vids], "request": request}
            _save_clips(brand_key, vids[0].id, [r], data[0].get("ideas", {}))
        except Exception:
            log.error(traceback.format_exc())


def make_film(brand_key: str, request: str = "", ids: list[int] | None = None, seed: int = 0,
              style: str = "auto", look: str = "auto", durata: str = "") -> str:
    """Un singur film din mai multe clipuri, gândit de regizorul AI (din cererea ta sau dintr-o ieșire)."""
    b = get_brand(brand_key)
    lib, sources = library_summary(brand_key, ids)
    if not lib:
        raise RuntimeError("Nu sunt clipuri procesate în galerie.")
    plan = brain.direct_multi(b, lib, request, avoid=recent_hooks(brand_key), durata=durata)
    if not plan:
        if not brain.api_key():
            # fără cheie AI: colaj automat din momentele cu cea mai multă acțiune
            make_recap(brand_key, "", 365, list(sources), look=look, seed=seed)
            return "fără regizor AI: am făcut un colaj automat"
        raise RuntimeError("Regizorul nu a putut face planul.")
    if not plan.get("segments"):
        return plan.get("why") or "N-am găsit clipuri potrivite cererii."
    seed = seed or random.randint(1, 10 ** 6)
    r = multi_variant(b, f"{brand_key}_film_{seed}", sources, plan, seed=seed, style=style, look=look,
                      fmt="cerere" if request else "film")
    r["meta"] = {"assets": list(sources) if not ids else ids, "request": request, "why": plan.get("why", "")}
    _save_clips(brand_key, next(iter(sources)), [r], {"caption": plan.get("caption", ""), "hashtags": plan.get("hashtags", [])})
    return plan.get("why", "gata")


RECAP_TITLES = ["VARA ASTA", "CE S-A ÎNTÂMPLAT", "DELTA, PE SCURT", "SEZONUL ĂSTA", "CAPTURILE ANULUI"]


def make_recap(brand_key: str, title: str = "", days: int = 90, asset_ids: list[int] | None = None,
               look: str = "auto", seed: int = 0) -> None:
    """Colaj recap tip trailer din clipurile (și pozele) din ultimele `days` zile sau din materialele date."""
    from datetime import datetime, timedelta
    b = get_brand(brand_key)
    with session() as s:
        q = select(Asset).where(Asset.brand == brand_key, Asset.status == "done")
        if asset_ids:
            q = q.where(Asset.id.in_(asset_ids))
        elif days:
            q = q.where(Asset.created >= datetime.utcnow() - timedelta(days=days))
        rows = s.exec(q.order_by(Asset.id.desc()).limit(40)).all()
    vids = [a for a in rows if a.kind == "video" and a.analysis]
    pics = [a.path for a in rows if a.kind == "photo"][:6]
    if not vids:
        raise RuntimeError("Pentru colaj ai nevoie de măcar un clip video procesat.")
    seed = seed or random.randint(1, 10 ** 6)
    rnd = random.Random(seed)
    title = title or rnd.choice(RECAP_TITLES)
    hook = brain.recap_hook(b, title, avoid=recent_hooks(brand_key))
    items = [(v.path, json.loads(v.analysis)["an"]) for v in sorted(vids, key=lambda v: v.id)]  # în ordinea reală
    r = recap_variant(b, f"{brand_key}_recap_{seed}", items, hook, title, photos=pics, seed=seed, look=look)
    r["meta"] = {"assets": [a.id for a in rows], "title": title}
    _save_clips(brand_key, vids[0].id, [r], {"caption": "", "hashtags": []})


def auto_post(clip_id: int, when: str = "") -> None:
    """Aprobare dintr-un tap: textul (mereu altul), hashtagurile, mențiunile și ora se aleg singure."""
    from datetime import datetime
    from .db import Post, get_setting
    from .strategy.growth import suggest_time
    with session() as s:
        c = s.get(Clip, clip_id)
        a = s.get(Asset, c.asset_id) if c and c.asset_id else None
        prev = [p.caption for p in s.exec(select(Post).where(Post.brand == c.brand).order_by(Post.id.desc()).limit(8)).all()] if c else []
        if not c or s.exec(select(Post).where(Post.clip_id == clip_id, Post.status.in_(["pending", "approved"]))).first():
            return
    desc, tr = "", ""
    if a and a.analysis:
        try:
            d = json.loads(a.analysis)
            _i = d.get("ideas") or {}
            desc = (_i.get("description", "") + " Scene: " + "; ".join(str(x.get("what", "")) for x in _i.get("scenes", [])[:8])).strip()
            desc = desc
            tr = d.get("transcript", "")
        except (ValueError, AttributeError):
            pass
    r = brain.post_text(get_brand(c.brand), c.hook, c.fmt, desc, tr, get_setting("mentions").split(),
                        get_setting("hashtags").split(), "\n---\n".join(prev)[:1500])
    caption = "\n\n".join(x for x in (r["text"].strip(), music_credit(c), " ".join(r["mentions"]), " ".join(r["hashtags"])) if x)
    at = suggest_time(c.brand, as_utc=True) if not when else datetime.fromisoformat(when)
    with session() as s:
        s.add(Post(brand=c.brand, clip_id=c.id, platform="tiktok", caption=caption[:2200], scheduled_at=at, status="approved"))
        s.commit()


def regenerate_clip(clip_id: int, style: str = "auto", frame: str = "auto", look: str = "auto",
                    hook_text: str = "", keep_status: bool = False):
    """Regenerează: altă variantă din același material (alt hook, alte tăieturi, tranziții, zoom-uri). Cea veche dispare."""
    with session() as s:
        c = s.get(Clip, clip_id)
        a = s.get(Asset, c.asset_id) if c and c.asset_id else None
    if not c:
        return
    b = get_brand(c.brand)
    seed = random.randint(1, 10 ** 6)
    avoid = [c.hook] + recent_hooks(c.brand)
    kw = {"style": style, "frame": frame, "look": look}
    try:
        if c.fmt in VIDEO_FMTS and a and a.analysis:
            d = json.loads(a.analysis)
            ideas = brain.video_ideas(b, a.path, d["an"], d.get("transcript", ""), avoid=avoid)
            hook = next((h for h in ideas["hooks"] if h["text"] != c.hook), ideas["hooks"][0])
            if hook_text:
                hook = {"text": hook_text, "style": "propriu"}
            fmt = c.fmt if (c.fmt != "regizor" or ideas.get("plan")) else "teaser"
            r = video_variant(fmt, b, a.id, a.path, d["an"], hook, seed=seed, plan=ideas.get("plan"), **kw)
        elif c.fmt == "poveste-multi" and a:
            with session() as s:
                vids = [v for v in s.exec(select(Asset).where(Asset.batch == a.batch, Asset.kind == "video",
                                                              Asset.status == "done")).all()]
            data = [json.loads(v.analysis) for v in vids]
            hooks = [h for h in data[0]["ideas"]["hooks"] if h["text"] != c.hook] or brain._fallback_hooks(b)
            ideas = data[0]["ideas"]
            r = story_variant(b, f"{c.brand}_{a.batch}_poveste_{seed}", [(v.path, x["an"]) for v, x in zip(vids, data)],
                              random.choice(hooks), seed=seed, **kw)
        elif c.fmt == "poze" and a:
            with session() as s:
                photos = [p.path for p in s.exec(select(Asset).where(Asset.batch == a.batch, Asset.kind == "photo")).all()]
            ideas = brain.photo_ideas(b, photos, avoid=avoid)
            hook = next((h for h in ideas["hooks"] if h["text"] != c.hook), ideas["hooks"][0])
            if hook_text:
                hook = {"text": hook_text, "style": "propriu"}
            r = photo_variant(b, f"{c.brand}_{a.batch}_poze_{seed}", photos, hook, ideas.get("lines"), seed=seed, **kw)
        elif c.fmt == "fraza" and a:
            ideas = brain.phrase_script(b, a.text, avoid=avoid)
            r = slides_variant(b, f"{c.brand}_{a.id}_fraza_{seed}", library(c.brand), ideas["hook"], ideas["slides"], "fraza", seed=seed)
        elif c.fmt in ("film", "cerere"):
            m = json.loads(c.meta or "{}")
            make_film(c.brand, m.get("request", ""), m.get("assets"), seed=seed, style=style, look=look)
            remove_clip(clip_id)
            return
        elif c.fmt == "recap":
            m = json.loads(c.meta or "{}")
            make_recap(c.brand, m.get("title", ""), 90, m.get("assets"), look=look, seed=seed)
            remove_clip(clip_id)
            return
        else:
            _set_clip(clip_id, status="nou")
            return
        _save_clips(c.brand, c.asset_id, [r], ideas)
        if keep_status and c.status in ("aprobat",):
            with session() as s:
                last = s.exec(select(Clip).where(Clip.brand == c.brand).order_by(Clip.id.desc())).first()
                if last:
                    last.status = "aprobat"
                    s.add(last)
                    s.commit()
        remove_clip(clip_id)
    except Exception:
        log.error(traceback.format_exc())


def _set_clip(clip_id, **kw):
    with session() as s:
        c = s.get(Clip, clip_id)
        if c:
            for k, v in kw.items():
                setattr(c, k, v)
            s.add(c)
            s.commit()


def retext_clip(clip_id: int, hook: str, texts: list[str]) -> None:
    """Același montaj, cu textele scrise de tine (hook-ul și textele de pe bucăți)."""
    import os
    import random as _r
    from .config import OUT
    from .video.render import edit_from_dict, render
    with session() as s:
        c = s.get(Clip, clip_id)
    if not c:
        return
    try:
        meta = json.loads(c.meta or "{}")
        e = edit_from_dict(meta["edit"])
        e.hook = hook.strip()
        for p, t in zip(e.parts, texts):
            p.text = (t or "").strip()[:60]
        out = str(OUT / f"{c.brand}_txt_{clip_id}_{_r.randint(1000, 9999)}.mp4")
        r = render(e, out)
        old = (c.path, c.thumb)
        meta["edit"] = r["edit"]
        _set_clip(clip_id, path=r["path"], thumb=r["thumb"], duration=r["duration"], hook=e.hook,
                  meta=json.dumps(meta, ensure_ascii=False))
        for f in old:
            if f and os.path.exists(f) and f not in (r["path"], r["thumb"]):
                os.remove(f)
    except Exception:
        log.error(traceback.format_exc())


def remusic_clip(clip_id: int, mood: str, other: bool = True) -> None:
    """Același montaj, cu altă muzică de fundal (sau fără)."""
    import os
    import random as _r
    from . import music_library as ml
    from .config import OUT
    from .video.render import edit_from_dict, render
    with session() as s:
        c = s.get(Clip, clip_id)
    if not c:
        return
    try:
        meta = json.loads(c.meta or "{}")
        e = edit_from_dict(meta["edit"])
        if mood == "fara":
            e.music, e.mood = "", "fara"
        else:
            if not ml.tracks(mood):
                ml.fill(mood)
            e.mood = mood
            e.music = ml.pick(mood, exclude=e.music if other else "")
        out = str(OUT / f"{c.brand}_mus_{clip_id}_{_r.randint(1000, 9999)}.mp4")
        r = render(e, out)
        old = (c.path, c.thumb)
        meta["edit"] = r["edit"]
        _set_clip(clip_id, path=r["path"], thumb=r["thumb"], duration=r["duration"], meta=json.dumps(meta, ensure_ascii=False))
        for f in old:
            if f and os.path.exists(f) and f not in (r["path"], r["thumb"]):
                os.remove(f)
    except Exception:
        log.error(traceback.format_exc())


def music_credit(clip: Clip) -> str:
    from . import music_library as ml
    try:
        m = json.loads(clip.meta or "{}").get("edit", {}).get("music", "")
        return ml.credit(m) if m else ""
    except Exception:
        return ""
