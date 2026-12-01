import os
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from .auth import get_current_user
from .database import init_db
from .routers import auth, users, organizations, search, machines, dashboard, settings

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

_env_name = os.getenv("ENVIRONMENT", "").strip().lower()
_db_name = os.getenv("DB_NAME", "").strip().lower()
is_production = (
    _env_name not in ("development", "dev", "local")
    or _db_name in ("foodie_prod", "prod", "production")
)

app = FastAPI(
    title="PowerTech Energy — Foodie Composter API",
    description="Operations REST API for Foodie Composter Telemetry Platform",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if is_production else "/docs",
    redoc_url=None if is_production else "/redoc",
)

ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]

allowed_origins_env = os.getenv("ALLOWED_ORIGINS")
if allowed_origins_env:
    for origin in allowed_origins_env.split(","):
        cleaned = origin.strip().rstrip("/")
        if cleaned and cleaned not in ALLOWED_ORIGINS:
            ALLOWED_ORIGINS.append(cleaned)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1|.*\.devtunnels\.ms|.*\.ngrok-free\.app|.*\.loca\.lt)(:\d+)?" if not is_production else None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Accept", "X-Requested-With"],
    expose_headers=["X-Total-Count"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def add_no_cache_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api"):
        response.headers.setdefault("Cache-Control", "no-store, no-cache, must-revalidate")
        response.headers.setdefault("Pragma", "no-cache")
    return response


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if is_production or request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


app.include_router(auth.router)
app.include_router(users.router)
app.include_router(organizations.router)
app.include_router(search.router)
app.include_router(machines.router)
app.include_router(dashboard.router)
app.include_router(settings.router)

@app.get("/api/machine-models", tags=["Machines"])
def get_machine_models_alias(_current_user: dict = Depends(get_current_user)):
    return machines.get_machine_models()

@app.get("/", tags=["Health"])
def root():
    return {
        "status": "online"
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="0.0.0.0", port=5000, reload=True)
