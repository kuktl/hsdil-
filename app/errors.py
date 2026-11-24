"""Errors, and how they're turned into JSON for the app.

Every error the API returns has the same shape:
    { "error": { "code": "...", "message": "...", "details": ... } }
A consistent shape makes life easy for the mobile developer.
"""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.logger import log


class AppError(Exception):
    """A known, expected error (wrong password, missing field, not allowed)."""

    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


# Shortcuts used all over the code, e.g.  raise not_found("Batch not found")
def bad_request(msg: str, details: Any = None): return AppError(400, "BAD_REQUEST", msg, details)
def unauthorized(msg: str = "Please log in again"): return AppError(401, "UNAUTHORIZED", msg)
def forbidden(msg: str = "You don't have access to this"): return AppError(403, "FORBIDDEN", msg)
def not_found(msg: str = "Not found"): return AppError(404, "NOT_FOUND", msg)
def conflict(msg: str): return AppError(409, "CONFLICT", msg)
def too_many(msg: str): return AppError(429, "TOO_MANY_REQUESTS", msg)


def _error_json(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return JSONResponse(status_code=status, content={"error": body})


def _clean_message(msg: str) -> str:
    # Pydantic prefixes messages from our own checks with "Value error, ".
    return msg.removeprefix("Value error, ")


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        fields = ""
        if isinstance(exc.details, list) and any(d["message"] != exc.message for d in exc.details):
            fields = " (" + "; ".join(f"{d['field']}: {d['message']}" for d in exc.details) + ")"
        request.state.error_message = exc.message + fields  # shown in the terminal log line
        return _error_json(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        # Body that isn't valid JSON at all
        if any(e.get("type") == "json_invalid" for e in errors):
            request.state.error_message = "Request body is not valid JSON"
            return _error_json(400, "BAD_JSON", "Request body is not valid JSON")

        details = []
        for e in errors:
            # loc looks like ("body", "phone"); the app only cares about "phone"
            loc = [str(p) for p in e["loc"] if p not in ("body", "query", "path")]
            details.append({"field": ".".join(loc) or "body", "message": _clean_message(e["msg"])})
        request.state.error_message = "Some fields are invalid (" + "; ".join(
            f"{d['field']}: {d['message']}" for d in details) + ")"
        return _error_json(400, "BAD_REQUEST", "Some fields are invalid", details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            request.state.error_message = "No such route. Check the URL and method (see /docs)"
            return _error_json(404, "NOT_FOUND", "This API route doesn't exist")
        if exc.status_code == 405:
            request.state.error_message = "Wrong method for this URL (e.g. GET instead of POST)"
            return _error_json(405, "METHOD_NOT_ALLOWED", "This URL doesn't accept this method")
        request.state.error_message = str(exc.detail)
        return _error_json(exc.status_code, "HTTP_ERROR", str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        # A bug or a crash (database down, etc). Print everything we know.
        import traceback

        request.state.error_message = "Unexpected error (details above)"
        log.error("SERVER", f"Unexpected error in {request.method} {request.url.path}")
        traceback.print_exception(exc)
        return _error_json(500, "SERVER_ERROR", "Something went wrong on our side",
                           None if settings.is_production else repr(exc))
