import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .company import company
from .routers import admin, auth
from .settings import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.create_all()
    yield


app = FastAPI(title=f"Портал {company.name}", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(auth.router)
app.include_router(admin.router)


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True}


# Веб-интерфейс (PWA): статика + index.html для всех путей приложения (/join/..., /chat/...).
if settings.web_dir.exists():
    app.mount("/assets", StaticFiles(directory=settings.web_dir / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        file = (settings.web_dir / path).resolve()
        if path and file.is_file() and settings.web_dir.resolve() in file.parents:
            return FileResponse(file)
        return FileResponse(settings.web_dir / "index.html")
