import logging
import mimetypes
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import assistant, chats, db, push  # noqa: F401 — push и assistant регистрируют обработчики сообщений
from .company import company
from .routers import admin, auth
from .routers import chats as chats_router
from .routers import features, notify, worker
from .settings import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# Типы файлов веб-интерфейса задаём явно: системные таблицы бывают неверными (.js как text/plain).
for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                    (".svg", "image/svg+xml"), (".webmanifest", "application/manifest+json")):
    mimetypes.add_type(_type, _ext)


async def startup() -> None:
    await db.create_all()
    async with db.Session() as session:
        await chats.seed(session)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup()
    yield


app = FastAPI(title=f"Портал {company.name}", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(chats_router.router)
app.include_router(features.router)
app.include_router(notify.router)
app.include_router(worker.router)


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest() -> JSONResponse:
    """Манифест PWA с названием компании — портал ставится на телефон и компьютер как приложение."""
    return JSONResponse({
        "name": company.name, "short_name": company.name[:12], "start_url": "/", "scope": "/",
        "display": "standalone", "background_color": "#ffffff", "theme_color": "#3390ec", "lang": "ru",
        "icons": [{"src": f"/icons/icon-{s}.png", "sizes": f"{s}x{s}", "type": "image/png", "purpose": "any maskable"}
                  for s in (192, 512)],
    }, media_type="application/manifest+json")


# Веб-интерфейс (PWA): статика + index.html для всех путей приложения (/join/..., /chat/...).
if settings.web_dir.exists():
    app.mount("/assets", StaticFiles(directory=settings.web_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        # index.html и service worker всегда проверяются заново — иначе после обновления портала
        # браузер может долго показывать старый интерфейс; файлы в /assets с хешем в имени не меняются
        fresh = {"Cache-Control": "no-cache"}
        file = (settings.web_dir / path).resolve()
        if path and file.is_file() and settings.web_dir.resolve() in file.parents:
            return FileResponse(file, headers=fresh)
        return FileResponse(settings.web_dir / "index.html", headers=fresh)
