import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from .database import WrongInstance, app_engine, check_ready
from . import model_center, ai_policy, assistant, conversations, evidence, exits, http, identity, ingest, queries, management, sites, log_reads, runtime_reads

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    async def expire_results():
        while True:
            await asyncio.sleep(2)
            await asyncio.to_thread(runtime_reads.purge)

    async with asyncio.TaskGroup() as group:
        cleanup = group.create_task(expire_results())
        try:
            yield
        finally:
            cleanup.cancel()
    if app_engine.cache_info().currsize:
        app_engine().dispose()
        app_engine.cache_clear()


app = FastAPI(title="SmartOps AI", lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
http.install(app)
for kind in runtime_reads.TOPICS:
    log_reads.CLAIMERS[kind] = runtime_reads.claim
for router in (model_center.router, identity.router, ingest.router, queries.router, exits.router, management.router,
               sites.router, evidence.router, ai_policy.router, assistant.router, conversations.router, log_reads.router, runtime_reads.router):
    app.include_router(router)


class Health(BaseModel):
    status: Literal["alive", "ready", "unavailable"]


@app.get("/health/live")
def live(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    return Health(status="alive")


@app.get("/health/ready", responses={503: {"model": Health}})
def ready(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    try:
        if check_ready():
            return Health(status="ready")
        reason = "schema_mismatch"
    except (OSError, WrongInstance, SQLAlchemyError) as exc:
        reason = type(exc).__name__
    logger.warning("Readiness check failed (%s)", reason)
    response.status_code = 503
    return Health(status="unavailable")
