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
from .video.editor import photo_variant, slides_variant, story_variant, video_variants
from .video.transcribe import transcribe

log = logging.getLogger(__name__)


def _save_clips(brand_key: str, asset_id, results: list[dict], ideas: dict):
    with session() as s:
        for r in results:
            s.add(Clip(brand=brand_key, asset_id=asset_id, path=r["path"], thumb=r["thumb"], duration=r["duration"],
                       hook=r["hook"], hook_style=r["hook_style"], fmt=r["fmt"],
                       caption=ideas.get("caption", ""), hashtags=" ".join(ideas.get("hashtags", []))))
        s.commit()


def _set(asset_id, **kw):
    with session() as s:
        a = s.get(Asset, asset_id)
        for k, v in kw.items():
            setattr(a, k, v)
        s.add(a)
        s.commit()


def process_asset(asset_id: int):
    with session() as s:
        a = s.get(Asset, asset_id)
    b = get_brand(a.brand)
    _set(asset_id, status="processing")
    try:
        if a.kind == "video":
            an = analyze(a.path)
            words = transcribe(a.path)
            transcript = " ".join(w[2] for w in words)
            ideas = brain.video_ideas(b, a.path, an, transcript)
            res = video_variants(b, a.id, a.path, an, ideas, words)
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
        ideas = brain.photo_ideas(b, [p.path for p in photos])
        r = photo_variant(b, f"{brand_key}_{batch}_poze", [p.path for p in photos], ideas["hooks"][0], ideas.get("lines"))
        _save_clips(brand_key, photos[0].id, [r], ideas)
    if len(videos) >= 2:
        data = [json.loads(v.analysis) for v in videos]
        hook = data[0]["ideas"]["hooks"][3 % len(data[0]["ideas"]["hooks"])]
        r = story_variant(b, f"{brand_key}_{batch}_poveste", [(v.path, d["an"]) for v, d in zip(videos, data)], hook)
        _save_clips(brand_key, videos[0].id, [r], data[0]["ideas"])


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
