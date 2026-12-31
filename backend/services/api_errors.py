# SPDX-License-Identifier: AGPL-3.0-only
# services/api_errors.py
"""
Stable, machine-readable API errors.

Every refusal the free service defines is an ApiError: the HTTP status, a stable `error`
code (also in the X-PViz-Error header), a human `detail`, optional `retry_after` seconds
(also the Retry-After header) and optional extra fields. Body:

    {"detail": "...", "error": "quota_exhausted", "retry_after": 3600, "resets_at": "..."}

Codes are listed in validation/P4b/API_CONTRACT.md. Request validation errors keep the
framework's 422 body ({"detail": [ ...pydantic errors... ]}) and add "error":
"validation_failed".
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(HTTPException):
    def __init__(self, status_code: int, code: str, message: str, *, retry_after: Optional[int] = None,
                 extra: Optional[Mapping[str, Any]] = None, headers: Optional[Mapping[str, str]] = None):
        headers = {"X-PViz-Error": code, **(headers or {})}
        if retry_after is not None:
            headers["Retry-After"] = str(max(int(retry_after), 0))
        super().__init__(status_code=status_code, detail=message, headers=headers)
        self.code = code
        self.retry_after = retry_after
        self.extra = dict(extra or {})

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"detail": self.detail, "error": self.code}
        if self.retry_after is not None:
            out["retry_after"] = max(int(self.retry_after), 0)
        out.update(self.extra)
        return out


async def _handle(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=exc.body(), headers=exc.headers)


_SECRET_FIELDS = frozenset({"github_token"})


def _scrub(errors: list[dict]) -> list[dict]:
    """pydantic echoes the offending `input` (and sometimes `ctx`) in each error. For a credential field
    that would send the credential back in the response body, so those keys are dropped."""
    return [{k: v for k, v in e.items()
             if not (k in ("input", "ctx") and _SECRET_FIELDS.intersection(map(str, e.get("loc", ()))))}
            for e in errors]


async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422,
                        content={"detail": jsonable_encoder(_scrub(exc.errors())), "error": "validation_failed"},
                        headers={"X-PViz-Error": "validation_failed"})


def install(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _handle)
    app.add_exception_handler(RequestValidationError, _handle_validation)


# Common errors -------------------------------------------------------------------------

def not_found(what: str = "Resource") -> ApiError:
    """404 for a missing resource and for another user's resource alike (no existence leak)."""
    return ApiError(404, "not_found", f"{what} not found.")
