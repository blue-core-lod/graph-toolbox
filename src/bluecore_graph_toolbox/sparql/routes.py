"""Routes for the Toolbox SPARQL application (graph-toolbox #54).

Relative to ``/sparql``:

- ``GET /sparql``: says the application is mounted, until the page replaces it
- ``GET /sparql/config``: the limits, RDF formats and resource kinds the page uses
- ``GET /sparql/search``: one page of Blue Core keyword search results
- ``GET /sparql/resources/{kind}/{uuid}``: one resource's RDF, for the local graph

SPARQL runs only in the browser, against a local graph of the resources the
user loads. No route here accepts a SPARQL query or reads the whole dataset.

AI-assisted search is left out. Blue Core has per-resource embeddings but no
semantic search endpoint, so ``/sparql/config`` sends ``ai_search: false``.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from bluecore_client import formats
from fastapi import APIRouter, Query, Response
from pydantic import BaseModel
from starlette.convertors import Convertor, register_url_convertor

from bluecore_graph_toolbox import deps
from bluecore_graph_toolbox.responses import error_responses
from bluecore_graph_toolbox.sparql import limits
from bluecore_graph_toolbox.sparql.retrieval import RdfFormat, fetch_rdf
from bluecore_graph_toolbox.sparql.search import (
    EntityKind,
    SearchPage,
    SearchType,
    search_page,
)

router = APIRouter(
    prefix="/sparql",
    tags=["sparql"],
    responses=error_responses(502, 504),
)


class EntityKindConvertor(Convertor[str]):
    """Matches only the kinds the page can load, so any other kind is a 404.

    Annotating the parameter as ``EntityKind`` alone would match the URL and
    then refuse it with a 422. A URL that names no resource is a 404.
    """

    regex = "|".join(limits.ENTITY_KINDS)

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


register_url_convertor("entity_kind", EntityKindConvertor())


# The media type of each format, so the OpenAPI document lists them all.
RDF_CONTENT: dict[str, dict[str, object]] = {
    formats.lookup(key).media_type: {} for key in limits.RDF_FORMATS.values()
}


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


@router.get(
    "/resources/{kind:entity_kind}/{resource_id:uuid}",
    response_class=Response,
    responses={**error_responses(404, 413), 200: {"content": RDF_CONTENT}},
)
def resource(
    client: deps.BlueCore,
    settings: deps.Settings,
    kind: EntityKind,
    resource_id: uuid.UUID,
    format: RdfFormat = "turtle",
    expand: bool = False,
) -> Response:
    """One resource's RDF, for the page to add to its local graph.

    The body is Blue Core's, unparsed, at most ``MAX_RDF_BYTES`` (413 past
    that). ``X-Toolbox-Resource-Uri`` is the resource's public URI, so the page
    can record what its graph holds without parsing the body. The page loads
    one resource per request, so this route never serves the whole dataset.
    """
    body = fetch_rdf(
        client, settings.public_url, kind, resource_id, format, expand=expand
    )
    return Response(
        body.content,
        media_type=body.media_type,
        headers={
            "X-Toolbox-Resource-Uri": body.resource_uri,
            "Cache-Control": "private, no-store",
        },
    )
