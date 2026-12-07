import logging
from fastapi.staticfiles import StaticFiles
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse
from app.config import get_settings
from app.db import ping
from app.routers import audit, auth, bookings, coworkings, users
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Coworking Booking API", version="1.0.0")


class CachedStatic(StaticFiles):
    """Статика з коротким кешем у браузері (ETag/Last-Modified StaticFiles віддає сам)."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code in (200, 304):
            resp.headers["Cache-Control"] = "public, max-age=300"
        return resp


app.mount("/static", CachedStatic(directory=str(BASE_DIR / "templates")), name="static")
app.add_middleware(GZipMiddleware, minimum_size=1000)
origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"],
    expose_headers=["X-Auth-Step"],
)
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
for r in (auth.router, users.router, coworkings.router, bookings.router, audit.router):
    app.include_router(r)


@app.get("/health", tags=["service"])
def health():
    try:
        ping()
    except Exception:
        raise HTTPException(503, "БД недоступна.")
    return {"status": "ok"}


# 2. Добавляем эндпоинт для выдачи index.html
@app.get("/", response_class=HTMLResponse, tags=["frontend"])
def read_index():
    # Формируем точный путь к app/templates/index.html
    file_path = BASE_DIR / "templates" / "index.html"

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="index.html не найден")

    with open(file_path, "r", encoding="utf-8") as f:
        html_content = f.read()

    return html_content
@app.get("/admin", response_class=HTMLResponse, tags=["frontend"])
def read_admin():
    file_path = BASE_DIR / "templates" / "admin.html"
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="admin.html не найден")
    return file_path.read_text(encoding="utf-8")

@app.get("/manager", response_class=HTMLResponse, tags=["frontend"])
def read_manager():
    file_path = BASE_DIR / "templates" / "manager.html"
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="manager.html не найден")
    return file_path.read_text(encoding="utf-8")
