"""Keyword search of Blue Core for the SPARQL application (graph-toolbox #54).

Search runs on the server, against the deployment's Blue Core API. SPARQL
never does: the page loads the resources it wants into a local graph in the
browser and queries that. A search result therefore carries links, not RDF.
Both links are the resource's public Blue Core URI: the page fetches
``load_href`` itself with an RDF ``Accept`` header, and ``view_href`` opens
the HTML page. RDF never passes through the Toolbox.
"""

from __future__ import annotations

import math
import uuid
from typing import Any, Literal

from bluecore_airflow_common.integration.errors import BadUpstreamResponse
from bluecore_client import BluecoreClient
from pydantic import BaseModel

EntityKind = Literal["works", "instances", "hubs"]
SearchType = Literal["all", "works", "instances", "hubs"]

SCOPE = (
    "Keyword search of this deployment's Blue Core. Results aren't in the "
    "local graph until you load them, and SPARQL queries only the local graph."
)

# Blue Core stores each resource's JSON-LD compacted with BIBFRAME as the
# @vocab, so BIBFRAME terms are bare ("title", "mainTitle") and other
# vocabularies carry a prefix. These are tried in order after the titles.
LABEL_KEYS = ("bflc:aap", "rdfs:label", "mads:authoritativeLabel")


class SearchResult(BaseModel):
    title: str
    uri: str
    entity_type: EntityKind
    uuid: str
    load_href: str
    view_href: str


class SearchPage(BaseModel):
    query: str
    type: SearchType
    page: int
    per_page: int
    # Blue Core's own total, or None when the API doesn't send one.
    total: int | None
    pages: int | None
    results: list[SearchResult]
    scope: str = SCOPE


def search_page(
    client: BluecoreClient,
    public_url: str,
    *,
    query: str,
    type: SearchType,
    page: int,
    per_page: int,
) -> SearchPage:
    """One page of Blue Core search results, ready to send to the browser."""
    try:
        found = client.search(
            query, type=type, limit=per_page, offset=(page - 1) * per_page
        ).first()
    except (ValueError, TypeError, AttributeError) as exc:
        # The body wasn't JSON (ValueError), or wasn't the search envelope:
        # bluecore-client's read_page calls .get() on it and list() on its
        # results, so the wrong shape fails with AttributeError or TypeError.
        raise BadUpstreamResponse("Blue Core search sent an unreadable body") from exc
    if found.total is not None and (
        not isinstance(found.total, int) or isinstance(found.total, bool)
    ):
        raise BadUpstreamResponse(f"Blue Core search sent total={found.total!r}")
    results = [
        result
        for item in found.items
        if (result := search_result(item, public_url)) is not None
    ]
    pages = None if found.total is None else math.ceil(found.total / per_page)
    return SearchPage(
        query=query,
        type=type,
        page=page,
        per_page=per_page,
        total=found.total,
        pages=pages,
        results=results,
    )


def search_result(item: Any, public_url: str) -> SearchResult | None:
    """A browser-ready result, or None for an item the page couldn't load.

    Only a ``uri`` under the public Blue Core URL is passed on. Any other
    value is replaced with the resource's public page, so a host the browser
    shouldn't see never reaches it, not even as the fallback title.
    """
    if not isinstance(item, dict):
        return None
    kind = item.get("type")
    if kind not in ("works", "instances", "hubs"):
        return None
    try:
        resource_id = str(uuid.UUID(str(item.get("uuid"))))
    except ValueError:
        return None
    public_page = f"{public_url}/{kind}/{resource_id}"
    uri = item.get("uri")
    if not (isinstance(uri, str) and uri.startswith(f"{public_url}/")):
        uri = public_page
    return SearchResult(
        title=title_of(item.get("data"), uri),
        uri=uri,
        entity_type=kind,
        uuid=resource_id,
        load_href=load_href(public_url, kind, resource_id),
        view_href=public_page,
    )


def load_href(public_url: str, kind: EntityKind, resource_id: str) -> str:
    """Where the browser fetches a resource's RDF: its public Blue Core URI.

    Blue Core GETs are public and negotiate the RDF format from ``Accept``,
    so the page fetches this directly. It's built from the deployment's
    public URL and the checked UUID, never from upstream data.
    """
    return f"{public_url}/{kind}/{resource_id}"


def title_of(data: Any, uri: str) -> str:
    """A display title from the resource's JSON-LD, falling back to its URI.

    The main titles first, then variant titles, then the labels in
    ``LABEL_KEYS``. Each group is joined with ", " so a resource with
    parallel titles shows them all.
    """
    if not isinstance(data, dict):
        return uri
    titles = _as_list(data.get("title"))
    proper = [title for title in titles if not _is_variant(title)]
    variants = [title for title in titles if _is_variant(title)]
    groups = [[_text(_main_title(title)) for title in proper]]
    groups.append([_text(_main_title(title)) for title in variants])
    groups.extend(
        [_text(label) for label in _as_list(data.get(key))] for key in LABEL_KEYS
    )
    for group in groups:
        text = ", ".join(dict.fromkeys(filter(None, group)))
        if text:
            return text
    return uri


def _as_list(value: Any) -> list[Any]:
    """JSON-LD compaction drops a one-item list to the item itself."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _is_variant(title: Any) -> bool:
    return isinstance(title, dict) and "VariantTitle" in _as_list(title.get("@type"))


def _main_title(title: Any) -> Any:
    return title.get("mainTitle") if isinstance(title, dict) else title


def _text(value: Any) -> str:
    """The first text in a plain string, a ``{"@value": ...}`` or a list of those."""
    for each in _as_list(value):
        if isinstance(each, dict):
            each = each.get("@value")
        if isinstance(each, str) and each.strip():
            return each.strip()
    return ""
