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
from .config import DATA as DATA_DIR, PLAN_HOUR, PUBLIC_URL, TIMEZONE, brands
from .db import Asset, Clip, Job, Post, session
from .publish import networks
from .strategy.growth import plan_day

log = logging.getLogger(__name__)
class _Work:
    """Coadă persistentă: fiecare lucru se scrie în baza de date, ca să nu se piardă la repornire."""
    def __init__(self):
        self.q: "queue.Queue[tuple]" = queue.Queue()

    def put(self, item: tuple, _jid: int | None = None):
        import json as _json
        if _jid is None:
            with session() as s:
                j = Job(kind=item[0], args=_json.dumps(list(item[1:]), ensure_ascii=False, default=str))
                s.add(j)
                s.commit()
                s.refresh(j)
                _jid = j.id
        self.q.put((_jid, item))

    def get(self):
        return self.q.get()

    def task_done(self):
        self.q.task_done()

    def qsize(self):
        return self.q.qsize()


work = _Work()
CURRENT: dict = {}    # lucrarea în curs (pentru aplicație)
LABELS = {"asset": "Analizez materialul și fac variantele", "regen": "Refac clipul", "batch": "Film din materialele încărcate împreună",
          "recap": "Colaj recap", "film": "Clip la cererea ta", "remake": "Clipuri noi din material",
          "selected": "Film din materialele bifate", "propose": "Propuneri de la agent", "post": "Pregătesc postarea"}


def _mark(jid: int, status: str):
    with session() as s:
        j = s.get(Job, jid)
        if j:
            j.status = status
            s.add(j)
            s.commit()


def clear_all() -> int:
    """Golește coada: nimic din ce era programat nu se mai face (clipurile gata rămân)."""
    n = 0
    while True:
        try:
            work.q.get_nowait()
            work.q.task_done()
            n += 1
        except queue.Empty:
            break
    with session() as s:
        for j in s.exec(select(Job).where(Job.status.in_(["queued", "running"]))).all():
            j.status = "anulat"
            s.add(j)
        for a in s.exec(select(Asset).where(Asset.status.in_(["new", "processing"]))).all():
            a.status, a.error = "error", "Oprit. Apasă „Reia” sau „Fă clipuri noi”."
            s.add(a)
        for c in s.exec(select(Clip).where(Clip.status == "regenerare")).all():
            c.status = "nou"
            s.add(c)
        s.commit()
    (DATA_DIR / "busy").unlink(missing_ok=True)
    return n


def resume():
    """La pornire: reia tot ce era în lucru sau în coadă (și materialele rămase neterminate)."""
    import json as _json
    with session() as s:
        jobs_ = s.exec(select(Job).where(Job.status.in_(["queued", "running"])).order_by(Job.id)).all()
        pend = [(j.id, (j.kind, *_json.loads(j.args or "[]"))) for j in jobs_]
        queued_assets = {a for jid, it in pend if it[0] == "asset" for a in it[1:2]}
        stuck = s.exec(select(Asset).where(Asset.status.in_(["new", "processing"]))).all()
        for a in stuck:
            if a.id not in queued_assets:
                j = Job(kind="asset", args=_json.dumps([a.id]))
                s.add(j)
                s.commit()
                s.refresh(j)
                pend.append((j.id, ("asset", a.id)))
        for c in s.exec(select(Clip).where(Clip.status == "regenerare")).all():
            if not any(it[0] == "regen" and it[1] == c.id for _, it in pend):
                j = Job(kind="regen", args=_json.dumps([c.id]))
                s.add(j)
                s.commit()
                s.refresh(j)
                pend.append((j.id, ("regen", c.id)))
    for jid, it in pend:
        work.put(it, _jid=jid)
    if pend:
        log.info("Reiau %d lucrări rămase", len(pend))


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
        jid, (kind, *args) = work.get()
        _mark(jid, "running")
        busy = DATA_DIR / "busy"
        busy.write_text(kind)
        import time as _t
        from .video import render as _rd
        _rd.PROGRESS.update(pct=0.0, stage="")
        CURRENT.clear()
        CURRENT.update(id=jid, kind=kind, label=LABELS.get(kind, kind), started=_t.time(),
                       asset=args[0] if kind in ("asset", "remake") and args else None,
                       clip=args[0] if kind == "regen" and args else None)
        ok = True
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
            ok = False
            log.exception("job")
        finally:
            _mark(jid, "done" if ok else "error")
            CURRENT.clear()
            if work.qsize() == 0:
                busy.unlink(missing_ok=True)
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
        posts = [p for p in posts if not (p.remote_id or "").startswith(("inbox:", "manual"))]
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
    try:
        # o singură dată: golim coada veche (cererea lui Constantin de a lua testul de la zero)
        mark = DATA_DIR / "reset_1"
        if not mark.exists():
            clear_all()
            mark.write_text("ok")
        resume()
    except Exception:
        log.exception("reluare coadă")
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
