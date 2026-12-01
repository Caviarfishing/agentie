"""Serverul aplicației: pagina de telefon + API."""
import hashlib
import os
import time
import secrets
import shutil
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Request, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlmodel import select

from . import jobs
from .ai import brain
from .config import APP_PASSWORD, DATA, MEDIA, PASSFILE, OUT, TIMEZONE, brand as get_brand, brands
from .db import Asset, Clip, Post, get_setting, init_db, session, set_setting
from .strategy.growth import learn, plan_day

app = FastAPI(title="Agenția TikTok Caviar Fishing")
security = HTTPBasic()
TZ = ZoneInfo(TIMEZONE)
UTC = ZoneInfo("UTC")


def _h(p: str) -> str:
    return hashlib.sha256(p.encode()).hexdigest()


def _stored() -> str:
    if APP_PASSWORD:
        return _h(APP_PASSWORD)
    return PASSFILE.read_text().strip() if PASSFILE.exists() else ""


def _secret() -> bytes:
    f = DATA / "cookie.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip().encode()


def _token() -> str:
    import hmac
    return hmac.new(_secret(), _stored().encode(), "sha256").hexdigest()


def _ok(request: Request) -> bool:
    st = _stored()
    if not st:
        return False
    ck = request.cookies.get("ac", "")
    if ck and secrets.compare_digest(ck, _token()):
        return True
    h = request.headers.get("authorization", "")
    if h.lower().startswith("basic "):
        import base64
        _, _, p = base64.b64decode(h[6:]).decode("utf-8", "replace").partition(":")
        return secrets.compare_digest(_h(p), st)
    return False


def auth(request: Request):
    if not _ok(request):
        raise HTTPException(401, "Neautentificat")


def _logged(resp):
    resp.set_cookie("ac", _token(), max_age=3600 * 24 * 365, httponly=True, secure=True, samesite="lax")
    return resp


