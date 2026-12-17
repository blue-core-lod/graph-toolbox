"""Bounded RDF retrieval for the SPARQL application (graph-toolbox #54).

The browser loads resources into its local graph one at a time, through the
Toolbox, and this module fetches each one from Blue Core. It reads at most
``MAX_RDF_BYTES`` and passes the body on as bytes. The server never parses or
queries the RDF: that happens in the browser.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

import httpx
from bluecore_airflow_common.integration import errors
from bluecore_airflow_common.integration.errors import (
    BadUpstreamResponse,
    InputTooLarge,
)
from bluecore_client import BluecoreClient, formats

from bluecore_graph_toolbox.sparql.limits import MAX_RDF_BYTES, RDF_FORMATS
from bluecore_graph_toolbox.sparql.search import EntityKind

# The Toolbox's names for the formats the page can load. They match the keys
# of RDF_FORMATS in limits.py.
RdfFormat = Literal["turtle", "json-ld", "n-triples", "xml"]


@dataclass(frozen=True)
class RdfBody:
    """One resource's RDF, unparsed, as Blue Core sent it."""

    content: bytes
    media_type: str
    resource_uri: str


def fetch_rdf(
    client: BluecoreClient,
    public_url: str,
    kind: EntityKind,
    resource_id: uuid.UUID,
    fmt: RdfFormat,
    *,
    expand: bool = False,
    max_bytes: int = MAX_RDF_BYTES,
) -> RdfBody:
    """Fetch one resource's RDF from Blue Core, reading at most ``max_bytes``.

    Raises InputTooLarge (413) once the body goes over the limit, and
    BadUpstreamResponse (502) when Blue Core answers in a format other than
    the one asked for. An upstream error status or timeout is left to the
    shared error handler, which maps it the same way as for every other route.
    """
    media_type = formats.lookup(RDF_FORMATS[fmt]).media_type
    params = {"expand": "true"} if expand else None
    # bluecore-client has no streaming request, and its request() reads the
    # whole body before returning, so this uses the client's httpx.Client
    # directly. That client still carries the base URL, User-Agent and timeout.
    with client._http.stream(
        "GET",
        f"/{kind}/{resource_id}",
        params=params,
        headers={"Accept": media_type},
    ) as response:
        errors.raise_for_status(response)
        received = _media_type(response.headers.get("Content-Type", ""))
        if received != media_type:
            raise BadUpstreamResponse(
                f"Blue Core sent {received or 'no Content-Type'} "
                f"when asked for {media_type}",
                upstream_status=response.status_code,
            )
        content = _read_bounded(response, max_bytes)
    return RdfBody(content, media_type, f"{public_url}/{kind}/{resource_id}")


def _media_type(content_type: str) -> str:
    """``text/turtle; charset=utf-8`` → ``text/turtle``."""
    return content_type.split(";", 1)[0].strip().lower()


def _read_bounded(response: httpx.Response, max_bytes: int) -> bytes:
    """The body, or InputTooLarge as soon as it goes over ``max_bytes``."""
    declared = response.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise InputTooLarge(f"Blue Core declared {declared} bytes")
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise InputTooLarge(f"Blue Core sent more than {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)
