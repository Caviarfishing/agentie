"""Publicarea pe rețele și citirea rezultatelor. Fiecare rețea are nevoie de tokenii ei în .env (vezi GHID_INSTALARE.md).
Fără token, rețeaua e sărită, iar postarea rămâne aprobată ca s-o poți posta manual (o descarci din aplicație)."""
import os
import time

import httpx

from ..config import PUBLIC_URL, token

GRAPH = os.getenv("GRAPH_VERSION", "v23.0")
TT = "https://open.tiktokapis.com/v2"


class NotConfigured(Exception):
    pass


def _need(*vals):
    if not all(vals):
        raise NotConfigured("lipsesc tokenii pentru această rețea")


def public_url(path: str) -> str:
    return f"{PUBLIC_URL}/files/{os.path.basename(path)}"


# ---------------- TikTok ----------------
def tiktok_app() -> tuple[str, str]:
    """Cheile aplicației TikTok: din .env sau din Setări (le introduci tu în aplicație)."""
    from ..db import get_setting
    return (os.getenv("TIKTOK_CLIENT_KEY", "") or get_setting("tiktok_client_key").strip(),
            os.getenv("TIKTOK_CLIENT_SECRET", "") or get_setting("tiktok_client_secret").strip())


def _tiktok_token(brand: str) -> str:
    from ..db import get_setting, set_setting
    refresh = token(brand, "tiktok_refresh") or get_setting(f"{brand}_tiktok_refresh")
    key, secret = tiktok_app()
    _need(refresh, key, secret)
    r = httpx.post(f"{TT}/oauth/token/", data={"client_key": key, "client_secret": secret,
                                               "grant_type": "refresh_token", "refresh_token": refresh}, timeout=30)
    r.raise_for_status()
    j = r.json()
    if j.get("refresh_token") and j["refresh_token"] != refresh:
        set_setting(f"{brand}_tiktok_refresh", j["refresh_token"])
    return j["access_token"]


def tiktok_exchange(code: str, redirect: str, verifier: str) -> dict:
    key, secret = tiktok_app()
    r = httpx.post(f"{TT}/oauth/token/", data={"client_key": key, "client_secret": secret, "code": code,
                                               "grant_type": "authorization_code", "redirect_uri": redirect,
                                               **({"code_verifier": verifier} if verifier else {})}, timeout=30)
    r.raise_for_status()
    return r.json()


def tiktok_user(access: str) -> dict:
    r = httpx.get(f"{TT}/user/info/", params={"fields": "open_id,display_name,avatar_url"},
                  headers={"Authorization": f"Bearer {access}"}, timeout=30)
    return (r.json().get("data") or {}).get("user", {})


