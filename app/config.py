"""All settings live here, read from environment variables (or a local .env file)."""
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # reads .env if present; real environment variables win over .env


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite:///./twiggy.db")
    # Neon and others hand out "postgres://" or "postgresql://" URLs.
    # SQLAlchemy needs to be told which driver to use (psycopg 3).
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _database_url()
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-secret-change-me")

# Token lifetimes
ACCESS_TOKEN_HOURS = 24      # normal login tokens
EVAL_TOKEN_DAYS = 30         # tokens from /api/eval/token (graders may reuse them)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Delivery ETA model (documented in ARCHITECTURE.md):
#   travel_minutes = straight-line km * ROAD_FACTOR / AVG_SPEED_KMPH * 60  (at least MIN_TRAVEL_MINUTES)
#   eta_minutes    = dish prep_minutes + travel_minutes
ROAD_FACTOR = 1.3
AVG_SPEED_KMPH = 25
MIN_TRAVEL_MINUTES = 5

# Safety limit: asking for more than this requires an explicit second confirmation (Phase 2)
HIGH_VALUE_ORDER_LIMIT = 2000
