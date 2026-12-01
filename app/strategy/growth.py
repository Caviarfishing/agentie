"""Strategul de creștere: învață din rezultate ce format, ce tip de hook și ce oră aduc cele mai multe vizualizări,
apoi alege planul pentru ziua următoare. Testează mereu și variante noi (20%), ca să nu rămână blocat pe o singură rețetă."""
import math
import random
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from sqlmodel import select

from ..config import POSTS_PER_DAY, TIMEZONE, brand as get_brand
from ..db import Clip, Post, session

EXPLORE = 0.2
HOURS = [7, 9, 12, 15, 17, 19, 20, 21]
# cum se împart postările zilei între rețele (se scalează la POSTS_PER_DAY)
PLATFORM_WEIGHT = {"tiktok": 1}


def post_score(p: Post, med_views: float) -> float:
    """Scor 0..~3: vizualizări față de mediana contului + implicare (comentariile și distribuirile contează mai mult)."""
    if p.views <= 0:
        return 0.0
    reach = math.log1p(p.views) / math.log1p(max(med_views, 1))
    eng = (p.likes + 3 * p.comments + 5 * p.shares) / p.views
    return reach + 4 * eng


def learn(brand_key: str) -> dict:
    """Media scorului pe fiecare „braț”: format, stil de hook, oră, pe fiecare rețea."""
    with session() as s:
        rows = s.exec(select(Post, Clip).where(Post.brand == brand_key, Post.status == "published",
                                               Post.clip_id == Clip.id, Post.views > 0)).all()
    arms = defaultdict(list)
    by_platform = defaultdict(list)
    for p, _ in rows:
        by_platform[p.platform].append(p.views)
    for p, c in rows:
        sc = post_score(p, median(by_platform[p.platform]))
        hour = p.scheduled_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(TIMEZONE)).hour
        for key in (("fmt", c.fmt), ("hook", c.hook_style), ("hour", hour), ("dur", int(c.duration // 10) * 10),
                    ("style", c.style or "viral")):
            arms[(p.platform, *key)].append(sc)
    return {k: (sum(v) / len(v), len(v)) for k, v in arms.items()}


def _value(stats: dict, platform: str, kind: str, val) -> float:
    # până apar date reale: serile sunt orele de vârf pentru publicul de pescari
    prior = {7: 0.85, 9: 0.8, 12: 0.9, 15: 0.9, 17: 1.0, 19: 1.15, 20: 1.2, 21: 1.1}.get(val, 1.0) if kind == "hour" else 1.0
    m, n = stats.get((platform, kind, val), (prior, 0))
    # optimism pentru variantele puțin testate (UCB simplu)
    return m + 0.6 / math.sqrt(n + 1)


def daily_counts(platforms: list[str], total: int) -> dict:
    w = {p: PLATFORM_WEIGHT.get(p, 1) for p in platforms}
    s = sum(w.values())
    counts = {p: max(1, round(total * w[p] / s)) for p in platforms}
    while sum(counts.values()) > total and max(counts.values()) > 1:
        counts[max(counts, key=counts.get)] -= 1
    return counts


def plan_day(brand_key: str, day: datetime | None = None) -> list[Post]:
    """Creează postările propuse pentru o zi (status „pending” = așteaptă aprobarea ta)."""
    b = get_brand(brand_key)
    tz = ZoneInfo(TIMEZONE)
    day = (day or datetime.now(tz) + timedelta(days=1)).astimezone(tz)
    stats = learn(brand_key)
    created = []
    with session() as s:
        # agentul programează doar din galeria ta de clipuri aprobate
        clips = [c for c in s.exec(select(Clip).where(Clip.brand == brand_key, Clip.status == "aprobat")).all() if c.path]
        posted = {(p.clip_id, p.platform) for p in s.exec(select(Post).where(Post.brand == brand_key,
                                                                              Post.status != "rejected")).all()}
        start = datetime(day.year, day.month, day.day, tzinfo=tz)
        taken_hours = {(p.platform, p.scheduled_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).hour)
                       for p in s.exec(select(Post).where(Post.brand == brand_key)).all()
                       if start.astimezone(ZoneInfo("UTC")).replace(tzinfo=None) <= p.scheduled_at
                       < (start + timedelta(days=1)).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)}
        for platform, n in daily_counts(b["platforms"], POSTS_PER_DAY).items():
            free = [c for c in clips if (c.id, platform) not in posted]
            for _ in range(n):
                if not free:
                    break
                if random.random() < EXPLORE:
                    clip = random.choice(free)
                else:
                    def val(c):
                        age_days = (datetime.utcnow() - c.created).days
                        return (_value(stats, platform, "fmt", c.fmt) + _value(stats, platform, "hook", c.hook_style)
                                + _value(stats, platform, "dur", int(c.duration // 10) * 10) - 0.02 * age_days)
                    clip = max(free, key=val)
                free.remove(clip)
                hours = [h for h in HOURS if (platform, h) not in taken_hours] or HOURS
                hour = random.choice(hours) if random.random() < EXPLORE else max(hours, key=lambda h: _value(stats, platform, "hour", h))
                taken_hours.add((platform, hour))
                when = start.replace(hour=hour, minute=random.choice([0, 5, 10, 15])).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
                from ..ai.brain import platform_caption
                p = Post(brand=brand_key, clip_id=clip.id, platform=platform, scheduled_at=when,
                         caption=platform_caption(b, clip.caption, clip.hashtags.split(), platform))
                s.add(p)
                created.append(p)
        s.commit()
        for p in created:
            s.refresh(p)
    return created


STYLES = ("cinematic", "comedy", "actiune", "documentar", "emotional", "viral")


def pick_style(brand_key: str) -> str:
    """Stilul de montaj: după ce apar rezultate, agentul preferă stilul care aduce vizualizări (dar mai și testează)."""
    stats = learn(brand_key)
    if not any(k[1] == "style" for k in stats) or random.random() < EXPLORE:
        return "auto"
    return max(STYLES, key=lambda st: _value(stats, "tiktok", "style", st))


def suggest_time(brand_key: str, as_utc: bool = False):
    """Următoarea oră bună pentru TikTok (învățată din rezultate; seara, până apar date)."""
    tz = ZoneInfo(TIMEZONE)
    stats = learn(brand_key)
    now = datetime.now(tz)
    with session() as s:
        taken = {p.scheduled_at.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).strftime("%Y-%m-%dT%H")
                 for p in s.exec(select(Post).where(Post.brand == brand_key, Post.status.in_(["pending", "approved"]))).all()}
    best = sorted(HOURS, key=lambda h: -_value(stats, "tiktok", "hour", h))
    t = now + timedelta(hours=1)
    found = False
    for day in range(0, 7):
        d = now + timedelta(days=day)
        for h in best:
            c = d.replace(hour=h, minute=0, second=0, microsecond=0)
            if c > now + timedelta(minutes=20) and c.strftime("%Y-%m-%dT%H") not in taken:
                t, found = c, True
                break
        if found:
            break
    if as_utc:
        return t.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return t.strftime("%Y-%m-%dT%H:%M")
