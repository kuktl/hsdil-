import traceback
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.logger import log


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def bad_request(msg: str, details: Any = None) -> AppError:
    return AppError(400, "BAD_REQUEST", msg, details)


def unauthorized(msg: str = "Please log in again") -> AppError:
    return AppError(401, "UNAUTHORIZED", msg)


def forbidden(msg: str = "You don't have access to this") -> AppError:
    return AppError(403, "FORBIDDEN", msg)


def password_change_required() -> AppError:
    return AppError(403, "PASSWORD_CHANGE_REQUIRED", "Please choose your own password first")


def not_found(msg: str = "Not found") -> AppError:
    return AppError(404, "NOT_FOUND", msg)


def conflict(msg: str) -> AppError:
    return AppError(409, "CONFLICT", msg)


def too_many(msg: str) -> AppError:
    return AppError(429, "TOO_MANY_REQUESTS", msg)


def _error_json(status: int, code: str, message: str, details: Any = None) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return JSONResponse(status_code=status, content={"error": body})


def server_error(request: Request, exc: Exception) -> JSONResponse:
    """The 500 answer for an unexpected error. Built inside the middleware stack (see app.main),
    so it still gets CORS headers and a browser shows "Something went wrong" rather than
    "can't reach the server"."""
    request.state.error_message = "Unexpected error (traceback above)"
    log.error("SERVER", f"Unexpected error in {request.method} {request.url.path}")
    traceback.print_exception(exc)
    detail = None if settings.is_server else repr(exc)
    return _error_json(500, "SERVER_ERROR", "Something went wrong on our side", detail)


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError):
        fields = ""
        if isinstance(exc.details, list) and any(d["message"] != exc.message for d in exc.details):
            fields = " (" + "; ".join(f"{d['field']}: {d['message']}" for d in exc.details) + ")"
        request.state.error_message = exc.message + fields
        return _error_json(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        if any(e.get("type") == "json_invalid" for e in errors):
            request.state.error_message = "Request body is not valid JSON"
            return _error_json(400, "BAD_JSON", "Request body is not valid JSON")

        details = []
        for e in errors:
            loc = [str(p) for p in e["loc"] if p not in ("body", "query", "path")]
            details.append({"field": ".".join(loc) or "body", "message": e["msg"].removeprefix("Value error, ")})
        summary = "; ".join(f"{d['field']}: {d['message']}" for d in details)
        request.state.error_message = f"Some fields are invalid ({summary})"
        return _error_json(400, "BAD_REQUEST", "Some fields are invalid", details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            request.state.error_message = "No such route"
            return _error_json(404, "NOT_FOUND", "This API route doesn't exist")
        if exc.status_code == 405:
            request.state.error_message = "Method not allowed for this route"
            return _error_json(405, "METHOD_NOT_ALLOWED", "This URL doesn't accept this method")
        request.state.error_message = str(exc.detail)
        return _error_json(exc.status_code, "HTTP_ERROR", str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        return server_error(request, exc)
