from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.core.config import settings_cfg
from app.core.database import Base, engine, SessionLocal
from app.core.dependencies import require_active_user
from app.seed import seed_database, ensure_default_payment_modes, ensure_default_panchakarma
from app.services.delete_guard import purge_expired_trash
from app.routers import (
    auth,
    dashboard,
    patients,
    doctors,
    pathology,
    physiotherapy,
    panchakarma,
    billing,
    reports,
    settings,
    printers,
    payment_modes,
    counters,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
        ensure_default_payment_modes(db)
        ensure_default_panchakarma(db)
        purge_expired_trash(db, force=True)
    finally:
        db.close()
    yield


app = FastAPI(
    title="Alfa Care — Pathology & Physiotherapy Management API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings_cfg.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api/auth"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response


@app.get("/api/health")
def health_check():
    return {"status": "ok"}


# Public auth routes (with self-protected admin routes inside auth.router)
app.include_router(auth.router)

# Protected private business routers (require valid authenticated active user + session)
_auth_deps = [Depends(require_active_user)]
app.include_router(dashboard.router, dependencies=_auth_deps)
app.include_router(patients.router, dependencies=_auth_deps)
app.include_router(doctors.router, dependencies=_auth_deps)
app.include_router(pathology.router, dependencies=_auth_deps)
app.include_router(physiotherapy.router, dependencies=_auth_deps)
app.include_router(panchakarma.router, dependencies=_auth_deps)
app.include_router(billing.router, dependencies=_auth_deps)
app.include_router(reports.router, dependencies=_auth_deps)
app.include_router(settings.router, dependencies=_auth_deps)
app.include_router(printers.router, dependencies=_auth_deps)
app.include_router(payment_modes.router, dependencies=_auth_deps)
app.include_router(counters.router, dependencies=_auth_deps)

# Optional single-host live serving of built React SPA (used on Clinic Windows PC / standalone live mode)
_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if settings_cfg.SERVE_FRONTEND_DIST and (_DIST_DIR / "index.html").exists():
    _assets_dir = _DIST_DIR / "assets"
    if _assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_frontend_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (_DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and _DIST_DIR.resolve() in candidate.parents:
            return FileResponse(str(candidate))
        return FileResponse(str(_DIST_DIR / "index.html"))
