from __future__ import annotations

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.admin.routes import page_router as admin_page_router
from app.api.admin.routes import router as admin_router
from app.api.public.routes import router as public_router
from app.core.logging import configure_logging

configure_logging()

app = FastAPI(title="Qingdao Youth Policy Hub", version="0.1.0")
app.mount("/static", StaticFiles(directory="web/static"), name="static")
app.include_router(public_router)
app.include_router(admin_router)
app.include_router(admin_page_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
