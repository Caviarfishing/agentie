"""Setările aplicației. Totul se citește din fișierul .env (vezi .env.example)."""
import json
import os
from pathlib import Path

BASE = Path(os.getenv("AGENTIE_HOME", Path(__file__).resolve().parent.parent))
try:  # pe Windows / fără Docker, setările vin din fișierul .env de lângă aplicație
    from dotenv import load_dotenv
    load_dotenv(BASE / ".env")
except ImportError:
    pass
DATA = Path(os.getenv("AGENTIE_DATA", BASE / "data"))
MEDIA = DATA / "media"          # fișiere încărcate (originale)
OUT = DATA / "out"              # clipuri generate
MUSIC = DATA / "music"          # muzică fără drepturi de autor, pe brand: music/<brand>/*.mp3
TMP = DATA / "tmp"
for p in (DATA, MEDIA, OUT, MUSIC, TMP):
    p.mkdir(parents=True, exist_ok=True)

DB_URL = os.getenv("DB_URL", f"sqlite:///{DATA / 'agentie.db'}")
PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000")  # adresa publică a serverului
APP_PASSWORD = os.getenv("APP_PASSWORD", "")  # gol = parola se alege la prima deschidere a aplicației
PASSFILE = DATA / "parola.sha256"
TIMEZONE = os.getenv("TZ_NAME", "Europe/Bucharest")

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base")   # subtitrări; "base" e de ~3 ori mai rapid ca "small" pe 2 procesoare

FONT_BOLD = os.getenv("FONT_BOLD", str(BASE / "fonts" / "Inter-Black.otf"))
FONT_SEMI = os.getenv("FONT_SEMI", str(BASE / "fonts" / "Inter-Bold.otf"))

# Câte postări pe zi pregătește agentul (pe brand) și la ce oră trimite lista de aprobare
POSTS_PER_DAY = int(os.getenv("POSTS_PER_DAY", "6"))  # TikTok permite în jur de 15/zi prin API
PLAN_HOUR = int(os.getenv("PLAN_HOUR", "20"))

# Brandurile sunt complet separate: conturi, texte, publicuri diferite.
BRANDS_FILE = BASE / "brands.json"


def brands() -> dict:
    return json.loads(BRANDS_FILE.read_text(encoding="utf-8"))


def brand(key: str) -> dict:
    b = brands()[key]
    b["key"] = key
    return b


def token(brand_key: str, name: str) -> str:
    """Tokenii API se țin în .env, câte unul pe brand: ex. CAVIAR_TIKTOK_TOKEN."""
    return os.getenv(f"{brand_key.upper()}_{name.upper()}", "")
