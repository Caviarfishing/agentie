"""Serverul aplicației: pagina de telefon + API."""
import os
import secrets
import shutil
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlmodel import select

from . import jobs
from .ai import brain
from .config import APP_PASSWORD, MEDIA, OUT, TIMEZONE, brand as get_brand, brands
from .db import Asset, Clip, Post, init_db, session
from .strategy.growth import learn, plan_day

app = FastAPI(title="Agenția TikTok Caviar Fishing")
security = HTTPBasic()
TZ = ZoneInfo(TIMEZONE)
UTC = ZoneInfo("UTC")


def auth(c: HTTPBasicCredentials = Depends(security)):
    if not secrets.compare_digest(c.password, APP_PASSWORD):
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})


@app.on_event("startup")
def _start():
    init_db()
    jobs.start()


@app.get("/", response_class=HTMLResponse, dependencies=[Depends(auth)])
def index():
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/files/{name}")
def files(name: str):
    """Clipurile generate sunt publice la adresa lor (Instagram și Facebook le preiau de aici)."""
    p = OUT / os.path.basename(name)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/api/brands", dependencies=[Depends(auth)])
def api_brands():
    return {k: {"name": v["name"], "accent": v["accent"], "platforms": v["platforms"]} for k, v in brands().items()}


@app.post("/api/upload", dependencies=[Depends(auth)])
async def upload(brand: str = Form(...), phrase: str = Form(""), files: list[UploadFile] = File(default=[])):
    get_brand(brand)
    batch = uuid.uuid4().hex[:8]
    ids = []
    with session() as s:
        for f in files:
            ext = Path(f.filename or "x").suffix.lower()
            kind = "photo" if ext in (".jpg", ".jpeg", ".png", ".webp", ".heic") else "video"
            dest = MEDIA / f"{brand}_{batch}_{uuid.uuid4().hex[:6]}{ext}"
            with dest.open("wb") as out:
                shutil.copyfileobj(f.file, out)
            if ext == ".heic":  # pozele de pe iPhone
                jpg = dest.with_suffix(".jpg")
                os.system(f"ffmpeg -v error -y -i '{dest}' '{jpg}'")
                dest = jpg
            a = Asset(brand=brand, kind=kind, path=str(dest), batch=batch)
            s.add(a)
            s.commit()
            s.refresh(a)
            ids.append(a.id)
        if phrase.strip():
            a = Asset(brand=brand, kind="phrase", text=phrase.strip(), batch=batch)
            s.add(a)
            s.commit()
            s.refresh(a)
            ids.append(a.id)
    for i in ids:
        jobs.work.put(("asset", i))
    jobs.work.put(("batch", brand, batch))
    return {"batch": batch, "assets": ids}


@app.get("/api/assets", dependencies=[Depends(auth)])
def assets(brand: str):
    with session() as s:
        rows = s.exec(select(Asset).where(Asset.brand == brand).order_by(Asset.id.desc()).limit(30)).all()
    return [{"id": a.id, "kind": a.kind, "status": a.status, "error": a.error,
             "name": Path(a.path).name if a.path else a.text[:40], "created": a.created.isoformat()} for a in rows]


def _clip_json(c: Clip):
    return {"id": c.id, "url": f"/files/{Path(c.path).name}", "thumb": f"/files/{Path(c.thumb).name}", "hook": c.hook,
            "fmt": c.fmt, "hook_style": c.hook_style, "duration": c.duration, "caption": c.caption, "hashtags": c.hashtags}


@app.get("/api/clips", dependencies=[Depends(auth)])
def clips(brand: str):
    with session() as s:
        rows = s.exec(select(Clip).where(Clip.brand == brand).order_by(Clip.id.desc()).limit(60)).all()
    return [_clip_json(c) for c in rows]


@app.get("/api/posts", dependencies=[Depends(auth)])
def posts(brand: str, status: str = "", days: int = 7):
    since = datetime.utcnow() - timedelta(days=2)
    until = datetime.utcnow() + timedelta(days=days)
    with session() as s:
        q = select(Post, Clip).where(Post.brand == brand, Post.clip_id == Clip.id, Post.scheduled_at >= since,
                                     Post.scheduled_at <= until)
        if status:
            q = q.where(Post.status == status)
        rows = s.exec(q.order_by(Post.scheduled_at)).all()
    return [{"id": p.id, "platform": p.platform, "status": p.status, "error": p.error, "caption": p.caption,
             "when": p.scheduled_at.replace(tzinfo=UTC).astimezone(TZ).strftime("%Y-%m-%dT%H:%M"),
             "views": p.views, "likes": p.likes, "comments": p.comments, "shares": p.shares, "clip": _clip_json(c)}
            for p, c in rows]


@app.post("/api/posts/{pid}", dependencies=[Depends(auth)])
def update_post(pid: int, action: str = Form(...), caption: str = Form(None), when: str = Form(None)):
    with session() as s:
        p = s.get(Post, pid)
        if not p:
            raise HTTPException(404)
        if caption is not None:
            p.caption = caption
        if when:
            p.scheduled_at = datetime.fromisoformat(when).replace(tzinfo=TZ).astimezone(UTC).replace(tzinfo=None)
        if action == "approve":
            p.status = "approved"
        elif action == "reject":
            p.status = "rejected"
        elif action == "pending":
            p.status = "pending"
        s.add(p)
        s.commit()
    return {"ok": True}


@app.post("/api/approve_all", dependencies=[Depends(auth)])
def approve_all(brand: str = Form(...)):
    with session() as s:
        rows = s.exec(select(Post).where(Post.brand == brand, Post.status == "pending")).all()
        for p in rows:
            p.status = "approved"
            s.add(p)
        s.commit()
    return {"approved": len(rows)}


@app.post("/api/plan", dependencies=[Depends(auth)])
def plan_now(brand: str = Form(...), day: str = Form("")):
    d = datetime.fromisoformat(day).replace(tzinfo=TZ) if day else None
    return {"created": len(plan_day(brand, d))}


@app.get("/api/insights", dependencies=[Depends(auth)])
def insights(brand: str, ai: bool = False):
    with session() as s:
        rows = s.exec(select(Post, Clip).where(Post.brand == brand, Post.clip_id == Clip.id,
                                               Post.status == "published")).all()
    tot = defaultdict(lambda: {"posts": 0, "views": 0, "likes": 0, "comments": 0, "shares": 0})
    table = []
    for p, c in rows:
        t = tot[p.platform]
        t["posts"] += 1
        for k in ("views", "likes", "comments", "shares"):
            t[k] += getattr(p, k)
        table.append({"fmt": c.fmt, "hook": c.hook_style, "ora": p.scheduled_at.replace(tzinfo=UTC).astimezone(TZ).hour,
                      "retea": p.platform, "views": p.views, "likes": p.likes, "comments": p.comments,
                      "shares": p.shares, "avg_watch": p.avg_watch, "durata": c.duration})
    best = sorted(((k, v) for k, v in learn(brand).items() if v[1] >= 2), key=lambda kv: -kv[1][0])[:8]
    out = {"totals": tot, "best": [{"platform": k[0], "kind": k[1], "value": k[2], "score": round(v[0], 2), "n": v[1]}
                                   for k, v in best], "published": len(rows)}
    if ai:
        out["review"] = brain.growth_review(get_brand(brand), table[-150:])
    return out
