"""Unified API error shape: `{code, message, details}` — never leak stack traces."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.services.auth import OAUTH_FLOW_COOKIE, OAUTH_FLOW_COOKIE_PATH, AuthError
from app.services.opportunities import TrackerError

logger = logging.getLogger(__name__)


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, Any] | list[Any] | None = None


class AppError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AuthError)
    async def handle_auth_error(request: Request, exc: AuthError) -> JSONResponse:
        body = ErrorResponse(code=exc.code, message=exc.message, details=None)
        response = JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(),
            headers={"Cache-Control": "no-store"},
        )
        if request.url.path == "/api/v1/auth/google/callback":
            response.delete_cookie(
                key=OAUTH_FLOW_COOKIE,
                path=OAUTH_FLOW_COOKIE_PATH,
                secure=True,
                httponly=True,
                samesite="lax",
            )
        return response

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        body = ErrorResponse(code=exc.code, message=exc.message, details=exc.details)
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(TrackerError)
    async def handle_tracker_error(_request: Request, exc: TrackerError) -> JSONResponse:
        body = ErrorResponse(code=exc.code, message=exc.message, details=exc.details)
        return JSONResponse(
            status_code=exc.status_code,
            content=body.model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        body = ErrorResponse(
            code=f"http_{exc.status_code}",
            message=str(exc.detail) if exc.detail else "Request failed.",
            details=None,
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump())

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        safe_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "Invalid value."),
                "type": err.get("type", "validation_error"),
            }
            for err in exc.errors()
        ]
        body = ErrorResponse(
            code="validation_error",
            message="Request validation failed.",
            details=safe_errors,
        )
        return JSONResponse(status_code=422, content=body.model_dump())

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled exception type=%s", type(exc).__name__)
        body = ErrorResponse(
            code="internal_error",
            message="An unexpected error occurred.",
            details=None,
        )
        return JSONResponse(status_code=500, content=body.model_dump())
