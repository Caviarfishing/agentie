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
                p.status = "failed"
                p.error = "Rețeaua nu e conectată: descarcă clipul și postează-l manual."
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


def nightly():
    for key in brands():
        try:
            pipeline.daily_data_clip(key)
        except Exception:
            log.exception("clip zilnic")
        posts = plan_day(key)
        if posts:
            notify(f"{len(posts)} postări de aprobat", f"Planul de mâine pentru {brands()[key]['name']} e gata.")


def start():
    threading.Thread(target=_worker, daemon=True).start()
    sch = BackgroundScheduler(timezone=TIMEZONE)
    sch.add_job(publish_due, "interval", minutes=1, max_instances=1, coalesce=True)
    sch.add_job(refresh_metrics, "interval", hours=6, max_instances=1, coalesce=True)
    sch.add_job(nightly, "cron", hour=PLAN_HOUR, minute=0)
    sch.start()
    return sch
