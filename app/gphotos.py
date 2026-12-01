"""Import din Google Photos (Google Photos Picker API): alegi în Google Photos, serverul descarcă direct."""
import logging
import time
import uuid

import httpx

from .config import MEDIA, PUBLIC_URL
from .db import get_setting, set_setting

log = logging.getLogger(__name__)
SCOPE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly"
PICKER = "https://photospicker.googleapis.com/v1"


def app_keys() -> tuple[str, str]:
    return get_setting("google_client_id").strip(), get_setting("google_client_secret").strip()


def redirect() -> str:
    return (PUBLIC_URL or "").rstrip("/") + "/google/callback"


def auth_url(state: str) -> str:
    import urllib.parse
    cid, _ = app_keys()
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect(), "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state})


def exchange(code: str) -> dict:
    cid, sec = app_keys()
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "code": code, "client_id": cid, "client_secret": sec, "redirect_uri": redirect(),
        "grant_type": "authorization_code"}, timeout=30)
    r.raise_for_status()
    j = r.json()
    if j.get("refresh_token"):
        set_setting("google_refresh", j["refresh_token"])
    return j


def _token() -> str:
    cid, sec = app_keys()
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "client_id": cid, "client_secret": sec, "refresh_token": get_setting("google_refresh"),
        "grant_type": "refresh_token"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def connected() -> bool:
    return bool(get_setting("google_refresh"))


def new_session() -> dict:
    tok = _token()
    r = httpx.post(f"{PICKER}/sessions", headers={"Authorization": f"Bearer {tok}"}, json={}, timeout=30)
    r.raise_for_status()
    return r.json()   # {id, pickerUri, mediaItemsSet, pollingConfig}


def session_state(sid: str) -> dict:
    tok = _token()
    r = httpx.get(f"{PICKER}/sessions/{sid}", headers={"Authorization": f"Bearer {tok}"}, timeout=30)
    r.raise_for_status()
    return r.json()


def download_selected(sid: str, brand: str) -> tuple[str, list[tuple[str, str]]]:
    """Descarcă elementele alese. Întoarce (batch, [(cale, tip)])."""
    tok = _token()
    h = {"Authorization": f"Bearer {tok}"}
    items, page = [], ""
    while True:
        r = httpx.get(f"{PICKER}/mediaItems", headers=h, params={"sessionId": sid, "pageSize": 100,
                                                                  **({"pageToken": page} if page else {})}, timeout=60)
        r.raise_for_status()
        j = r.json()
        items += j.get("mediaItems", [])
        page = j.get("nextPageToken", "")
        if not page:
            break
    batch = uuid.uuid4().hex[:8]
    out = []
    for it in items[:50]:
        mf = it.get("mediaFile", {})
        base, mime = mf.get("baseUrl", ""), mf.get("mimeType", "")
        if not base:
            continue
        video = it.get("type") == "VIDEO" or mime.startswith("video")
        ext = ".mp4" if video else (".png" if "png" in mime else ".jpg")
        dest = MEDIA / f"{brand}_{batch}_{uuid.uuid4().hex[:6]}{ext}"
        url = base + ("=dv" if video else "=d")
        for _ in range(3):
            try:
                with httpx.stream("GET", url, headers=h, timeout=600, follow_redirects=True) as resp:
                    resp.raise_for_status()
                    with dest.open("wb") as f:
                        for chunk in resp.iter_bytes(1 << 20):
                            f.write(chunk)
                break
            except Exception as e:
                log.warning("descărcare Google Photos: %s", e)
                time.sleep(3)
        if dest.exists() and dest.stat().st_size > 0:
            out.append((str(dest), "video" if video else "photo"))
    try:
        httpx.delete(f"{PICKER}/sessions/{sid}", headers=h, timeout=30)
    except Exception:
        pass
    return batch, out
