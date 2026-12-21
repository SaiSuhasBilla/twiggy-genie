"""Sign up, log in, read/update the profile."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import vocab
from app.auth import create_token, get_current_user, hash_password, verify_password
from app.db import get_db
from app.models import User
from app.schemas import AuthOut, LoginIn, ProfileUpdate, SignupIn, UserOut

router = APIRouter(prefix="/api", tags=["auth & profile"])


@router.post("/auth/signup", response_model=AuthOut, status_code=201)
def signup(body: SignupIn, db: Session = Depends(get_db)):
    if db.scalar(select(User).where(User.email == body.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    # No exact coordinates given -> use the city centre as the delivery location.
    lat, lng = (body.lat, body.lng) if body.lat is not None and body.lng is not None \
        else vocab.CITY_CENTERS[body.city]
    user = User(
        email=body.email, password_hash=hash_password(body.password), name=body.name or "",
        diet=body.diet, allergens=body.allergens or [], city=body.city, budget=body.budget or 500,
        address=body.address or "", lat=lat, lng=lng,
    )
    db.add(user)
    db.commit()
    return AuthOut(token=create_token(user.id), user=UserOut.model_validate(user))


@router.post("/auth/login", response_model=AuthOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email))
    # Same message for "no such user" and "wrong password" so attackers can't probe for emails.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    return AuthOut(token=create_token(user.id), user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.put("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    data = body.model_dump(exclude_unset=True)
    if ("lat" in data) != ("lng" in data):
        raise HTTPException(422, "Send lat and lng together")
    for key, value in data.items():
        if value is not None:
            setattr(user, key, value)
    if data.get("city") and "lat" not in data:
        user.lat, user.lng = vocab.CITY_CENTERS[user.city]  # moved city -> reset to that city's centre
    db.add(user)
    db.commit()
    return user
