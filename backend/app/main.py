import asyncio
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from .core.config import expand_cors_origins, settings
from .api.routes import router
from .api.python_routes import router as python_router
from .api.developer_routes import router as developer_router
from .api.browser_routes import router as browser_router
from .api.documents_routes import router as documents_router
from .api.drizby_routes import router as drizby_router
from .core.browser_runtime import browser_manager
from .core.python_runtime import python_kernel_manager

app = FastAPI(title="Vesper", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(expand_cors_origins(settings.cors_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router, prefix="/api")
app.include_router(python_router, prefix="/api")
app.include_router(developer_router, prefix="/api")
app.include_router(browser_router, prefix="/api")
app.include_router(documents_router, prefix="/api")
app.include_router(drizby_router, prefix="/api")
logger = logging.getLogger(__name__)


@app.on_event("startup")
async def start_python_session_cleanup():
    async def cleanup_loop():
        while True:
            try:
                await asyncio.to_thread(python_kernel_manager.cleanup_idle)
            except Exception:
                logger.exception("Could not clean up idle Python sessions")
            try:
                await asyncio.to_thread(browser_manager.cleanup_idle)
            except Exception:
                logger.exception("Could not clean up idle browser sessions")
            await asyncio.sleep(300)

    app.state.python_cleanup_task = asyncio.create_task(cleanup_loop())


@app.on_event("shutdown")
async def stop_python_session_cleanup():
    task = getattr(app.state, "python_cleanup_task", None)
    if task:
        task.cancel()


@app.get("/api/health")
def health():
    return {"status": "ok"}
