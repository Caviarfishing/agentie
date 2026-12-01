"""Muzică gratuită pentru clipuri: se ia automat din Openverse (licențe CC0 / CC BY, permise comercial),
pe atmosfere. Pentru CC BY, numele piesei și al autorului se pun automat în descrierea postării."""
import json
import logging
import random

import httpx

from .config import MUSIC

log = logging.getLogger(__name__)
API = "https://api.openverse.org/v1/audio/"
QUERIES = {
    "linistit": ["calm ambient", "peaceful acoustic", "relaxing nature", "lofi chill"],
    "suspans": ["suspense cinematic", "tension build", "dark ambient pulse", "thriller"],
    "epic": ["epic cinematic", "epic drums", "adventure orchestral", "uplifting rock"],
    "vesel": ["happy upbeat", "funny ukulele", "cheerful acoustic", "fun pop"],
}
MOODS = tuple(QUERIES)
# rezervă: piese Kevin MacLeod (incompetech.com), licență CC BY 4.0 — se pot folosi comercial cu atribuire
INCOMPETECH = {
    "linistit": ["Gymnopedie No 1", "Meditation Impromptu 01", "Wallpaper", "Dreamer", "Peaceful Desolation",
                 "Healing", "Clean Soul", "Bathed in the Light"],
    "suspans": ["Investigations", "Hitman", "Unseen Horrors", "Darkest Child", "Ossuary 6 - Air", "Dark Fog",
                "Gathering Darkness", "Night of Chaos"],
    "epic": ["Five Armies", "Heroic Age", "Volatile Reaction", "Crusade", "Rite of Passage", "Prelude and Action",
             "Undaunted", "Hero Down"],
    "vesel": ["Sneaky Snitch", "Monkeys Spinning Monkeys", "Fluffing a Duck", "Local Forecast - Elevator",
              "Carefree", "Cipher", "Pixel Peeker Polka - faster", "Hustle"],
}
INC_URL = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/{}.mp3"


def _meta_path(mood: str):
    return MUSIC / mood / "piese.json"


def tracks(mood: str) -> list[dict]:
    p = _meta_path(mood)
    meta = json.loads(p.read_text()) if p.exists() else {}
    out = []
    for f in list((MUSIC / mood).glob("*.mp3")) + list((MUSIC / mood).glob("*.m4a")) if (MUSIC / mood).exists() else []:
        m = meta.get(f.name, {})
        out.append({"file": str(f), "name": f.name, "title": m.get("title", f.stem), "creator": m.get("creator", ""),
                    "license": m.get("license", "propriu"), "url": m.get("url", "")})
    return out


def credit(path: str) -> str:
    """Textul de atribuire pentru descriere (doar unde licența o cere)."""
    for mood in MOODS:
        for t in tracks(mood):
            if t["file"] == path and t["license"].lower().startswith("by"):
                return f"🎵 {t['title']} – {t['creator']} (CC BY)"
    return ""


def fill(mood: str, want: int = 6) -> int:
    """Completează biblioteca pe o atmosferă până la `want` piese."""
    have = tracks(mood)
    if len(have) >= want:
        return 0
    d = MUSIC / mood
    d.mkdir(parents=True, exist_ok=True)
    meta = json.loads(_meta_path(mood).read_text()) if _meta_path(mood).exists() else {}
    added = 0
    h = {"User-Agent": "AgentCaviar/1.0 (TikTok video editor)"}
    for q in random.sample(QUERIES[mood], len(QUERIES[mood])):
        try:
            r = httpx.get(API, params={"q": q, "license": "cc0,by", "category": "music", "page_size": 20,
                                       "mature": "false"}, headers=h, timeout=30)
            r.raise_for_status()
            res = r.json().get("results", [])
        except Exception as e:
            log.warning("Openverse: %s", e)
            continue
        random.shuffle(res)
        for it in res:
            dur = (it.get("duration") or 0) / 1000
            url = it.get("url", "")
            if not url or not (40 <= dur <= 400) or (it.get("filetype") or "mp3") not in ("mp3",):
                continue
            name = f"ov_{it.get('id', '')[:12]}.mp3"
            if (d / name).exists():
                continue
            try:
                with httpx.stream("GET", url, headers=h, timeout=120, follow_redirects=True) as resp:
                    resp.raise_for_status()
                    with (d / name).open("wb") as f:
                        for ch in resp.iter_bytes(1 << 16):
                            f.write(ch)
            except Exception as e:
                log.warning("descărcare muzică: %s", e)
                (d / name).unlink(missing_ok=True)
                continue
            meta[name] = {"title": it.get("title", ""), "creator": it.get("creator", ""),
                          "license": it.get("license", ""), "url": it.get("foreign_landing_url", "")}
            added += 1
            if len(have) + added >= want:
                break
        if len(have) + added >= want:
            break
    if len(have) + added < want:   # Openverse indisponibil: luăm din incompetech
        import urllib.parse
        for title in random.sample(INCOMPETECH[mood], len(INCOMPETECH[mood])):
            name = "km_" + "".join(ch for ch in title if ch.isalnum())[:30] + ".mp3"
            if (d / name).exists():
                continue
            try:
                with httpx.stream("GET", INC_URL.format(urllib.parse.quote(title)), headers=h, timeout=120,
                                  follow_redirects=True) as resp:
                    resp.raise_for_status()
                    if "audio" not in resp.headers.get("content-type", "audio"):
                        continue
                    with (d / name).open("wb") as f:
                        for ch in resp.iter_bytes(1 << 16):
                            f.write(ch)
            except Exception as e:
                log.warning("incompetech %s: %s", title, e)
                (d / name).unlink(missing_ok=True)
                continue
            if (d / name).stat().st_size < 50000:
                (d / name).unlink(missing_ok=True)
                continue
            meta[name] = {"title": title, "creator": "Kevin MacLeod (incompetech.com)", "license": "by",
                          "url": "https://incompetech.com"}
            added += 1
            if len(have) + added >= want:
                break
    _meta_path(mood).write_text(json.dumps(meta, ensure_ascii=False, indent=1))
    return added


def fill_all():
    for m in MOODS:
        try:
            fill(m)
        except Exception:
            log.exception("bibliotecă muzică %s", m)


def pick(mood: str, exclude: str = "") -> str:
    ts = [t["file"] for t in tracks(mood) if t["file"] != exclude]
    return random.choice(ts) if ts else ""
