from contextlib import asynccontextmanager
from collections import defaultdict, deque
import time

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.status import HTTP_429_TOO_MANY_REQUESTS

from app.api.routes import public_router, router
from app.api.auth_routes import router as auth_router
from app.api.studio_routes import router as studio_router
from app.api.scope_routes import router as scope_router
from app.config import get_settings
from app.database import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="BriefReady API", version="1.0.0", lifespan=lifespan)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(public_router)
app.include_router(auth_router)
app.include_router(router)
app.include_router(studio_router)
app.include_router(scope_router)

# Lightweight in-memory rate limit on analysis endpoints (default 100 requests/minute/IP).
# The threshold is configurable via ANALYSIS_RATE_LIMIT_PER_MINUTE / Settings.
_hits: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def rate_limit_analysis(request: Request, call_next):
    if request.url.path.endswith("/analyze") and request.method == "POST":
        key = request.client.host if request.client else "unknown"
        limit = max(1, int(get_settings().analysis_rate_limit_per_minute))
        now = time.monotonic()
        window = _hits[key]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            return Response(status_code=HTTP_429_TOO_MANY_REQUESTS, content="Analysis rate limit exceeded")
        window.append(now)
    return await call_next(request)


@app.get("/")
def root() -> dict[str, str]:
    return {"name": "BriefReady", "tagline": "AI proposes. Evidence validates. Humans approve."}
