"""Local development API guardrails, single-process rate limits."""
import logging
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from .database import WrongInstance
from .security import new_id, stamp, utc

logger = logging.getLogger(__name__)
MAX_BODY = 1024 * 1024
attempts = defaultdict(deque)


def error(request, status, code):
    response = {"error": {"code": code, "message": code}, "request_id": request.state.rid}
    if code == "clock_skew":
        response["server_time"] = stamp(utc())
    return JSONResponse(response, status_code=status, headers={"Cache-Control": "no-store"})


async def guard(request: Request, call_next):
    request.state.rid = new_id()
    if request.url.path.startswith("/api/"):
        login = request.url.path in ("/api/v1/session", "/api/v1/model-center") and request.method == "POST"
        key = (request.client.host if request.client else "local", request.url.path if login else False)
        hits, now = attempts[key], time.monotonic()
        while hits and now-hits[0] > 60:
            hits.popleft()
        if len(hits) >= (12 if login else 900):
            result = error(request, 429, "rate_limit")
            result.headers["Retry-After"] = str(max(1, int(61-(now-hits[0]))))
            return result
        hits.append(now)
        if request.method in ("POST", "PUT", "PATCH"):
            size = request.headers.get("content-length", "")
            limit = 65536 if (request.url.path.startswith("/api/v1/agent/read-requests/")
                              or request.url.path == "/api/v1/agent/container-exits") else MAX_BODY
            if request.url.path == "/api/v1/model-center":
                limit = 4096
            if not size.isdigit() or len(size)>8 or int(size)>limit:
                return error(request, 413, "size_limit")
            if int(size) and request.headers.get("content-type", "").split(";")[0] != "application/json":
                return error(request, 415, "json_required")
    response = await call_next(request)
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Request-ID"] = request.state.rid
    return response


async def bad_request(request, exc: RequestValidationError):
    return error(request, 422, "invalid_parameters")


async def business_error(request, exc: HTTPException):
    return error(request, exc.status_code, exc.detail)


async def dependency_error(request, exc):
    logger.warning("Dependency error %s %s", type(exc).__name__, request.state.rid)
    return error(request, 503, "storage_unavailable")


def install(app):
    app.middleware("http")(guard)
    app.add_exception_handler(RequestValidationError, bad_request)
    app.add_exception_handler(HTTPException, business_error)
    for exc in (SQLAlchemyError, WrongInstance, OSError):
        app.add_exception_handler(exc, dependency_error)
