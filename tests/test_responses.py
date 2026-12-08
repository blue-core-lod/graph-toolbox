"""Tests that the OpenAPI document describes the error bodies the routes send.

A 401 has two shapes: Airflow's ``{"detail": ...}`` when nobody is signed in,
and common's ``Error`` body, as ``reauth_required``, when an upstream service
rejects the signed-in user's token. Every other error status is ``Error``.
"""

from __future__ import annotations

import json
import pathlib
from types import ModuleType

import pytest
from airflow_client.client.exceptions import ApiException
from conftest import FakeDagRuns
from fastapi.testclient import TestClient

from bluecore_graph_toolbox.responses import error_responses

ERROR = {"$ref": "#/components/schemas/Error"}
BOTH_401_BODIES = [
    {"$ref": "#/components/schemas/NotAuthenticated"},
    ERROR,
]

DOCUMENT = pathlib.Path(__file__).parent.parent / "docs" / "openapi.json"

# The prefixes whose routers declare their error responses.
ROUTERS = ("/marc-bibframe-operations", "/sparql")


def _operations(document: dict) -> list[tuple[str, str, dict]]:
    return [
        (path, method, operation)
        for path, item in document["paths"].items()
        if path.startswith(ROUTERS)
        for method, operation in item.items()
    ]


def _schema(response: dict) -> dict:
    return response["content"]["application/json"]["schema"]


def test_every_router_operation_documents_both_401_bodies(plugin: ModuleType) -> None:
    operations = _operations(plugin.app.openapi())

    assert operations
    for path, method, operation in operations:
        schema = _schema(operation["responses"]["401"])
        assert schema["anyOf"] == BOTH_401_BODIES, (method, path)


def test_other_error_statuses_are_documented_as_error(plugin: ModuleType) -> None:
    for path, method, operation in _operations(plugin.app.openapi()):
        for status, response in operation["responses"].items():
            if status.startswith(("4", "5")) and status not in ("401", "422"):
                assert _schema(response) == ERROR, (method, path, status)


def test_the_401_description_names_both_causes() -> None:
    description = error_responses()[401]["description"]

    assert "Not signed in" in description
    assert "reauth_required" in description


def test_error_responses_keeps_the_statuses_it_is_given() -> None:
    assert sorted(error_responses(404, 502)) == [401, 404, 502]


def test_the_document_declares_airflows_body(plugin: ModuleType) -> None:
    schemas = plugin.app.openapi()["components"]["schemas"]

    assert set(schemas["NotAuthenticated"]["properties"]) == {"detail"}
    assert set(schemas["Error"]["properties"]) == {"error"}


# What the MARC routes really send, checked against the two documented bodies


def test_marc_without_sign_in_sends_airflows_body(client: TestClient) -> None:
    response = client.get("/marc-bibframe-operations/jobs")

    assert response.status_code == 401
    assert set(response.json()) == {"detail"}


def test_marc_with_a_rejected_token_sends_reauth_required(
    signed_in_client: TestClient, dag_runs: FakeDagRuns
) -> None:
    dag_runs.error = ApiException(status=401, reason="Unauthorized")

    response = signed_in_client.get("/marc-bibframe-operations/jobs")

    assert response.status_code == 401
    error = response.json()["error"]
    assert error["code"] == "reauth_required"
    assert error["request_id"] == response.headers["X-Request-ID"]


@pytest.mark.parametrize(
    "path", ["/marc-bibframe-operations/jobs", "/sparql/config", "/sparql/search"]
)
def test_the_published_document_has_both_401_bodies(path: str) -> None:
    document = json.loads(DOCUMENT.read_text())

    schema = _schema(document["paths"][path]["get"]["responses"]["401"])
    assert schema["anyOf"] == BOTH_401_BODIES
