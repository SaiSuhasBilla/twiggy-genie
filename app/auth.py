"""Passwords, tokens and the "who is calling?" dependency.

* Passwords are hashed with scrypt (built into Python) - we never store the password itself.
* After login the client gets a signed JWT. It sends it back as:  Authorization: Bearer <token>
* The same token format is used for the MCP server (Phase 3), so one user = one token = one
  isolated cart/order history everywhere.
"""
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import ACCESS_TOKEN_HOURS, EVAL_TOKEN_DAYS, SECRET_KEY
from app.db import get_db
from app.errors import ServiceError
from app.models import User

_ALGORITHM = "HS256"


# ---------- passwords ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
        return hmac.compare_digest(digest.hex(), digest_hex)  # constant-time compare
    except ValueError:
        return False


# ---------- tokens ----------
def create_token(user_id: str, *, eval_user: bool = False) -> str:
    lifetime = timedelta(days=EVAL_TOKEN_DAYS) if eval_user else timedelta(hours=ACCESS_TOKEN_HOURS)
    payload = {"sub": user_id, "exp": datetime.now(timezone.utc) + lifetime}
    return jwt.encode(payload, SECRET_KEY, algorithm=_ALGORITHM)


def user_id_from_token(token: str) -> str:
    """Returns the user id inside a valid token, or raises jwt exceptions."""
    payload = jwt.decode(token, SECRET_KEY, algorithms=[_ALGORITHM])
    return payload["sub"]


# ---------- FastAPI dependency ----------
_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    """Use as `user: User = Depends(get_current_user)` to protect an endpoint."""
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Missing or invalid token", headers={"WWW-Authenticate": "Bearer"}
    )
    if creds is None:
        raise unauthorized
    try:
        user_id = user_id_from_token(creds.credentials)
    except jwt.PyJWTError:
        raise unauthorized
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized
    return user


def bearer_token(header: str | None) -> str | None:
    """'Bearer abc.def' -> 'abc.def'. Returns None if the header is missing or not a Bearer header."""
    if not header:
        return None
    scheme, _, token = header.strip().partition(" ")
    return token.strip() or None if scheme.lower() == "bearer" else None


def user_from_authorization(db: Session, header: str | None) -> User:
    """Same job as get_current_user, for code that is not a FastAPI endpoint (the MCP tools).
    Called on EVERY tool call, with the header of that very request - nothing is remembered between calls."""
    token = bearer_token(header)
    if token is None:
        raise ServiceError("UNAUTHENTICATED", "Missing bearer token.", 401)
    try:
        user_id = user_id_from_token(token)
    except jwt.PyJWTError:
        raise ServiceError("UNAUTHENTICATED", "Invalid or expired token.", 401)
    user = db.get(User, user_id)
    if user is None:
        raise ServiceError("UNAUTHENTICATED", "Unknown user.", 401)
    return user
