"""Tests for the SPARQL application's resource route (graph-toolbox #54).

``GET /sparql/resources/{kind}/{uuid}`` passes one resource's RDF from Blue
Core to the page. respx stands in for the Blue Core API, so the route uses the
real Blue Core client. ``test_sparql_retrieval.py`` covers the byte cap and
the upstream checks in detail; these tests cover what the route adds.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import ModuleType

import httpx
import pytest
import respx
from bluecore_airflow_common.integration.settings import get_settings
from conftest import SETTINGS
from fastapi.testclient import TestClient

from bluecore_graph_toolbox.sparql import limits

NO_RETRIES = SETTINGS.model_copy(update={"max_retries": 0})

INTERNAL_HOST = "internal.test"

WORK_UUID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
WORK_PATH = f"/sparql/resources/works/{WORK_UUID}"

TURTLE = b"<https://bcld.test/works/x> a <http://id.loc.gov/ontologies/bibframe/Work> ."

# Each Toolbox format, with the media type Blue Core sends for it.
MEDIA_TYPES = {
    "turtle": "text/turtle",
    "json-ld": "application/ld+json",
    "n-triples": "application/n-triples",
    "xml": "application/rdf+xml",
}


@pytest.fixture
def blue_core(plugin: ModuleType) -> Iterator[respx.MockRouter]:
    """The Blue Core API, with the Work answering in Turtle."""
    plugin.app.dependency_overrides[get_settings] = lambda: NO_RETRIES
    with respx.mock(base_url=SETTINGS.internal_url, assert_all_called=False) as mock:
        mock.get(f"/works/{WORK_UUID}", name="work").respond(
            content=TURTLE, headers={"Content-Type": "text/turtle"}
        )
        yield mock


def test_media_types_cover_every_format() -> None:
    assert set(MEDIA_TYPES) == set(limits.RDF_FORMATS)


# Sign-in
def test_resources_require_sign_in(client: TestClient) -> None:
    response = client.get(WORK_PATH)

    assert response.status_code == 401
    assert set(response.json()) == {"detail"}


# What it asks Blue Core
def test_turtle_is_the_default(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 200
    (call,) = blue_core["work"].calls
    assert call.request.headers["Accept"] == "text/turtle"
    assert "expand" not in call.request.url.params


def test_expand_passes_through(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    response = signed_in_client.get(WORK_PATH, params={"expand": "true"})

    assert response.status_code == 200
    (call,) = blue_core["work"].calls
    assert call.request.url.params["expand"] == "true"


@pytest.mark.parametrize("kind", limits.ENTITY_KINDS)
def test_each_kind_reaches_its_blue_core_path(
    signed_in_client: TestClient, blue_core: respx.MockRouter, kind: str
) -> None:
    route = blue_core.get(f"/{kind}/{WORK_UUID}").respond(
        content=TURTLE, headers={"Content-Type": "text/turtle"}
    )

    response = signed_in_client.get(f"/sparql/resources/{kind}/{WORK_UUID}")

    assert response.status_code == 200
    assert route.called
    uri = f"{SETTINGS.public_url}/{kind}/{WORK_UUID}"
    assert response.headers["X-Toolbox-Resource-Uri"] == uri


def test_an_uppercase_uuid_is_normalized(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    response = signed_in_client.get(f"/sparql/resources/works/{WORK_UUID.upper()}")

    assert response.status_code == 200
    assert blue_core["work"].called
    uri = f"{SETTINGS.public_url}/works/{WORK_UUID}"
    assert response.headers["X-Toolbox-Resource-Uri"] == uri


# What it sends the browser
@pytest.mark.parametrize(("fmt", "media_type"), MEDIA_TYPES.items())
def test_each_format_returns_the_body_and_headers(
    signed_in_client: TestClient,
    blue_core: respx.MockRouter,
    fmt: str,
    media_type: str,
) -> None:
    body = f"RDF as {fmt}".encode()
    blue_core["work"].respond(
        content=body, headers={"Content-Type": f"{media_type}; charset=utf-8"}
    )

    response = signed_in_client.get(WORK_PATH, params={"format": fmt})

    assert response.status_code == 200
    assert response.content == body
    (call,) = blue_core["work"].calls
    assert call.request.headers["Accept"] == media_type
    assert response.headers["Content-Type"].split(";")[0] == media_type
    assert response.headers["Content-Length"] == str(len(body))
    assert response.headers["X-Toolbox-Resource-Uri"] == (
        f"{SETTINGS.public_url}/works/{WORK_UUID}"
    )
    assert response.headers["Cache-Control"] == "private, no-store"


def test_upstream_headers_do_not_pass_through(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["work"].respond(
        content=TURTLE,
        headers={
            "Content-Type": "text/turtle",
            "Content-Location": f"{SETTINGS.internal_url}/works/{WORK_UUID}",
            "Link": f"<{SETTINGS.internal_url}/works/>; rel=collection",
        },
    )

    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 200
    assert "Content-Location" not in response.headers
    assert "Link" not in response.headers
    assert INTERNAL_HOST not in json.dumps(dict(response.headers))


def test_the_openapi_document_lists_every_media_type(plugin: ModuleType) -> None:
    paths = plugin.app.openapi()["paths"]
    content = paths["/sparql/resources/{kind}/{resource_id}"]["get"]["responses"][
        "200"
    ]["content"]

    assert set(content) == set(MEDIA_TYPES.values())


@pytest.mark.parametrize(
    "path",
    [
        "/sparql/resources/works/not-a-uuid",
        f"/sparql/resources/works/{WORK_UUID[:-1]}",
        f"/sparql/resources/works/{WORK_UUID}0",
        f"/sparql/resources/works/{WORK_UUID}/extra",
        f"/sparql/resources/agents/{WORK_UUID}",
        f"/sparql/resources/Works/{WORK_UUID}",
        f"/sparql/resources/{WORK_UUID}",
    ],
    ids=["text", "short", "long", "extra", "agents", "capital", "no kind"],
)
def test_a_url_naming_no_resource_is_404(
    signed_in_client: TestClient, blue_core: respx.MockRouter, path: str
) -> None:
    response = signed_in_client.get(path)

    assert response.status_code == 404
    assert not blue_core.calls


@pytest.mark.parametrize("fmt", ["ttl", "rdf", "Turtle", "html", ""])
def test_an_unknown_format_is_422(
    signed_in_client: TestClient, blue_core: respx.MockRouter, fmt: str
) -> None:
    response = signed_in_client.get(WORK_PATH, params={"format": fmt})

    assert response.status_code == 422
    assert not blue_core.calls


# When Blue Core refuses or fails
def test_an_upstream_404_is_404(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["work"].respond(404, json={"detail": "Work not found"})

    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_a_body_over_the_cap_is_413(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["work"].respond(
        content=b"x" * (limits.MAX_RDF_BYTES + 1),
        headers={"Content-Type": "text/turtle"},
    )

    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "input_too_large"


def test_the_wrong_format_is_502(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["work"].respond(
        text=f"<html>Error at {SETTINGS.internal_url}</html>",
        headers={"Content-Type": "text/html"},
    )

    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "bad_upstream_response"
    assert INTERNAL_HOST not in response.text


@pytest.mark.parametrize("status", [500, 503])
def test_an_upstream_error_returns_the_safe_body(
    signed_in_client: TestClient, blue_core: respx.MockRouter, status: int
) -> None:
    blue_core["work"].respond(
        status, text=f"Traceback from {SETTINGS.internal_url}/works"
    )

    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["upstream_status"] == status
    assert INTERNAL_HOST not in response.text
    assert "Traceback" not in response.text


def test_an_upstream_timeout_is_504(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["work"].side_effect = httpx.ReadTimeout("slow")

    response = signed_in_client.get(WORK_PATH)

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"


# Search's load_href
def test_every_load_href_from_search_reaches_this_route(
    signed_in_client: TestClient, blue_core: respx.MockRouter, root_path: str
) -> None:
    results = [
        {"type": kind, "uuid": WORK_UUID, "uri": f"{SETTINGS.public_url}/{kind}/x"}
        for kind in limits.ENTITY_KINDS
    ]
    blue_core.get("/search/").respond(json={"results": results, "total": 3})
    for kind in limits.ENTITY_KINDS:
        blue_core.get(f"/{kind}/{WORK_UUID}").respond(
            content=TURTLE, headers={"Content-Type": "text/turtle"}
        )

    found = signed_in_client.get("/sparql/search").json()["results"]

    assert [result["entity_type"] for result in found] == list(limits.ENTITY_KINDS)
    prefix = f"{root_path}/graph-toolbox"
    for result in found:
        href = result["load_href"]
        assert href.startswith(prefix)
        response = signed_in_client.get(href.removeprefix(prefix))
        assert response.status_code == 200, href
        assert response.headers["X-Toolbox-Resource-Uri"] == (
            f"{SETTINGS.public_url}/{result['entity_type']}/{WORK_UUID}"
        )
