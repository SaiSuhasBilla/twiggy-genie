"""Checks your DATABASE_URL step by step and says what is wrong, without ever printing the password.
Run:  python -m app.check_db            (reads DATABASE_URL from .env or the environment)
"""
import os
import re
import sys

from dotenv import load_dotenv

load_dotenv()


def advice(url: str) -> list[str]:
    """Typical mistakes in a pasted connection string, found without revealing any of it."""
    tips = []
    if url != url.strip():
        tips.append("There are spaces or a line break before or after the URL. Remove them.")
    if url[:1] in "'\"" or url[-1:] in "'\"":
        tips.append("The URL is wrapped in quote marks. Remove the quotes.")
    if url.lower().lstrip("'\" ").startswith("psql"):
        tips.append("It starts with 'psql'. Neon shows a command; copy only the part that starts with postgresql://")
    if not re.match(r"^[\"']?\s*(postgres(ql)?(\+psycopg)?|sqlite)(:)", url.strip(), re.I):
        tips.append("It must start with postgresql:// (or sqlite:///). Check you copied the whole string.")
    if url.strip(" '\"").lower().startswith("postgres") and url.count("@") != 1:
        tips.append(f"It has {url.count('@')} '@' signs and must have exactly one (between the password and the host). "
                    "A password containing '@' or other symbols must be changed in Neon (Roles -> reset password) to letters and digits.")
    if "[" in url or "]" in url or "<" in url or ">" in url or "YOUR" in url.upper() or "PASSWORD" in url.upper():
        tips.append("It still contains a placeholder like [YOUR-PASSWORD] or <password>. Replace it with the real value.")
    if "\n" in url or "\r" in url:
        tips.append("It spans more than one line. It must be a single line.")
    return tips


def main() -> int:
    raw = os.getenv("DATABASE_URL", "")
    if not raw:
        print("DATABASE_URL is empty. Add it to .env (or set it in Render's Environment tab).")
        return 2
    print(f"Length: {len(raw)} characters; starts with: {raw[:14]!r}")
    problems = advice(raw)
    for tip in problems:
        print("  -", tip)

    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from app import config

    url_text = config.DATABASE_URL if hasattr(config, "DATABASE_URL") else raw
    try:
        url = make_url(url_text)
    except Exception as e:                       # noqa: BLE001
        print("\nPARSE FAILED: SQLAlchemy cannot read the URL.", type(e).__name__)
        print("Fix the points above, then run this check again." if problems else
              "Nothing obvious was found. In Neon use Connect -> copy the connection string again, then paste it fresh.")
        return 1
    print(f"Parsed OK: driver={url.drivername}, user={url.username}, host={url.host}, database={url.database}, password=****")
    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as conn:
            version = conn.execute(text("select version()" if url.get_backend_name() != "sqlite" else "select sqlite_version()")).scalar()
        print("CONNECTED:", str(version)[:60])
    except Exception as e:                       # noqa: BLE001
        msg = str(e)
        if url.password and len(url.password) >= 6:      # never show the password, but do not mangle short words
            msg = msg.replace(url.password, "****")
        print("\nCONNECTION FAILED:", type(e).__name__)
        print(msg[:300])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
