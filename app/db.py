"""Baza de date: materiale încărcate, clipuri generate, postări, statistici."""
from datetime import datetime
from typing import Optional

from pydantic import NaiveDatetime
from sqlmodel import Field, Session, SQLModel, create_engine, select  # noqa: F401

from .config import DB_URL

engine = create_engine(DB_URL, connect_args={"check_same_thread": False} if DB_URL.startswith("sqlite") else {})


class Asset(SQLModel, table=True):
    """Ce încarci tu: video, poză sau frază."""
    id: Optional[int] = Field(default=None, primary_key=True)
    brand: str
    kind: str                      # video | photo | phrase
    batch: str = ""                # încărcate împreună (aceeași ieșire la pescuit) → și o poveste comună
    path: str = ""                 # fișierul original
    text: str = ""                 # pentru fraze / note
    status: str = "new"            # new | processing | done | error
    error: str = ""
    analysis: str = ""             # JSON: durată, momente-cheie, transcriere, descriere AI
    style: str = "auto"            # stilul de montaj cerut la încărcare (auto = alege agentul)
    frame: str = "auto"
    look: str = "auto"
    created: NaiveDatetime = Field(default_factory=datetime.utcnow)


class Clip(SQLModel, table=True):
    """Un clip vertical gata de postat (o variantă)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    brand: str
    asset_id: Optional[int] = None
    path: str
    thumb: str = ""
    duration: float = 0
    hook: str = ""
    hook_style: str = ""           # intrebare | curiozitate | afirmatie | numar | provocare
    fmt: str = ""                  # teaser | moment | poveste | poze | fraza | date
    caption: str = ""
    hashtags: str = ""
    status: str = "nou"            # nou (propus) | aprobat (în galerie) | regenerare (se reface)
    style: str = ""                # cinematic | comedy | actiune | documentar | emotional | viral | trailer
    frame: str = "auto"
    look: str = "auto"
    meta: str = ""                 # JSON: de ex. materialele unui colaj recap
    created: NaiveDatetime = Field(default_factory=datetime.utcnow)


class Job(SQLModel, table=True):
    """Coada de lucru salvată: dacă serverul repornește (ex. la o actualizare), lucrul continuă."""
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str
    args: str = "[]"
    status: str = "queued"          # queued | running | done | error
    created: NaiveDatetime = Field(default_factory=datetime.utcnow)


class Setting(SQLModel, table=True):
    """Setările tale: mențiuni și hashtaguri preferate etc."""
    key: str = Field(primary_key=True)
    value: str = ""


class Post(SQLModel, table=True):
    """O postare propusă pe o rețea, care așteaptă aprobarea ta."""
    id: Optional[int] = Field(default=None, primary_key=True)
    brand: str
    clip_id: int
    platform: str                  # tiktok | instagram | youtube | facebook
    caption: str = ""
    scheduled_at: NaiveDatetime
    status: str = "pending"        # pending | approved | rejected | published | failed
    remote_id: str = ""
    error: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    avg_watch: float = 0           # secunde vizionate în medie (unde rețeaua dă)
    metrics_at: Optional[NaiveDatetime] = None
    created: NaiveDatetime = Field(default_factory=datetime.utcnow)


def init_db():
    SQLModel.metadata.create_all(engine)
    # coloane noi în tabele existente (actualizări fără să pierzi datele)
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as con:
        for table, cols in SQLModel.metadata.tables.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for c in cols.columns:
                if c.name not in have:
                    default = c.default.arg if c.default is not None and not callable(c.default.arg) else ""
                    con.execute(text(f"ALTER TABLE {table} ADD COLUMN {c.name} VARCHAR DEFAULT '{default}'"))


def get_setting(key: str, default: str = "") -> str:
    with session() as s:
        r = s.get(Setting, key)
        return r.value if r else default


def set_setting(key: str, value: str):
    with session() as s:
        r = s.get(Setting, key) or Setting(key=key)
        r.value = value
        s.add(r)
        s.commit()


def session() -> Session:
    return Session(engine)