def tiktok_publish(brand: str, path: str, caption: str) -> str:
    tok = _tiktok_token(brand)
    h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8"}
    info = httpx.post(f"{TT}/post/publish/creator_info/query/", headers=h, timeout=30).json()["data"]
    from ..db import get_setting
    # până aprobă TikTok aplicația (audit), postările pot fi doar private („Doar eu”)
    audited = get_setting("tiktok_audited") == "1"
    privacy = "PUBLIC_TO_EVERYONE" if audited and "PUBLIC_TO_EVERYONE" in info.get("privacy_level_options", []) else "SELF_ONLY"
    size = os.path.getsize(path)
    chunk = min(size, 10_000_000)
    count = max(1, size // chunk)
    body = {"post_info": {"title": caption[:2200], "privacy_level": privacy, "disable_comment": False,
                          "disable_duet": False, "disable_stitch": False},
            "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}}
    init = httpx.post(f"{TT}/post/publish/video/init/", headers=h, json=body, timeout=30).json()
    code = init.get("error", {}).get("code")
    inbox = False
    if code == "unaudited_client_can_only_post_to_private_accounts":
        # aplicația încă neaprobată de TikTok: trimitem clipul în TikTok-ul tău (notificare „Inbox”),
        # tu îl deschizi, îi poți pune și sunet din TikTok, și apeși Postează
        init = httpx.post(f"{TT}/post/publish/inbox/video/init/", headers=h,
                          json={"source_info": body["source_info"]}, timeout=30).json()
        code, inbox = init.get("error", {}).get("code"), True
    if code not in (None, "ok"):
        raise RuntimeError(f"TikTok: {init['error']}")
    up, pid = init["data"]["upload_url"], init["data"]["publish_id"]
    with open(path, "rb") as f:
        for i in range(count):
            start = i * chunk
            data = f.read(chunk if i < count - 1 else size - start)
            end = start + len(data) - 1
            httpx.put(up, content=data, headers={"Content-Type": "video/mp4", "Content-Range": f"bytes {start}-{end}/{size}"},
                      timeout=300).raise_for_status()
    for _ in range(60):
        st = httpx.post(f"{TT}/post/publish/status/fetch/", headers=h, json={"publish_id": pid}, timeout=30).json()["data"]
        import logging as _l
        _l.getLogger("tiktok").info("stare postare %s: %s", pid, {k: v for k, v in st.items() if k != "uploaded_bytes"})
        if inbox and st.get("status") in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
            return "inbox:" + pid
        if st.get("status") == "PUBLISH_COMPLETE":
            ids = st.get("publicaly_available_post_id") or []
            return str(ids[0]) if ids else pid
        if st.get("status") == "FAILED":
            raise RuntimeError(f"TikTok: {st.get('fail_reason')}")
        time.sleep(5)
    return pid


def tiktok_metrics(brand: str, ids: list[str]) -> dict:
    tok = _tiktok_token(brand)
    r = httpx.post(f"{TT}/video/query/?fields=id,view_count,like_count,comment_count,share_count",
                   headers={"Authorization": f"Bearer {tok}"}, json={"filters": {"video_ids": ids[:20]}}, timeout=30).json()
    return {v["id"]: {"views": v.get("view_count", 0), "likes": v.get("like_count", 0), "comments": v.get("comment_count", 0),
                      "shares": v.get("share_count", 0)} for v in r.get("data", {}).get("videos", [])}


# ---------------- Facebook + Instagram (Meta) ----------------
def _meta(brand):
    page, ptok, ig = token(brand, "fb_page_id"), token(brand, "fb_page_token"), token(brand, "ig_user_id")
    return page, ptok, ig


def facebook_publish(brand: str, path: str, caption: str) -> str:
    page, ptok, _ = _meta(brand)
    _need(page, ptok)
    r = httpx.post(f"https://graph-video.facebook.com/{GRAPH}/{page}/videos",
                   data={"file_url": public_url(path), "description": caption, "access_token": ptok}, timeout=300).json()
    if "id" not in r:
        raise RuntimeError(f"Facebook: {r}")
    return r["id"]


def instagram_publish(brand: str, path: str, caption: str) -> str:
    _, ptok, ig = _meta(brand)
    _need(ptok, ig)
    g = f"https://graph.facebook.com/{GRAPH}"
    c = httpx.post(f"{g}/{ig}/media", data={"media_type": "REELS", "video_url": public_url(path), "caption": caption,
                                            "share_to_feed": "true", "access_token": ptok}, timeout=60).json()
    if "id" not in c:
        raise RuntimeError(f"Instagram: {c}")
    for _ in range(60):
        st = httpx.get(f"{g}/{c['id']}", params={"fields": "status_code", "access_token": ptok}, timeout=30).json()
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") == "ERROR":
            raise RuntimeError(f"Instagram: {st}")
        time.sleep(5)
    p = httpx.post(f"{g}/{ig}/media_publish", data={"creation_id": c["id"], "access_token": ptok}, timeout=60).json()
    if "id" not in p:
        raise RuntimeError(f"Instagram: {p}")
    return p["id"]


def instagram_metrics(brand: str, media_id: str) -> dict:
    _, ptok, _ = _meta(brand)
    r = httpx.get(f"https://graph.facebook.com/{GRAPH}/{media_id}/insights",
                  params={"metric": "views,likes,comments,shares,ig_reels_avg_watch_time", "access_token": ptok}, timeout=30).json()
    m = {d["name"]: d["values"][0]["value"] for d in r.get("data", [])}
    return {"views": m.get("views", 0), "likes": m.get("likes", 0), "comments": m.get("comments", 0),
            "shares": m.get("shares", 0), "avg_watch": (m.get("ig_reels_avg_watch_time", 0) or 0) / 1000}


def facebook_metrics(brand: str, video_id: str) -> dict:
    _, ptok, _ = _meta(brand)
    g = f"https://graph.facebook.com/{GRAPH}/{video_id}"
    v = httpx.get(g, params={"fields": "likes.summary(true),comments.summary(true)", "access_token": ptok}, timeout=30).json()
    ins = httpx.get(f"{g}/video_insights", params={"metric": "total_video_views", "access_token": ptok}, timeout=30).json()
    views = next((d["values"][0]["value"] for d in ins.get("data", []) if d["name"] == "total_video_views"), 0)
    return {"views": views, "likes": v.get("likes", {}).get("summary", {}).get("total_count", 0),
            "comments": v.get("comments", {}).get("summary", {}).get("total_count", 0)}


# ---------------- YouTube Shorts ----------------
def _yt_token(brand: str) -> str:
    cid, sec, ref = os.getenv("YT_CLIENT_ID", ""), os.getenv("YT_CLIENT_SECRET", ""), token(brand, "yt_refresh")
    _need(cid, sec, ref)
    r = httpx.post("https://oauth2.googleapis.com/token", data={"client_id": cid, "client_secret": sec,
                                                                 "refresh_token": ref, "grant_type": "refresh_token"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def youtube_publish(brand: str, path: str, caption: str, title: str) -> str:
    tok = _yt_token(brand)
    meta = {"snippet": {"title": (title[:90] + " #Shorts").strip(), "description": caption, "categoryId": "17"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    init = httpx.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                      headers={"Authorization": f"Bearer {tok}", "X-Upload-Content-Type": "video/mp4"}, json=meta, timeout=30)
    init.raise_for_status()
    with open(path, "rb") as f:
        r = httpx.put(init.headers["Location"], content=f.read(), headers={"Content-Type": "video/mp4"}, timeout=600)
    r.raise_for_status()
    return r.json()["id"]


def youtube_metrics(brand: str, ids: list[str]) -> dict:
    tok = _yt_token(brand)
    r = httpx.get("https://www.googleapis.com/youtube/v3/videos", params={"part": "statistics", "id": ",".join(ids[:50])},
                  headers={"Authorization": f"Bearer {tok}"}, timeout=30).json()
    return {v["id"]: {"views": int(v["statistics"].get("viewCount", 0)), "likes": int(v["statistics"].get("likeCount", 0)),
                      "comments": int(v["statistics"].get("commentCount", 0))} for v in r.get("items", [])}


def publish(brand: str, platform: str, path: str, caption: str, hook: str) -> str:
    if platform == "tiktok":
        return tiktok_publish(brand, path, caption)
    if platform == "instagram":
        return instagram_publish(brand, path, caption)
    if platform == "facebook":
        return facebook_publish(brand, path, caption)
    if platform == "youtube":
        return youtube_publish(brand, path, caption, hook)
    raise NotConfigured(platform)


def metrics(brand: str, platform: str, remote_ids: list[str]) -> dict:
    if platform == "tiktok":
        return tiktok_metrics(brand, remote_ids)
    if platform == "youtube":
        return youtube_metrics(brand, remote_ids)
    if platform == "instagram":
        return {i: instagram_metrics(brand, i) for i in remote_ids}
    if platform == "facebook":
        return {i: facebook_metrics(brand, i) for i in remote_ids}
    return {}

