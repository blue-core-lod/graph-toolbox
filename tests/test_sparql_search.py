"""Tests for the SPARQL application's search and config routes (graph-toolbox #54).

respx stands in for the Blue Core API, so the routes use the real Blue Core
client that ``deps.blue_core_api`` builds from the test settings.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import ModuleType
from typing import get_args

import httpx
import pytest
import respx
from bluecore_airflow_common.integration.settings import get_settings
from conftest import SETTINGS
from fastapi.testclient import TestClient

from bluecore_graph_toolbox.sparql import limits, search

# Retries are off, so a failing upstream fails at once instead of sleeping
# through common's backoff.
NO_RETRIES = SETTINGS.model_copy(update={"max_retries": 0})

INTERNAL_HOST = "internal.test"

WORK_UUID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"
HUB_UUID = "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d"


def work(**data: object) -> dict[str, object]:
    """A Work as Blue Core's search returns it, with ``data`` as its JSON-LD."""
    return {
        "id": 1,
        "type": "works",
        "uri": f"{SETTINGS.public_url}/works/{WORK_UUID}",
        "uuid": WORK_UUID,
        "data": {"@id": f"{SETTINGS.public_url}/works/{WORK_UUID}", **data},
        "created_at": "2026-12-01T00:00:00",
        "updated_at": "2026-12-01T00:00:00",
    }


def hub(**data: object) -> dict[str, object]:
    return {
        **work(**data),
        "id": 2,
        "type": "hubs",
        "uri": f"{SETTINGS.public_url}/hubs/{HUB_UUID}",
        "uuid": HUB_UUID,
    }


def envelope(results: list[object], total: int | None = None) -> dict[str, object]:
    """A search response. The links point at the internal host, as they can."""
    body: dict[str, object] = {
        "results": results,
        "links": {"first": "http://bc-api.internal.test/api/search/?offset=0"},
    }
    if total is not None:
        body["total"] = total
    return body


@pytest.fixture
def blue_core(plugin: ModuleType) -> Iterator[respx.MockRouter]:
    """The Blue Core API, with search returning nothing until a test says."""
    plugin.app.dependency_overrides[get_settings] = lambda: NO_RETRIES
    with respx.mock(base_url=SETTINGS.internal_url, assert_all_called=False) as mock:
        mock.get("/search/", name="search").respond(json=envelope([], total=0))
        yield mock


def search_calls(blue_core: respx.MockRouter) -> list[httpx.Request]:
    return [call.request for call in blue_core["search"].calls]


# GET /sparql/config


def test_config_sends_the_limits(signed_in_client: TestClient) -> None:
    response = signed_in_client.get("/sparql/config")

    assert response.status_code == 200
    assert response.json() == {
        "search_per_page": limits.SEARCH_PER_PAGE,
        "max_search_per_page": limits.MAX_SEARCH_PER_PAGE,
        "max_rdf_bytes": limits.MAX_RDF_BYTES,
        "max_graph_resources": limits.MAX_GRAPH_RESOURCES,
        "max_graph_triples": limits.MAX_GRAPH_TRIPLES,
        "query_timeout_seconds": limits.QUERY_TIMEOUT_SECONDS,
        "max_result_rows": limits.MAX_RESULT_ROWS,
        "bulk_update_suffixes": [".csv"],
        "max_bulk_update_bytes": limits.MAX_BULK_UPDATE_BYTES,
        "max_bulk_update_uris": limits.MAX_BULK_UPDATE_URIS,
        "rdf_formats": ["turtle", "json-ld", "n-triples"],
        "entity_kinds": ["works", "instances", "hubs"],
        "ai_search": False,
    }


def test_config_names_no_host(signed_in_client: TestClient) -> None:
    response = signed_in_client.get("/sparql/config")

    assert "http" not in response.text
    assert SETTINGS.public_url not in response.text


