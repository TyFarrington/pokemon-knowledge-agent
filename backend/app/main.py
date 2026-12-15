import logging
import os
import sys
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import DataMissing, get_engine, get_session
from app.desktop_auth import DesktopTokenMiddleware
from app.evaluator import api as evaluator_api
from app.evaluator import runtime as evaluator_runtime
from app.evaluator import store as evaluator_store
from app.health import DataHealth, check_data
from app.ingest import models3d
from app.retrieval import graph
from app.routes import router
from app.user_data import migrate

# Host names the API answers to (see TrustedHostMiddleware below).
LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]", "testserver"]  # IPv6 keeps its brackets

log = logging.getLogger(__name__)


def _warm_graph() -> None:
    """Build the knowledge graph cache (~0.8 s) before the first visitor or agent call needs it."""
    try:
        for session in get_session():
            graph.full_graph_json(session)
    except Exception:  # the endpoint builds it on demand anyway; just say why warming failed
        log.warning("Couldn't pre-build the knowledge graph cache", exc_info=True)


def _exit_with_desktop_app() -> None:
    """The desktop app keeps this process's stdin open; when the app ends for any reason (even
    force-killed), Windows closes the pipe and the backend exits instead of running on unseen."""
    sys.stdin.buffer.read()
    log.info("Desktop app closed; stopping")
    os._exit(0)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Creates user.db on first run; on upgrade, copies it to backups/ before migrating.
    if saved := migrate(get_settings().user_db):
        log.info("Migrated user data; the previous copy is %s", saved)
    threading.Thread(target=_warm_graph, name="warm-graph", daemon=True).start()
    if get_settings().desktop_api_token:
        threading.Thread(target=_exit_with_desktop_app, name="desktop-watch", daemon=True).start()
    _start_evaluator()
    yield
    evaluator_runtime.install(None)  # finish running jobs; pending ones are recorded interrupted


def _start_evaluator() -> None:
    """Off by default: no service, no threads, nothing loaded. On: workers start, the canonical
    facts load on the first job."""
    try:
        with Session(get_engine()) as session:
            settings = evaluator_store.load_settings(session)
    except (SQLAlchemyError, ValueError):
        log.warning("Evaluator settings unreadable; the evaluator stays off", exc_info=True)
        return
    if settings.mode != "off":
        evaluator_runtime.install(evaluator_api.build_service(settings))


app = FastAPI(title="Pokémon Knowledge Agent", lifespan=lifespan)
app.include_router(router)
app.include_router(evaluator_api.router)

# Fixed 3D models built at ingestion (app/ingest/rig.py). Created up front so the mount never fails.
models3d.POSED_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media/models", StaticFiles(directory=models3d.POSED_DIR), name="models")


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """Like FastAPI's default 422, minus the echoed input: request bodies can hold secrets
    (API keys) and clients never need their own input repeated back."""
    errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


# JSON shrinks ~14x (the knowledge graph: 1.38 MB -> ~100 KB). Chat streams (event-stream) stay
# uncompressed so tokens arrive as they're written; media is already compressed.
app.add_middleware(
    GZipMiddleware,
    minimum_size=1024,
    compresslevel=6,  # level 9 (the default) takes ~45 ms on the graph for ~10% smaller output
    exclude_content_types=(  # exact media types, not prefixes
        "text/event-stream",
        "model/gltf-binary",
        "application/octet-stream",  # how the .glb models are served
        *(f"image/{t}" for t in ("png", "webp", "jpeg", "gif", "avif")),
        *(f"audio/{t}" for t in ("ogg", "mpeg", "wav")),
    ),
)
if token := get_settings().desktop_api_token:
    app.add_middleware(DesktopTokenMiddleware, token=token.get_secret_value())
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
# Added last, so it runs first: only requests addressed to this computer. A web page that points
# its own domain at 127.0.0.1 (DNS rebinding) still sends its domain as Host and is refused here.
# This matters most in development, where there is no per-launch token. "testserver" is the
# test client's host name; it isn't a name anyone outside this machine can point at it.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/data")
def health_data() -> JSONResponse:
    try:
        result = check_data(get_engine())
    except DataMissing:
        result = DataHealth(reference_ready=False, error="reference.db not found")
    return JSONResponse(result.model_dump(), status_code=200 if result.ok else 503)
