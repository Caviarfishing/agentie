"""Ce face agentul singur: procesează ce încarci, pregătește planul zilnic, publică la oră, citește rezultatele, învață."""
import logging
import os
import queue
import threading
from datetime import datetime, timedelta

import httpx
from apscheduler.schedulers.background import BackgroundScheduler
from sqlmodel import select

from . import pipeline
from .config import PLAN_HOUR, PUBLIC_URL, TIMEZONE, brands
from .db import Clip, Post, session
from .publish import networks
from .strategy.growth import plan_day

log = logging.getLogger(__name__)
work: "queue.Queue[tuple]" = queue.Queue()


def notify(title: str, msg: str, url: str = ""):
    """Notificare pe telefon prin aplicația gratuită ntfy (setezi NTFY_TOPIC în .env și te abonezi în ntfy la același nume)."""
    topic = os.getenv("NTFY_TOPIC")
    if not topic:
        return
    try:
        httpx.post(f"https://ntfy.sh/{topic}", content=msg.encode(), headers={"Title": title, "Click": url or PUBLIC_URL}, timeout=15)
    except Exception as e:
        log.warning("ntfy: %s", e)


def _worker():
    while True:
        kind, *args = work.get()
        try:
            if kind == "asset":
                pipeline.process_asset(*args)
            elif kind == "regen":
                pipeline.regenerate_clip(*args)
            elif kind == "propose":
                msg = pipeline.propose_clips(*args)
                notify("Propuneri noi de la agent", msg + ". Le găsești în fila Noi.")
            elif kind == "selected":
                pipeline.make_selected(*args)
                notify("Filmele din clipurile alese sunt gata", "Le găsești în fila Noi.")
            elif kind == "retext":
                pipeline.retext_clip(*args)
            elif kind == "remake":
                pipeline.remake_asset(*args)
                notify("Clipuri noi gata", "Le găsești în fila Noi.")
            elif kind == "film":
                why = pipeline.make_films(*args)
                notify("Clipul cerut e gata", (why or "Îl găsești în fila Noi.")[:200])
            elif kind == "recap":
                pipeline.make_recap(*args)
            elif kind == "post":
                pipeline.auto_post(*args)
            elif kind == "batch":
                pipeline.process_batch(*args)
                notify("Clipuri noi gata", "Agentul a terminat montajele. Intră să le vezi.")
        except Exception:
            log.exception("job")
        finally:
            work.task_done()


def publish_due():
    now = datetime.utcnow()
    with session() as s:
        due = s.exec(select(Post).where(Post.status == "approved", Post.scheduled_at <= now)).all()
        for p in due:
            clip = s.get(Clip, p.clip_id)
            try:
                p.remote_id = networks.publish(p.brand, p.platform, clip.path, p.caption, clip.hook)
                p.status = "published"
            except networks.NotConfigured:
                # rămâne programat: pleacă singur imediat ce conectezi TikTok
                if p.error != "Așteaptă conectarea TikTok":
                    p.error = "Așteaptă conectarea TikTok"
                    s.add(p)
                    s.commit()
                continue
            except Exception as e:
                p.status = "failed"
                p.error = str(e)[:500]
            s.add(p)
            s.commit()


def refresh_metrics():
    since = datetime.utcnow() - timedelta(days=21)
    with session() as s:
        posts = s.exec(select(Post).where(Post.status == "published", Post.scheduled_at >= since, Post.remote_id != "")).all()
        groups = {}
        for p in posts:
            groups.setdefault((p.brand, p.platform), []).append(p)
        for (b, plat), ps in groups.items():
            try:
                m = networks.metrics(b, plat, [p.remote_id for p in ps])
            except Exception as e:
                log.warning("metrici %s/%s: %s", b, plat, e)
                continue
            for p in ps:
                d = m.get(p.remote_id)
                if d:
                    for k, v in d.items():
                        setattr(p, k, v)
                    p.metrics_at = datetime.utcnow()
                    s.add(p)
        s.commit()


def cleanup(days: int = 14):
    """Șterge fișierele vechi ca să nu se umple discul: clipurile deja postate sau respinse peste tot,
    originalele lor și fișierele temporare de montaj. Statisticile rămân în baza de date."""
    import shutil
    from .config import TMP
    from .db import Asset
    limit = datetime.utcnow() - timedelta(days=days)
    with session() as s:
        for c in s.exec(select(Clip).where(Clip.created < limit)).all():
            posts = s.exec(select(Post).where(Post.clip_id == c.id)).all()
            if posts and all(p.status in ("published", "rejected", "failed") for p in posts):
                for f in (c.path, c.thumb):
                    if f and os.path.exists(f):
                        os.remove(f)
        for a in s.exec(select(Asset).where(Asset.created < limit, Asset.status == "done")).all():
            clips = s.exec(select(Clip).where(Clip.asset_id == a.id)).all()
            if a.path and os.path.exists(a.path) and clips and all(not os.path.exists(c.path) for c in clips):
                os.remove(a.path)
    for d in TMP.glob("render_*"):
        shutil.rmtree(d, ignore_errors=True)


def nightly():
    for key in brands():
        try:
            pipeline.daily_data_clip(key)
        except Exception:
            log.exception("clip zilnic")
        try:
            from . import music_library
            music_library.fill_all()
        except Exception:
            log.exception("muzică")
        try:   # în fiecare noapte agentul trece prin galerie și propune clipuri noi
            pipeline.propose_clips(key, 3)
        except Exception:
            log.exception("propuneri")
        posts = plan_day(key)
        if posts:
            notify(f"{len(posts)} postări de aprobat", f"Planul de mâine pentru {brands()[key]['name']} e gata.")


def start():
    threading.Thread(target=_worker, daemon=True).start()
    from . import music_library   # biblioteca de muzică gratuită se completează singură în fundal
    threading.Thread(target=music_library.fill_all, daemon=True).start()
    sch = BackgroundScheduler(timezone=TIMEZONE)
    sch.add_job(publish_due, "interval", minutes=1, max_instances=1, coalesce=True)
    sch.add_job(refresh_metrics, "interval", hours=6, max_instances=1, coalesce=True)
    sch.add_job(nightly, "cron", hour=PLAN_HOUR, minute=0)
    sch.add_job(cleanup, "cron", hour=4, minute=30)
    sch.start()
    return sch
