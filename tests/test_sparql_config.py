"""Tests for the SPARQL application's config route (graph-toolbox #54)."""

from __future__ import annotations

import pytest
from conftest import SETTINGS
from fastapi.testclient import TestClient

from bluecore_graph_toolbox.sparql import limits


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
        "rdf_formats": ["turtle", "json-ld", "n-triples", "xml"],
        "entity_kinds": ["works", "instances", "hubs"],
        "ai_search": False,
    }


def test_config_names_no_host(signed_in_client: TestClient) -> None:
    response = signed_in_client.get("/sparql/config")

    assert "http" not in response.text
    assert SETTINGS.public_url not in response.text


@pytest.mark.parametrize("path", ["/sparql", "/sparql/config"])
def test_routes_require_sign_in(client: TestClient, path: str) -> None:
    response = client.get(path)

    assert response.status_code == 401
    # Airflow refuses the request before the Toolbox's error handler runs.
    assert set(response.json()) == {"detail"}
