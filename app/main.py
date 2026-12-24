"""App entry point. Run with:  uvicorn app.main:app --reload"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from app.db import Base, SessionLocal, engine
from app.errors import ServiceError
from app.mcp_server import gateway, mcp_lifespan
from app.routers import auth_routes, cart_routes, catalog_routes, chat_routes, eval_routes, order_routes
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(app: FastAPI):
    # On startup: create any missing tables, then load the dataset if the database is empty.
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_if_empty(db)
    async with mcp_lifespan():   # the MCP server lives and dies with the web app
        yield


app = FastAPI(
    title="Twiggy Commerce API",
    version="0.4.0",
    description="Restaurants, menus, carts and orders for Twiggy. Open /docs to try it.",
    lifespan=lifespan,
)

app.include_router(auth_routes.router)
app.include_router(catalog_routes.router)
app.include_router(eval_routes.router)
app.include_router(cart_routes.router)
app.include_router(order_routes.router)
app.include_router(chat_routes.router)

# The MCP server. Both spellings are registered so clients never get redirected (a redirected POST can break).
app.router.routes.append(Route("/mcp", endpoint=gateway))
app.router.routes.append(Route("/mcp/", endpoint=gateway))

# Browser-based tools (MCP Inspector in direct mode, a web chat on another domain) need CORS.
# Safe here: logins are bearer tokens in a header, not cookies.
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
    expose_headers=["Mcp-Session-Id"],
)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError):
    """Every business-rule refusal becomes {"detail": {"code": ..., "message": ..., ...}} with a 4xx status."""
    return JSONResponse(status_code=exc.status, content={"detail": exc.to_dict()})


@app.get("/api/health", tags=["meta"])
def health():
    return {"status": "ok"}


# The web page (Genie). Mounted LAST so every /api and /mcp route above is matched first.
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "static", html=True), name="web")
