"""The endpoint the graders' automated tests use to get a fresh user + token.

POST /api/eval/token  {"diet": "veg", "allergens": ["peanut"], "city": "Pune", "budget": 500}
  -> {"token": "..."}   (use as the MCP bearer token)
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import vocab
from app.auth import create_token
from app.db import get_db
from app.models import User
from app.schemas import EvalProfileIn

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post("/token")
def eval_token(body: EvalProfileIn | None = None, db: Session = Depends(get_db)):
    p = body or EvalProfileIn()
    lat, lng = vocab.CITY_CENTERS[p.city]
    user = User(
        email=None, password_hash=None,  # no password -> this user can never log in, only use the token
        name="eval user", diet=p.diet, allergens=p.allergens, city=p.city, budget=p.budget,
        address=p.address or f"Central {p.city}", lat=lat, lng=lng, is_eval=True,
    )
    db.add(user)
    db.commit()
    return {"token": create_token(user.id, eval_user=True)}
