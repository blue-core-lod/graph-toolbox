"""The error bodies the Toolbox's routes send, declared for the OpenAPI document.

The routes never build these models. bluecore-airflow-common's error handler
writes the ``Error`` body, and Airflow writes the 401 when nobody is signed
in. They're declared here so ``docs/openapi.json`` shows clients what each
status sends.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

UNAUTHORIZED = (
    "Not signed in to Airflow (`detail`), or signed in but the session has "
    "expired upstream (`error.code` is `reauth_required`)"
)


class ErrorDetail(BaseModel):
    code: str
    message: str
    upstream_status: int | None
    request_id: str


class Error(BaseModel):
    """The body install_error_handler returns for every refused request."""

    error: ErrorDetail


class NotAuthenticated(BaseModel):
    """What Airflow sends when the request has no valid sign-in.

    Airflow's auth dependency refuses the request before the route runs, and
    before the Toolbox's error handler could, so this is FastAPI's own body.
    """

    detail: str


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """A router's ``responses``: 401 in both of its shapes, the rest as ``Error``.

    A 401 comes either from Airflow, when nobody is signed in, or from the
    error handler, as ``reauth_required``, when an upstream service rejects
    the signed-in user's token.
    """
    responses: dict[int | str, dict[str, Any]] = {
        status: {"model": Error} for status in statuses
    }
    responses[401] = {"model": NotAuthenticated | Error, "description": UNAUTHORIZED}
    return responses
