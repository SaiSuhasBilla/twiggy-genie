"""App entry point. Run with:  uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import Base, SessionLocal, engine
from app.routers import auth_routes, catalog_routes, eval_routes
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(app: FastAPI):
    # On startup: create any missing tables, then load the dataset if the database is empty.
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_if_empty(db)
    yield


app = FastAPI(
    title="Twiggy Commerce API",
    version="0.1.0",
    description="Restaurants, menus, carts and orders for Twiggy. Open /docs to try it.",
    lifespan=lifespan,
)

app.include_router(auth_routes.router)
app.include_router(catalog_routes.router)
app.include_router(eval_routes.router)


@app.get("/api/health", tags=["meta"])
def health():
    return {"status": "ok"}
