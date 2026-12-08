"""Routes for the Toolbox SPARQL application (graph-toolbox #54).

Relative to ``/sparql``:

- ``GET /sparql``: says the application is mounted, until the page replaces it
- ``GET /sparql/config``: the limits, RDF formats and resource kinds the page uses
- ``GET /sparql/search``: one page of Blue Core keyword search results

SPARQL runs only in the browser, against a local graph of the resources the
user loads. No route here accepts a SPARQL query or reads the whole dataset.

AI-assisted search is left out. Blue Core has per-resource embeddings but no
semantic search endpoint, so ``/sparql/config`` sends ``ai_search: false``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from bluecore_graph_toolbox import deps
from bluecore_graph_toolbox.marc_bibframe_operations.routes import Error
from bluecore_graph_toolbox.sparql import limits
from bluecore_graph_toolbox.sparql.search import SearchPage, SearchType, search_page

router = APIRouter(
    prefix="/sparql",
    tags=["sparql"],
    responses={status: {"model": Error} for status in (401, 502, 504)},
)


class SparqlConfig(BaseModel):
    """Everything ``/sparql/config`` sends to the page.

    Like ``/api/config``, only declared fields reach the browser. Nothing here
    depends on the deployment, so there are no URLs and no environment.
    """

    search_per_page: int
    max_search_per_page: int
    max_rdf_bytes: int
    max_graph_resources: int
    max_graph_triples: int
    query_timeout_seconds: int
    max_result_rows: int
    bulk_update_suffixes: list[str]
    max_bulk_update_bytes: int
    max_bulk_update_uris: int
    rdf_formats: list[str]
    entity_kinds: list[str]
    ai_search: bool


@router.get("")
def index() -> dict[str, str | bool]:
    """Say that the application is mounted but the page isn't built yet."""
    return {
        "application": "sparql",
        "implemented": False,
        "issue": "https://github.com/blue-core-lod/graph-toolbox/issues/54",
    }


@router.get("/config")
def config() -> SparqlConfig:
    """The limits the page enforces and the choices it offers."""
    return SparqlConfig(
        search_per_page=limits.SEARCH_PER_PAGE,
        max_search_per_page=limits.MAX_SEARCH_PER_PAGE,
        max_rdf_bytes=limits.MAX_RDF_BYTES,
        max_graph_resources=limits.MAX_GRAPH_RESOURCES,
        max_graph_triples=limits.MAX_GRAPH_TRIPLES,
        query_timeout_seconds=limits.QUERY_TIMEOUT_SECONDS,
        max_result_rows=limits.MAX_RESULT_ROWS,
        bulk_update_suffixes=sorted(limits.BULK_UPDATE_SUFFIXES),
        max_bulk_update_bytes=limits.MAX_BULK_UPDATE_BYTES,
        max_bulk_update_uris=limits.MAX_BULK_UPDATE_URIS,
        rdf_formats=list(limits.RDF_FORMATS),
        entity_kinds=list(limits.ENTITY_KINDS),
        ai_search=False,
    )


@router.get("/search")
def search(
    client: deps.BlueCore,
    settings: deps.Settings,
    q: str = "",
    type: SearchType = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[
        int, Query(ge=1, le=limits.MAX_SEARCH_PER_PAGE)
    ] = limits.SEARCH_PER_PAGE,
) -> SearchPage:
    """One page of Blue Core keyword search results.

    ``page`` starts at 1 and maps to the API's ``offset = (page - 1) *
    per_page``. Pages stay the same between requests as long as Blue Core's
    ordering does: it sorts by relevance and breaks ties by record ID.
    ``total`` is Blue Core's own count, and ``total`` and ``pages`` are null
    when the API doesn't send one. An empty ``q`` matches every resource of
    the chosen type.
    """
    return search_page(
        client,
        settings.public_url,
        query=q,
        type=type,
        page=page,
        per_page=per_page,
    )