SETUP = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Alege parola</title><link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/icons/apple-touch-icon.png"><style>body{margin:0;background:#0B1A2E;color:#F3F5F8;font:16px system-ui;display:flex;min-height:100vh;align-items:center;justify-content:center}
form{width:min(92vw,380px);display:flex;flex-direction:column;gap:12px}input,button{font:inherit;padding:14px;border-radius:12px;border:1px solid #22395A;background:#13263F;color:#F3F5F8}
button{background:#E9B949;color:#1B1300;font-weight:700;border:0}</style></head><body><form method="post" action="/setup">
<h1 style="font-size:22px;margin:0">Agent Caviar</h1><p style="margin:0;color:#A9B6C8">Alege parola cu care vei intra în aplicație (minim 8 caractere).</p>
<label for="p">Parola nouă</label><input id="p" name="parola" type="password" minlength="8" required autocomplete="new-password">
<button>Salvează parola și intră</button></form></body></html>"""

LOGIN = SETUP.replace('action="/setup"', 'action="/login"').replace(
    "Alege parola cu care vei intra în aplicație (minim 8 caractere).", "Scrie parola ca să intri.").replace(
    "Parola nouă", "Parola").replace('minlength="8" ', "").replace("new-password", "current-password").replace(
    "Salvează parola și intră", "Intră").replace("<title>Alege parola</title>", "<title>Agent Caviar</title>")


@app.get("/setup", response_class=HTMLResponse)
def setup_page():
    if _stored():
        return RedirectResponse("/login")
    return SETUP


@app.get("/login", response_class=HTMLResponse)
def login_page(err: int = 0):
    if not _stored():
        return RedirectResponse("/setup")
    return LOGIN.replace("Scrie parola ca să intri.", "Parolă greșită. Încearcă din nou.") if err else LOGIN


@app.post("/login")
def login(parola: str = Form(...)):
    if _stored() and secrets.compare_digest(_h(parola.strip()), _stored()):
        return _logged(RedirectResponse("/", status_code=303))
    time.sleep(1)
    return RedirectResponse("/login?err=1", status_code=303)


@app.post("/setup")
def setup_save(parola: str = Form(...)):
    # parola se poate alege o singură dată, în primele 24 de ore după instalare
    if _stored():
        return RedirectResponse("/login", status_code=303)
    first = DATA / "instalat"
    if not first.exists():
        first.write_text(str(time.time()))
    if time.time() - float(first.read_text() or 0) > 86400 * 3:
        return HTMLResponse(SETUP.replace("Alege parola cu care", "Timpul pentru alegerea parolei a expirat. Cere-i lui Claude să-l redeschidă. Parola cu care"), 403)
    if len(parola.strip()) < 8:
        return HTMLResponse(SETUP.replace("(minim 8 caractere).", "(minim 8 caractere). <b style='color:#F87171'>Parola e prea scurtă.</b>"))
    PASSFILE.write_text(_h(parola.strip()))
    return _logged(RedirectResponse("/", status_code=303))


def _dedupe_posts():
    """Curăță dublurile din calendar: pentru fiecare clip rămâne o singură postare nepublicată (cea mai nouă)."""
    with session() as s:
        rows = s.exec(select(Post).where(Post.status != "published").order_by(Post.id.desc())).all()
        seen = set()
        for p in rows:
            if p.clip_id in seen:
                s.delete(p)
            seen.add(p.clip_id)
        s.commit()


@app.on_event("startup")
def _start():
    if not (DATA / "instalat").exists():
        (DATA / "instalat").write_text(str(time.time()))
    init_db()
    try:
        _dedupe_posts()
    except Exception:
        pass
    jobs.start()


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    if not _stored():
        return RedirectResponse("/setup")
    if not _ok(request):
        return RedirectResponse("/login")
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")


STATIC = Path(__file__).parent / "static"


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/icons/{name}")
def icons(name: str):
    p = STATIC / "icons" / os.path.basename(name)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


@app.get("/files/{name}")
def files(name: str):
    """Clipurile generate sunt publice la adresa lor (Instagram și Facebook le preiau de aici)."""
    p = OUT / os.path.basename(name)
    if not p.exists():
        raise HTTPException(404)
    return FileResponse(p)


# ---------- administrare (pentru Claude, cu cheie separată; parola ta rămâne doar a ta) ----------
import collections
import logging
LOGBUF: "collections.deque[str]" = collections.deque(maxlen=300)


class _Buf(logging.Handler):
    def emit(self, rec):
        try:
            LOGBUF.append(f"{datetime.utcnow():%H:%M:%S} {rec.levelname} {rec.name}: {self.format(rec)[-1500:]}")
        except Exception:
            pass


logging.getLogger().addHandler(_Buf())
logging.getLogger().setLevel(logging.INFO)


def _admin(tok: str):
    f = Path(__file__).parent / "admin.sha256"
    want = f.read_text().strip() if f.exists() else ""
    if not want or not secrets.compare_digest(_h(tok), want):
        raise HTTPException(404)


@app.post("/hook")
def hook():
    """GitHub anunță că e cod nou → actualizatorul îl ia în câteva secunde (nu primește nimic altceva)."""
    (DATA / "update.now").write_text(str(time.time()))
    return {"ok": True}


@app.get("/admin/{tok}/status")
def admin_status(tok: str):
    _admin(tok)
    import subprocess
    with session() as s:
        assets = s.exec(select(Asset).order_by(Asset.id.desc()).limit(40)).all()
        clips = s.exec(select(Clip)).all()
        posts = s.exec(select(Post).order_by(Post.id.desc()).limit(20)).all()
    ver = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split("\n")[0]
    vf = DATA / "VERSION" if (DATA / "VERSION").exists() else Path(__file__).parent.parent / "VERSION"
    commit = vf.read_text().strip() if vf.exists() else ""
    cnt = defaultdict(int)
    for c in clips:
        cnt[c.status] += 1
    return {"commit": commit, "ffmpeg": ver, "queue": jobs.work.qsize(), "clips": cnt,
            "assets": [{"id": a.id, "kind": a.kind, "status": a.status, "style": a.style, "error": a.error[-700:]} for a in assets],
            "posts": [{"id": p.id, "status": p.status, "when": p.scheduled_at.isoformat(), "error": p.error[-300:]} for p in posts],
            "log": list(LOGBUF)[-60:]}


@app.get("/admin/{tok}/requeue_unpublished")
def admin_requeue(tok: str):
    """Postările căzute doar pentru că TikTok nu era conectat revin la „programat”."""
    _admin(tok)
    with session() as s:
        rows = s.exec(select(Post).where(Post.status == "failed", Post.error.contains("nu e conectat"))).all()
        for p in rows:
            p.status, p.error = "approved", "Așteaptă conectarea TikTok"
            s.add(p)
        s.commit()
    return {"requeued": len(rows)}


@app.get("/admin/{tok}/retry_jobs")
def admin_retry_jobs(tok: str, kind: str = "selected", since_min: int = 0):
    """Repune în coadă lucrările căzute (ex. filmele din materialele bifate)."""
    import json as _json
    from .db import Job
    _admin(tok)
    with session() as s:
        q = select(Job).where(Job.kind == kind)
        if since_min:
            q = q.where(Job.created >= datetime.utcnow() - timedelta(minutes=since_min), Job.status.in_(["done", "error"]))
        else:
            q = q.where(Job.status == "error")
        rows = s.exec(q).all()
        items = [(j.kind, *_json.loads(j.args or "[]")) for j in rows]
        for j in rows:
            j.status = "done"
            s.add(j)
        s.commit()
    for it in items:
        jobs.work.put(tuple(it))
    return {"requeued": len(items)}


@app.get("/admin/{tok}/retry_posts")
def admin_retry_posts(tok: str):
    """Postările căzute revin la programat (pleacă la următorul minut)."""
    _admin(tok)
    with session() as s:
        rows = s.exec(select(Post).where(Post.status == "failed")).all()
        for p in rows:
            p.status, p.error = "approved", ""
            p.scheduled_at = datetime.utcnow()
            s.add(p)
        s.commit()
    return {"retried": len(rows)}


@app.get("/admin/{tok}/retry_errors")
def admin_retry(tok: str):
    """Reia montajul pentru fișierele cu eroare."""
    _admin(tok)
    with session() as s:
        rows = s.exec(select(Asset).where(Asset.status == "error")).all()
        ids = [a.id for a in rows]
        for a in rows:
            a.status, a.error = "new", ""
            s.add(a)
        s.commit()
    for i in ids:
        jobs.work.put(("asset", i))
    return {"retried": ids}


@app.get("/admin/{tok}/clear_errors")
def admin_clear(tok: str):
    """Scoate din listă fișierele cu eroare (fără să șteargă clipurile bune)."""
    _admin(tok)
    with session() as s:
        rows = s.exec(select(Asset).where(Asset.status == "error")).all()
        for a in rows:
            s.delete(a)
        s.commit()
    return {"cleared": len(rows)}


@app.get("/api/brands", dependencies=[Depends(auth)])
def api_brands():
    return {k: {"name": v["name"], "accent": v["accent"], "platforms": v["platforms"]} for k, v in brands().items()}


def _prefs(style: str, frame: str, look: str) -> dict:
    from .video.editor import FRAMES, LOOK_NAMES, STYLES
    return {"style": style if style in STYLES else "auto", "frame": frame if frame in FRAMES else "auto",
            "look": look if look in LOOK_NAMES else "auto"}


@app.post("/api/upload", dependencies=[Depends(auth)])
async def upload(brand: str = Form(...), phrase: str = Form(""), files: list[UploadFile] = File(default=[]),
                 style: str = Form("auto"), frame: str = Form("auto"), look: str = Form("auto")):
    get_brand(brand)
    pref = _prefs(style, frame, look)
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
            a = Asset(brand=brand, kind=kind, path=str(dest), batch=batch, **pref)
            s.add(a)
            s.commit()
            s.refresh(a)
            ids.append(a.id)
        if phrase.strip():
            a = Asset(brand=brand, kind="phrase", text=phrase.strip(), batch=batch, **pref)
            s.add(a)
            s.commit()
            s.refresh(a)
            ids.append(a.id)
    for i in ids:
        jobs.work.put(("asset", i))
    jobs.work.put(("batch", brand, batch))
    return {"batch": batch, "assets": ids}


# ---------- Google Photos ----------
@app.get("/google/connect", dependencies=[Depends(auth)])
def google_connect():
    from . import gphotos
    cid, sec = gphotos.app_keys()
    if not (cid and sec):
        raise HTTPException(400, "Pune întâi Client ID și Client secret Google în Setări.")
    st = secrets.token_urlsafe(16)
    set_setting("g_oauth", st)
    return RedirectResponse(gphotos.auth_url(st))


@app.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    from . import gphotos
    if not _ok(request):
        return RedirectResponse("/login")
    st = get_setting("g_oauth")
    if error or not code or not st or not secrets.compare_digest(state, st):
        return HTMLResponse(f"<p style='font:18px system-ui;padding:20px'>Conectarea Google nu a mers: {error or 'cerere invalidă'}. <a href='/'>Înapoi</a></p>", 400)
    gphotos.exchange(code)
    set_setting("g_oauth", "")
    return RedirectResponse("/?google=ok")


@app.post("/api/gphotos/start", dependencies=[Depends(auth)])
def gphotos_start():
    from . import gphotos
    if not gphotos.connected():
        raise HTTPException(400, "Conectează întâi Google Photos din Setări.")
    s = gphotos.new_session()
    return {"id": s["id"], "uri": s["pickerUri"]}


@app.post("/api/gphotos/check", dependencies=[Depends(auth)])
def gphotos_check(brand: str = Form(...), sid: str = Form(...)):
    """Dacă ai terminat de ales în Google Photos, serverul descarcă și pornește montajul."""
    from . import gphotos
    if get_setting(f"gp_{sid}"):
        return {"done": True}
    st = gphotos.session_state(sid)
    if not st.get("mediaItemsSet"):
        return {"done": False}
    set_setting(f"gp_{sid}", "1")
    import threading

    def run():
        batch, files = gphotos.download_selected(sid, brand)
        ids = []
        with session() as s:
            for path, kind in files:
                a = Asset(brand=brand, kind=kind, path=path, batch=batch)
                s.add(a)
                s.commit()
                s.refresh(a)
                ids.append(a.id)
        for i in ids:
            jobs.work.put(("asset", i))
        jobs.work.put(("batch", brand, batch))
    threading.Thread(target=run, daemon=True).start()
    return {"done": True}


@app.post("/api/queue/clear", dependencies=[Depends(auth)])
def queue_clear():
    """Oprește tot ce e în coadă (clipul care se montează chiar acum se termină sau se oprește la repornire)."""
    return {"cleared": jobs.clear_all()}


@app.get("/admin/{tok}/clear_queue")
def admin_clear_queue(tok: str):
    _admin(tok)
    return {"cleared": jobs.clear_all()}


@app.get("/api/queue", dependencies=[Depends(auth)])
def queue_status():
    """Ce face agentul acum și ce urmează (cu procentul montajului curent)."""
    import json as _json
    from .db import Job
    from .video.render import PROGRESS
    with session() as s:
        q = s.exec(select(Job).where(Job.status == "queued").order_by(Job.id)).all()
    cur = dict(jobs.CURRENT)
    out = []
    if cur:
        out.append({"label": cur["label"], "running": True, "pct": round(PROGRESS.get("pct", 0)),
                    "mins": round((time.time() - cur["started"]) / 60, 1), "asset": cur.get("asset"), "clip": cur.get("clip")})
    for j in q[:15]:
        extra = ""
        try:
            a = _json.loads(j.args or "[]")
            if j.kind == "selected":
                extra = f" ({len(a[1])} materiale)"
            elif j.kind == "film":
                extra = f": „{str(a[1])[:40]}”"
        except Exception:
            pass
        out.append({"label": jobs.LABELS.get(j.kind, j.kind) + extra, "running": False, "pct": 0})
    return out


@app.post("/api/propose", dependencies=[Depends(auth)])
def propose_now(brand: str = Form(...), count: int = Form(3)):
    """Agentul analizează toată galeria și face propuneri de clipuri."""
    jobs.work.put(("propose", brand, max(1, min(10, count))))
    return {"ok": True}


@app.post("/api/films", dependencies=[Depends(auth)])
async def films_from_selected(request: Request):
    """Film (sau mai multe variante) din materialele bifate."""
    b = await request.json()
    ids = [int(x) for x in b.get("ids", [])][:30]
    if not ids:
        raise HTTPException(400, "Bifează măcar un material.")
    p = _prefs(b.get("style", "auto"), "auto", b.get("look", "auto"))
    dur = b.get("durata", "30-60") if b.get("durata") in ("15-30", "30-60", "60-90", "90-150") else "30-60"
    jobs.work.put(("selected", b.get("brand", "caviar"), ids, max(1, min(5, int(b.get("count", 2)))), dur,
                   str(b.get("text", ""))[:600], p["style"], p["look"]))
    return {"ok": True}


@app.delete("/api/assets/{aid}", dependencies=[Depends(auth)])
def delete_asset(aid: int):
    """Șterge materialul încărcat (fișierul original). Clipurile deja făcute din el rămân."""
    with session() as s:
        a = s.get(Asset, aid)
        if not a:
            return {"ok": True}
        for f in (a.path, str(DATA / "thumbs" / f"{aid}.jpg")):
            if f and os.path.exists(f):
                os.remove(f)
        s.delete(a)
        s.commit()
    return {"ok": True}


@app.post("/api/assets/{aid}/remake", dependencies=[Depends(auth)])
def remake(aid: int, count: int = Form(3), style: str = Form("auto"), frame: str = Form("auto"), look: str = Form("auto")):
    """Reface clipuri din materialul încărcat (chiar dacă cele vechi au fost șterse)."""
    p = _prefs(style, frame, look)
    jobs.work.put(("remake", aid, max(1, min(10, count)), p["style"], p["frame"], p["look"]))
    return {"ok": True}


# ---------- încărcare care se reia (dacă ieși din aplicație sau pică netul, continuă de unde a rămas) ----------
def _part(uid: str) -> Path:
    d = MEDIA / ".parts"
    d.mkdir(parents=True, exist_ok=True)
    return d / "".join(ch for ch in uid if ch.isalnum() or ch in "-_")[:64]


@app.get("/api/up/{uid}", dependencies=[Depends(auth)])
def up_status(uid: str):
    p = _part(uid)
    return {"received": p.stat().st_size if p.exists() else 0}


@app.put("/api/up/{uid}", dependencies=[Depends(auth)])
async def up_chunk(uid: str, request: Request, offset: int = 0):
    p = _part(uid)
    have = p.stat().st_size if p.exists() else 0
    if offset != have:
        return {"received": have}
    data = await request.body()
    with p.open("ab") as f:
        f.write(data)
    return {"received": have + len(data)}


@app.post("/api/up/{uid}/done", dependencies=[Depends(auth)])
def up_done(uid: str, brand: str = Form(...), batch: str = Form(...), name: str = Form("x.mp4"), size: int = Form(0),
            style: str = Form("auto"), frame: str = Form("auto"), look: str = Form("auto")):
    p = _part(uid)
    if not p.exists() or (size and p.stat().st_size != size):
        raise HTTPException(409, "Fișier incomplet")
    ext = Path(name).suffix.lower() or ".mp4"
    kind = "photo" if ext in (".jpg", ".jpeg", ".png", ".webp", ".heic") else "video"
    bt = "".join(ch for ch in batch if ch.isalnum())[:12] or uuid.uuid4().hex[:8]
    dest = MEDIA / f"{brand}_{bt}_{uuid.uuid4().hex[:6]}{ext}"
    shutil.move(str(p), dest)
    if ext == ".heic":
        jpg = dest.with_suffix(".jpg")
        os.system(f"ffmpeg -v error -y -i '{dest}' '{jpg}'")
        dest = jpg
    with session() as s:
        a = Asset(brand=brand, kind=kind, path=str(dest), batch=bt, **_prefs(style, frame, look))
        s.add(a)
        s.commit()
        s.refresh(a)
    jobs.work.put(("asset", a.id))
    return {"id": a.id}


@app.post("/api/up_batch_done", dependencies=[Depends(auth)])
def up_batch_done(brand: str = Form(...), batch: str = Form(...)):
    bt = "".join(ch for ch in batch if ch.isalnum())[:12]
    jobs.work.put(("batch", brand, bt))
    return {"ok": True}


@app.get("/api/assets", dependencies=[Depends(auth)])
def assets(brand: str):
    with session() as s:
        rows = s.exec(select(Asset).where(Asset.brand == brand).order_by(Asset.id.desc()).limit(30)).all()
    return [{"id": a.id, "kind": a.kind, "status": a.status, "error": a.error,
             "name": Path(a.path).name if a.path else a.text[:40], "created": a.created.isoformat(),
             "thumb": f"/media/thumb/{a.id}.jpg" if a.path else "", "url": f"/media/{a.id}" if a.path else "",
             "text": a.text[:120] if a.kind == "phrase" else ""} for a in rows]


@app.get("/media/thumb/{aid}.jpg", dependencies=[Depends(auth)])
def media_thumb(aid: int):
    """Miniatura materialului încărcat (se face o singură dată)."""
    import subprocess
    with session() as s:
        a = s.get(Asset, aid)
    if not a or not a.path or not os.path.exists(a.path):
        raise HTTPException(404)
    d = DATA / "thumbs"
    d.mkdir(exist_ok=True)
    t = d / f"{aid}.jpg"
    if not t.exists():
        ss = [] if a.kind == "photo" else ["-ss", "1"]
        subprocess.run(["ffmpeg", "-v", "error", "-y", *ss, "-i", a.path, "-frames:v", "1", "-vf", "scale=240:-2",
                        "-q:v", "4", str(t)], timeout=60)
    if not t.exists():
        raise HTTPException(404)
    return FileResponse(t, headers={"Cache-Control": "max-age=86400"})


@app.get("/media/{aid}", dependencies=[Depends(auth)])
def media_file(aid: int):
    """Materialul original, ca să-l poți vedea înainte să faci clipuri noi din el."""
    with session() as s:
        a = s.get(Asset, aid)
    if not a or not a.path or not os.path.exists(a.path):
        raise HTTPException(404)
    return FileResponse(a.path)


def _clip_json(c: Clip):
    return {"id": c.id, "status": c.status, "url": f"/files/{Path(c.path).name}", "thumb": f"/files/{Path(c.thumb).name}", "hook": c.hook,
            "fmt": c.fmt, "hook_style": c.hook_style, "duration": c.duration, "caption": c.caption, "hashtags": c.hashtags,
            "style": c.style, "frame": c.frame, "look": c.look}


@app.get("/api/clips", dependencies=[Depends(auth)])
def clips(brand: str, status: str = ""):
    with session() as s:
        q = select(Clip).where(Clip.brand == brand, Clip.path != "")
        if status == "nou":
            q = q.where(Clip.status.in_(["nou", "regenerare"]))
        elif status:
            q = q.where(Clip.status == status)
        rows = s.exec(q.order_by(Clip.id.desc()).limit(80)).all()
    return [_clip_json(c) for c in rows if os.path.exists(c.path)]


def _auto_post_bg(cid: int):
    import threading
    from .pipeline import auto_post
    threading.Thread(target=auto_post, args=(cid,), daemon=True).start()


@app.get("/api/clips/{cid}/music", dependencies=[Depends(auth)])
def clip_music(cid: int):
    import json as _json
    from . import music_library as ml
    with session() as s:
        c = s.get(Clip, cid)
    if not c:
        raise HTTPException(404)
    e = _json.loads(c.meta or "{}").get("edit") or {}
    cur = e.get("music", "")
    info = next(({"title": t["title"], "creator": t["creator"], "license": t["license"]}
                 for m in ml.MOODS for t in ml.tracks(m) if t["file"] == cur), None)
    return {"editable": bool(e), "mood": e.get("mood", ""), "track": info,
            "library": {m: len(ml.tracks(m)) for m in ml.MOODS}}


@app.post("/api/clips/{cid}/music", dependencies=[Depends(auth)])
def set_clip_music(cid: int, mood: str = Form(...)):
    import threading
    from .pipeline import remusic_clip
    if mood not in ("linistit", "suspans", "epic", "vesel", "fara"):
        raise HTTPException(400)
    threading.Thread(target=remusic_clip, args=(cid, mood, True), daemon=True).start()
    return {"ok": True}


@app.get("/api/clips/{cid}/texts", dependencies=[Depends(auth)])
def clip_texts(cid: int):
    import json as _json
    with session() as s:
        c = s.get(Clip, cid)
    if not c:
        raise HTTPException(404)
    e = (_json.loads(c.meta or "{}")).get("edit")
    if not e:
        return {"editable": False, "hook": c.hook, "parts": []}
    return {"editable": True, "hook": e.get("hook", ""),
            "parts": [{"text": p.get("text", ""), "dur": round((p["end"] - p["start"]) / p.get("speed", 1) if not
                       str(p["src"]).lower().endswith((".jpg", ".jpeg", ".png", ".webp")) else p.get("dur", 3), 1)}
                      for p in e.get("parts", [])]}


@app.post("/api/clips/{cid}/texts", dependencies=[Depends(auth)])
async def save_clip_texts(cid: int, request: Request):
    body = await request.json()
    import json as _json
    with session() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404)
        editable = bool(_json.loads(c.meta or "{}").get("edit"))
        if not editable:   # clip vechi, fără rețetă: îl refacem din material cu hook-ul tău
            prev = c.status
            c.status = "regenerare"
            s.add(c)
            s.commit()
            jobs.work.put(("regen", cid, "auto", "auto", "auto", str(body.get("hook", ""))[:80], prev == "aprobat"))
            return {"ok": True, "remade": True}
    import threading
    from .pipeline import retext_clip
    threading.Thread(target=retext_clip, args=(cid, str(body.get("hook", ""))[:80],
                                               [str(t)[:60] for t in body.get("texts", [])][:30]), daemon=True).start()
    return {"ok": True}


@app.post("/api/clips/approve_all", dependencies=[Depends(auth)])
def approve_all_clips(brand: str = Form(...)):
    """Aprobă toate propunerile dintr-un tap: fiecare primește text și oră și se programează singur."""
    with session() as s:
        rows = s.exec(select(Clip).where(Clip.brand == brand, Clip.status == "nou", Clip.path != "")).all()
        ids = [c.id for c in rows]
        for c in rows:
            c.status = "aprobat"
            s.add(c)
        s.commit()
    import threading
    from .pipeline import auto_post

    def run():
        for i in ids:
            auto_post(i)
    threading.Thread(target=run, daemon=True).start()
    return {"approved": len(ids)}


@app.post("/api/clips/{cid}/{action}", dependencies=[Depends(auth)])
def clip_action(cid: int, action: str, style: str = Form("auto"), frame: str = Form("auto"), look: str = Form("auto"),
                auto: int = Form(1)):
    with session() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404)
        if action == "approve":
            c.status = "aprobat"
        elif action == "unapprove":
            c.status = "nou"
        elif action == "regen":
            if c.status == "regenerare":
                return {"ok": True}
            c.status = "regenerare"
        else:
            raise HTTPException(400)
        s.add(c)
        s.commit()
        brand = c.brand
    if action == "regen":
        p = _prefs(style, frame, look)
        jobs.work.put(("regen", cid, p["style"], p["frame"], p["look"]))
    if action == "approve" and auto:
        from .strategy.growth import suggest_time
        when = suggest_time(brand)
        _auto_post_bg(cid)
        return {"ok": True, "when": when}
    return {"ok": True}


@app.post("/api/request", dependencies=[Depends(auth)])
def ask_agent(brand: str = Form(...), text: str = Form(...), count: int = Form(0)):
    """„Cere agentului”: ce vrei din toată galeria, scris sau dictat (ex. „generează 5 videoclipuri cu...”)."""
    if not text.strip():
        raise HTTPException(400)
    jobs.work.put(("film", brand, text.strip()[:600], count))
    return {"ok": True}


@app.get("/api/prefs", dependencies=[Depends(auth)])
def get_prefs():
    from .config import MUSIC
    from . import music_library as ml
    music = {m: len(ml.tracks(m)) for m in ml.MOODS}
    return {"stilul_meu": get_setting("stilul_meu"), "durata": get_setting("durata") or "15-30", "music": music}


@app.post("/api/prefs", dependencies=[Depends(auth)])
def save_prefs(stilul_meu: str = Form(""), durata: str = Form("15-30")):
    set_setting("stilul_meu", stilul_meu.strip()[:1500])
    set_setting("durata", durata if durata in ("10-15", "15-30", "30-45", "45-60") else "15-30")
    return get_prefs()


@app.post("/api/music", dependencies=[Depends(auth)])
async def upload_music(mood: str = Form(...), files: list[UploadFile] = File(default=[])):
    from .config import MUSIC
    if mood not in ("linistit", "suspans", "epic", "vesel"):
        raise HTTPException(400)
    d = MUSIC / mood
    d.mkdir(parents=True, exist_ok=True)
    for f in files:
        ext = Path(f.filename or "x.mp3").suffix.lower()
        if ext not in (".mp3", ".m4a"):
            continue
        with (d / f"{uuid.uuid4().hex[:8]}{ext}").open("wb") as out:
            shutil.copyfileobj(f.file, out)
    return get_prefs()


@app.post("/api/recap", dependencies=[Depends(auth)])
def recap(brand: str = Form(...), title: str = Form(""), days: int = Form(90), look: str = Form("auto")):
    """Colaj recap tip trailer („ce s-a întâmplat vara asta”)."""
    jobs.work.put(("recap", brand, title.strip()[:40], days, None, _prefs("auto", "auto", look)["look"]))
    return {"ok": True}


@app.delete("/api/clips/{cid}", dependencies=[Depends(auth)])
def delete_clip(cid: int):
    """Șterge clipul: fișierele și postările încă nepublicate. Postările deja publicate rămân pentru statistici."""
    from .pipeline import remove_clip
    remove_clip(cid)
    return {"ok": True}


@app.get("/api/settings", dependencies=[Depends(auth)])
def get_settings():
    from .ai.brain import api_key
    from .publish.networks import tiktok_app
    k, sec = tiktok_app()
    return {"mentions": get_setting("mentions"), "hashtags": get_setting("hashtags"),
            "has_ai": bool(api_key()), "has_tt_app": bool(k and sec), "tiktok_user": get_setting("caviar_tiktok_user"),
            "tiktok_redirect": _tt_redirect(), "has_g_app": bool(get_setting("google_client_id") and get_setting("google_client_secret")),
            "g_connected": bool(get_setting("google_refresh")), "g_redirect": _tt_redirect().replace("/tiktok/", "/google/")}


@app.post("/api/keys", dependencies=[Depends(auth)])
def save_keys(anthropic_key: str = Form(""), tiktok_client_key: str = Form(""), tiktok_client_secret: str = Form(""),
              google_client_id: str = Form(""), google_client_secret: str = Form("")):
    """Cheile se salvează doar pe server (nu se afișează niciodată înapoi). Câmp gol = rămâne cea veche."""
    for k, v in (("anthropic_key", anthropic_key), ("tiktok_client_key", tiktok_client_key),
                 ("tiktok_client_secret", tiktok_client_secret), ("google_client_id", google_client_id),
                 ("google_client_secret", google_client_secret)):
        if v.strip():
            set_setting(k, v.strip())
    return get_settings()


def _tt_redirect() -> str:
    from .config import PUBLIC_URL
    return (PUBLIC_URL or "").rstrip("/") + "/tiktok/callback"


@app.get("/tiktok/connect", dependencies=[Depends(auth)])
def tiktok_connect():
    import base64
    import urllib.parse
    from .publish.networks import tiktok_app
    key, _ = tiktok_app()
    if not key:
        raise HTTPException(400, "Pune întâi Client key și Client secret în Setări.")
    state = secrets.token_urlsafe(16)
    set_setting("tt_oauth", f"{state}:")
    q = urllib.parse.urlencode({"client_key": key, "scope": "user.info.basic,video.publish,video.upload",
                                "response_type": "code", "redirect_uri": _tt_redirect(), "state": state})
    return RedirectResponse("https://www.tiktok.com/v2/auth/authorize/?" + q)


@app.get("/tiktok/callback")
def tiktok_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    from .publish.networks import tiktok_exchange, tiktok_user
    if not _ok(request):
        return RedirectResponse("/login")
    st, _, verifier = get_setting("tt_oauth").partition(":")
    if error or not code or not st or not secrets.compare_digest(state, st):
        return HTMLResponse(f"<p style='font:18px system-ui;padding:20px'>Conectarea TikTok nu a mers: {error_description or error or 'cerere invalidă'}. "
                            "<a href='/'>Înapoi</a></p>", 400)
    j = tiktok_exchange(code, _tt_redirect(), verifier)
    if not j.get("refresh_token"):
        return HTMLResponse(f"<p style='font:18px system-ui;padding:20px'>TikTok a refuzat: {j.get('error_description') or j}. <a href='/'>Înapoi</a></p>", 400)
    set_setting("caviar_tiktok_refresh", j["refresh_token"])
    set_setting("tt_oauth", "")
    u = tiktok_user(j.get("access_token", ""))
    set_setting("caviar_tiktok_user", u.get("display_name", "conectat"))
    return RedirectResponse("/?tiktok=ok")


@app.post("/api/settings", dependencies=[Depends(auth)])
def save_settings(mentions: str = Form(""), hashtags: str = Form("")):
    def norm(txt, sign):
        items = [w.strip().strip(",") for w in txt.replace(",", " ").split()]
        return " ".join(dict.fromkeys(w if w.startswith(sign) else sign + w for w in items if w.strip(sign)))
    set_setting("mentions", norm(mentions, "@"))
    set_setting("hashtags", norm(hashtags, "#"))
    return get_settings()


def _suggest_time(brand_key: str) -> str:
    from .strategy.growth import suggest_time
    return suggest_time(brand_key)


@app.post("/api/text/{cid}", dependencies=[Depends(auth)])
def clip_text(cid: int, previous: str = Form("")):
    import json as _json
    with session() as s:
        c = s.get(Clip, cid)
        a = s.get(Asset, c.asset_id) if c and c.asset_id else None
    if not c:
        raise HTTPException(404)
    desc, tr = "", ""
    if a and a.analysis:
        try:
            d = _json.loads(a.analysis)
            _i = d.get("ideas") or {}
            desc = (_i.get("description", "") + " Scene: " + "; ".join(str(x.get("what", "")) for x in _i.get("scenes", [])[:8])).strip()
            desc = desc or d.get("description", "")
            tr = d.get("transcript", "")
        except ValueError:
            pass
    with session() as s:
        prev = [p.caption for p in s.exec(select(Post).where(Post.brand == c.brand).order_by(Post.id.desc()).limit(6)).all()]
    r = brain.post_text(get_brand(c.brand), c.hook, c.fmt, desc, tr, get_setting("mentions").split(),
                        get_setting("hashtags").split(), "\n---\n".join([previous] + prev)[:1500])
    from .pipeline import music_credit
    cr = music_credit(c)
    return {"text": r["text"] + (f"\n\n{cr}" if cr else ""), "hashtags": " ".join(r["hashtags"]), "mentions": " ".join(r["mentions"]),
            "when": _suggest_time(c.brand)}


@app.post("/api/posts/new", dependencies=[Depends(auth)])
def new_post(clip_id: int = Form(...), text: str = Form(""), hashtags: str = Form(""), mentions: str = Form(""),
             when: str = Form("")):
    with session() as s:
        c = s.get(Clip, clip_id)
        if not c:
            raise HTTPException(404)
        caption = "\n\n".join(x for x in (text.strip(), mentions.strip(), hashtags.strip()) if x)
        at = (datetime.fromisoformat(when).replace(tzinfo=TZ).astimezone(UTC).replace(tzinfo=None)
              if when else datetime.utcnow())
        # un clip = o singură postare în calendar: dacă era deja programat, se actualizează aceea
        olds = s.exec(select(Post).where(Post.clip_id == c.id, Post.status != "published")).all()
        p = olds[0] if olds else Post(brand=c.brand, clip_id=c.id, platform="tiktok")
        for extra in olds[1:]:
            s.delete(extra)
        p.caption, p.scheduled_at, p.status, p.error = caption[:2200], at, "approved", ""
        s.add(p)
        s.commit()
    return {"ok": True, "now": not when}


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
    return [{"id": p.id, "platform": p.platform, "status": "inbox" if (p.status == "published" and (p.remote_id or "").startswith("inbox:")) else p.status,
             "error": p.error, "caption": p.caption,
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
        elif action == "manual":   # l-ai postat tu din TikTok (prin „Trimite în TikTok”)
            p.status, p.error = "published", ""
            p.remote_id = "manual"
        s.add(p)
        s.commit()
    return {"ok": True}


@app.delete("/api/posts/{pid}", dependencies=[Depends(auth)])
def delete_post(pid: int):
    """Scoate postarea din calendar (clipul rămâne în Galerie). Cele publicate rămân, pentru statistici."""
    with session() as s:
        p = s.get(Post, pid)
        if p and p.status != "published":
            s.delete(p)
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