@pytest.mark.parametrize("path", ["/sparql", "/sparql/config", "/sparql/search"])
def test_routes_require_sign_in(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 401
    # Airflow refuses the request before the Toolbox's error handler runs.
    assert set(response.json()) == {"detail"}


def test_a_rejected_token_returns_reauth_required(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["search"].respond(401, json={"detail": "token expired"})

    response = signed_in_client.get("/sparql/search", params={"q": "x"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "reauth_required"


# GET /sparql/search: what it asks Blue Core


def test_search_asks_for_ten_from_the_start_by_default(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    response = signed_in_client.get("/sparql/search", params={"q": "emma"})

    assert response.status_code == 200
    (request,) = search_calls(blue_core)
    assert dict(request.url.params) == {
        "q": "emma",
        "type": "all",
        "limit": "10",
        "offset": "0",
    }
    body = response.json()
    assert (body["page"], body["per_page"]) == (1, 10)


@pytest.mark.parametrize(
    ("page", "per_page", "offset"),
    [(1, 10, 0), (2, 10, 10), (3, 20, 40), (5, 50, 200)],
)
def test_search_maps_the_page_to_an_offset(
    signed_in_client: TestClient,
    blue_core: respx.MockRouter,
    page: int,
    per_page: int,
    offset: int,
) -> None:
    signed_in_client.get(
        "/sparql/search", params={"q": "x", "page": page, "per_page": per_page}
    )

    (request,) = search_calls(blue_core)
    assert request.url.params["limit"] == str(per_page)
    assert request.url.params["offset"] == str(offset)


@pytest.mark.parametrize("type_", ["all", "works", "instances", "hubs"])
def test_search_passes_the_type_through(
    signed_in_client: TestClient, blue_core: respx.MockRouter, type_: str
) -> None:
    response = signed_in_client.get("/sparql/search", params={"type": type_})

    assert response.json()["type"] == type_
    (request,) = search_calls(blue_core)
    assert request.url.params["type"] == type_


def test_search_without_a_query_asks_for_everything(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    response = signed_in_client.get("/sparql/search")

    assert response.json()["query"] == ""
    (request,) = search_calls(blue_core)
    assert request.url.params["q"] == ""


@pytest.mark.parametrize(
    "params",
    [
        {"per_page": limits.MAX_SEARCH_PER_PAGE + 1},
        {"per_page": 0},
        {"page": 0},
        {"page": -1},
        {"type": "profiles"},
        {"type": "ALL"},
    ],
    ids=["per_page over the cap", "per_page 0", "page 0", "page -1", "type", "case"],
)
def test_search_refuses_bad_parameters(
    signed_in_client: TestClient, blue_core: respx.MockRouter, params: dict
) -> None:
    response = signed_in_client.get("/sparql/search", params=params)

    assert response.status_code == 422
    assert search_calls(blue_core) == []


def test_search_allows_the_cap(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    response = signed_in_client.get(
        "/sparql/search", params={"per_page": limits.MAX_SEARCH_PER_PAGE}
    )

    assert response.status_code == 200
    (request,) = search_calls(blue_core)
    assert request.url.params["limit"] == str(limits.MAX_SEARCH_PER_PAGE)


# GET /sparql/search: what it sends the browser


def test_search_returns_results_with_links(
    signed_in_client: TestClient, blue_core: respx.MockRouter, root_path: str
) -> None:
    blue_core["search"].respond(
        json=envelope([work(title={"@type": "Title", "mainTitle": "Le mal joli"})], 1)
    )

    response = signed_in_client.get("/sparql/search", params={"q": "mal joli"})

    assert response.status_code == 200
    body = response.json()
    assert body["results"] == [
        {
            "title": "Le mal joli",
            "uri": f"{SETTINGS.public_url}/works/{WORK_UUID}",
            "entity_type": "works",
            "uuid": WORK_UUID,
            "load_href": f"{root_path}/graph-toolbox/sparql/resources/works/{WORK_UUID}",
            "view_href": f"{SETTINGS.public_url}/works/{WORK_UUID}",
        }
    ]
    assert body["scope"] == search.SCOPE
    assert "local graph" in body["scope"]


@pytest.mark.parametrize(
    ("total", "per_page", "pages"),
    [(0, 10, 0), (1, 10, 1), (10, 10, 1), (11, 10, 2), (25, 10, 3), (101, 50, 3)],
)
def test_search_counts_the_pages(
    signed_in_client: TestClient,
    blue_core: respx.MockRouter,
    total: int,
    per_page: int,
    pages: int,
) -> None:
    blue_core["search"].respond(json=envelope([], total))

    body = signed_in_client.get("/sparql/search", params={"per_page": per_page}).json()

    assert (body["total"], body["pages"]) == (total, pages)


def test_search_without_a_total_has_no_page_count(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["search"].respond(json=envelope([work()]))

    body = signed_in_client.get("/sparql/search").json()

    assert body["total"] is None
    assert body["pages"] is None
    assert len(body["results"]) == 1


def test_search_leaves_out_results_the_page_could_not_load(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    bad_uuid = {**work(), "uuid": "../../api/admin"}
    no_uuid = {**work(), "uuid": None}
    profile = {**work(), "type": "profiles"}
    blue_core["search"].respond(
        json=envelope(["not a record", bad_uuid, no_uuid, profile, hub()], 5)
    )

    body = signed_in_client.get("/sparql/search").json()

    assert [result["uuid"] for result in body["results"]] == [HUB_UUID]
    # The total is still Blue Core's own count.
    assert body["total"] == 5


def test_search_builds_links_from_the_uuid_not_the_upstream_uri(
    signed_in_client: TestClient, blue_core: respx.MockRouter, root_path: str
) -> None:
    # No title, so the title falls back to the URI as well.
    record = {**work(), "uri": "http://bc-api.internal.test/works/elsewhere"}
    blue_core["search"].respond(json=envelope([record], 1))

    response = signed_in_client.get("/sparql/search")

    (result,) = response.json()["results"]
    public_page = f"{SETTINGS.public_url}/works/{WORK_UUID}"
    assert result["load_href"] == (
        f"{root_path}/graph-toolbox/sparql/resources/works/{WORK_UUID}"
    )
    assert result["view_href"] == public_page
    assert result["uri"] == public_page
    assert result["title"] == public_page
    assert INTERNAL_HOST not in response.text


@pytest.mark.parametrize(
    "uri",
    [
        None,
        "",
        7,
        "http://bc-api.internal.test/works/elsewhere",
        "https://bcld.test.evil/works/x",
        "https://bcld.test",
        "/works/x",
        "http://bcld.test/works/x",
    ],
    ids=[
        "missing",
        "empty",
        "not a string",
        "internal host",
        "look-alike host",
        "bare public URL",
        "relative",
        "other scheme",
    ],
)
def test_search_replaces_a_uri_off_the_public_host(
    signed_in_client: TestClient, blue_core: respx.MockRouter, uri: object
) -> None:
    blue_core["search"].respond(json=envelope([{**work(), "uri": uri}], 1))

    (result,) = signed_in_client.get("/sparql/search").json()["results"]

    assert result["uri"] == f"{SETTINGS.public_url}/works/{WORK_UUID}"


def test_search_keeps_a_public_uri(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    # Blue Core mints the URI, so the Toolbox passes it on as it is.
    uri = f"{SETTINGS.public_url}/works/{WORK_UUID}#work"
    blue_core["search"].respond(json=envelope([{**work(), "uri": uri}], 1))

    (result,) = signed_in_client.get("/sparql/search").json()["results"]

    assert result["uri"] == uri


def test_search_sends_no_internal_url(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["search"].respond(json=envelope([work(), hub()], 2))

    response = signed_in_client.get("/sparql/search")

    assert response.status_code == 200
    assert INTERNAL_HOST not in response.text
    assert INTERNAL_HOST not in json.dumps(dict(response.headers))


# GET /sparql/search: when Blue Core fails


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_an_upstream_error_returns_the_safe_body(
    signed_in_client: TestClient, blue_core: respx.MockRouter, status: int
) -> None:
    blue_core["search"].respond(
        status, text="Traceback from http://bc-api.internal.test/api"
    )

    response = signed_in_client.get("/sparql/search", params={"q": "x"})

    assert response.status_code in (502, 503, 504)
    error = response.json()["error"]
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert error["upstream_status"] == status
    assert INTERNAL_HOST not in response.text
    assert "Traceback" not in response.text


@pytest.mark.parametrize(
    "body",
    [
        {"text": "<html>Bad Gateway from bc-api.internal.test</html>"},
        {"json": ["not", "the", "envelope"]},
        {"json": "results"},
        {"json": {"results": 7}},
        {"json": {"results": [], "total": "many"}},
        {"json": {"results": [], "total": True}},
        {"json": {"results": [], "total": 2.5}},
    ],
    ids=["html", "list", "string", "results not a list", "total text", "bool", "float"],
)
def test_an_unreadable_upstream_body_returns_the_safe_body(
    signed_in_client: TestClient, blue_core: respx.MockRouter, body: dict
) -> None:
    blue_core["search"].respond(200, **body)

    response = signed_in_client.get("/sparql/search", params={"q": "x"})

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["code"] == "bad_upstream_response"
    assert error["request_id"] == response.headers["X-Request-ID"]
    assert INTERNAL_HOST not in response.text


def test_an_upstream_timeout_returns_504(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["search"].side_effect = httpx.ReadTimeout("slow")

    response = signed_in_client.get("/sparql/search", params={"q": "x"})

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "upstream_timeout"
    assert INTERNAL_HOST not in response.text


def test_an_unreachable_upstream_returns_the_safe_body(
    signed_in_client: TestClient, blue_core: respx.MockRouter
) -> None:
    blue_core["search"].side_effect = httpx.ConnectError(
        "no route to http://bc-api.internal.test"
    )

    response = signed_in_client.get("/sparql/search", params={"q": "x"})

    assert response.status_code == 502
    assert INTERNAL_HOST not in response.text


# Titles


@pytest.mark.parametrize(
    ("data", "title"),
    [
        ({"title": {"@type": "Title", "mainTitle": "Emma"}}, "Emma"),
        ({"title": [{"@type": ["Title"], "mainTitle": ["Emma"]}]}, "Emma"),
        ({"title": {"mainTitle": {"@value": "Emma", "@language": "en"}}}, "Emma"),
        ({"title": {"mainTitle": "  Emma  "}}, "Emma"),
        ({"title": "Emma"}, "Emma"),
        (
            {
                "title": [
                    {"@type": "VariantTitle", "mainTitle": "Variant"},
                    {"@type": "Title", "mainTitle": "Proper"},
                ]
            },
            "Proper",
        ),
        ({"title": {"@type": "VariantTitle", "mainTitle": "Variant"}}, "Variant"),
        (
            {"title": [{"mainTitle": "Emma"}, {"mainTitle": "エマ"}]},
            "Emma, エマ",
        ),
        ({"title": [{"mainTitle": "Emma"}, {"mainTitle": "Emma"}]}, "Emma"),
        ({"title": {"mainTitle": ""}, "bflc:aap": "Austen. Emma"}, "Austen. Emma"),
        (
            {"bflc:aap": "Austen, Jane, 1775-1817. Emma"},
            "Austen, Jane, 1775-1817. Emma",
        ),
        ({"rdfs:label": {"@value": "Emma", "@language": "en"}}, "Emma"),
        ({"mads:authoritativeLabel": "Emma"}, "Emma"),
        ({"bflc:aap": "AAP", "rdfs:label": "Label"}, "AAP"),
        ({}, "URI"),
        ({"title": [{}, None, 7]}, "URI"),
    ],
)
def test_title_of(data: dict, title: str) -> None:
    assert search.title_of(data, "URI") == title


@pytest.mark.parametrize("data", [None, "Emma", ["Emma"]])
def test_title_of_without_a_json_ld_object_is_the_uri(data: object) -> None:
    assert search.title_of(data, "URI") == "URI"


# Agreement between modules


def test_entity_kinds_match_the_result_type() -> None:
    assert get_args(search.EntityKind) == limits.ENTITY_KINDS


def test_search_types_are_all_and_the_entity_kinds() -> None:
    assert get_args(search.SearchType) == ("all", *limits.ENTITY_KINDS)
