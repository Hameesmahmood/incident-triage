import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import DataError
from starlette.exceptions import HTTPException

log = logging.getLogger("triage")


class ApiError(Exception):
    def __init__(self, status: int, type: str, message: str, headers: dict[str, str] | None = None):
        self.status, self.type, self.message, self.headers = status, type, message, headers


def not_found(what: str) -> ApiError:
    return ApiError(404, "not_found", f"{what} not found")


def _body(type: str, message: str, **extra) -> dict:
    return {"error": {"type": type, "message": message, **extra}}


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError):
        return JSONResponse(_body(e.type, e.message), status_code=e.status, headers=e.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError):
        fields = [
            {"field": ".".join(str(p) for p in err["loc"][1:]), "message": err["msg"]} for err in e.errors()
        ]
        return JSONResponse(
            _body("invalid_request", "The request is invalid", fields=fields), status_code=400
        )

    @app.exception_handler(DataError)
    async def unstorable(_: Request, e: DataError):
        # A value that passed validation but Postgres can't hold, such as text with a NUL in it. Logged,
        # because a mistake in our own SQL would end up here too.
        log.warning("Postgres refused a value", exc_info=e)
        return JSONResponse(_body("invalid_request", "The request holds an invalid value"), status_code=400)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, e: HTTPException):
        type = {404: "not_found", 405: "method_not_allowed", 413: "too_large"}.get(e.status_code, "error")
        return JSONResponse(_body(type, str(e.detail)), status_code=e.status_code)
