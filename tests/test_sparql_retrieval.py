"""Tests for bounded RDF retrieval (graph-toolbox #54, PR 2a).

``fetch_rdf`` is tested on its own, with respx standing in for Blue Core and
the same client ``deps.blue_core_api`` builds. PR 2b tests the route.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterator
from typing import get_args

import httpx
import pytest
import respx
from bluecore_airflow_common.integration import blue_core, errors
from bluecore_client import BluecoreClient
from conftest import SETTINGS

from bluecore_graph_toolbox import deps
from bluecore_graph_toolbox.sparql import limits, retrieval

# Retries are off, so a failing upstream fails at once.
NO_RETRIES = SETTINGS.model_copy(update={"max_retries": 0})

INTERNAL_HOST = "internal.test"
WORK_ID = uuid.UUID("3fa85f64-5717-4562-b3fc-2c963f66afa6")
WORK_URI = f"{SETTINGS.public_url}/works/{WORK_ID}"

# For each format the page can load: the media type Blue Core answers with,
# and a one-triple body in that serialization.
BODIES = {
    "turtle": (
        "text/turtle",
        f"<{WORK_URI}> a <http://id.loc.gov/ontologies/bibframe/Work> .\n",
    ),
    "json-ld": (
        "application/ld+json",
        json.dumps(
            {"@id": WORK_URI, "@type": "http://id.loc.gov/ontologies/bibframe/Work"}
        ),
    ),
    "n-triples": (
        "application/n-triples",
        (
            f"<{WORK_URI}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> "
            "<http://id.loc.gov/ontologies/bibframe/Work> .\n"
        ),
    ),
    "xml": (
        "application/rdf+xml",
        (
            '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            f'<rdf:Description rdf:about="{WORK_URI}"/></rdf:RDF>'
        ),
    ),
}


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """The Blue Core API. Each test sets the response it needs."""
    with respx.mock(base_url=SETTINGS.internal_url) as mock:
        yield mock


@pytest.fixture
def bluecore() -> Iterator[BluecoreClient]:
    with blue_core.make_client(NO_RETRIES, user_agent=deps.USER_AGENT) as client:
        yield client


def fetch(bluecore: BluecoreClient, fmt: str = "turtle", **kwargs) -> retrieval.RdfBody:
    return retrieval.fetch_rdf(
        bluecore, SETTINGS.public_url, "works", WORK_ID, fmt, **kwargs
    )


def counted(sizes: list[int], pulled: list[int]) -> Iterator[bytes]:
    """A streamed body in chunks of ``sizes``, noting each chunk as it's read."""
    for size in sizes:
        pulled.append(size)
        yield b"x" * size


# Formats and the request


def test_every_format_has_a_test_case():
    """Adding a format to limits.py without a case here fails."""
    assert set(BODIES) == set(limits.RDF_FORMATS) == set(get_args(retrieval.RdfFormat))


@pytest.mark.parametrize("fmt", sorted(BODIES))
def test_fetch_rdf_passes_the_body_through(upstream, bluecore, fmt):
    media_type, text = BODIES[fmt]
    route = upstream.get(f"/works/{WORK_ID}").respond(
        content=text.encode(), headers={"Content-Type": f"{media_type}; charset=utf-8"}
    )

    body = fetch(bluecore, fmt)

    assert body == retrieval.RdfBody(text.encode(), media_type, WORK_URI)
    assert route.calls.last.request.headers["Accept"] == media_type


@pytest.mark.parametrize("kind", limits.ENTITY_KINDS)
def test_fetch_rdf_uses_the_kind_in_the_path_and_uri(upstream, bluecore, kind):
    upstream.get(f"/{kind}/{WORK_ID}").respond(
        content=b"", headers={"Content-Type": "text/turtle"}
    )

    body = retrieval.fetch_rdf(bluecore, SETTINGS.public_url, kind, WORK_ID, "turtle")

    assert body.resource_uri == f"{SETTINGS.public_url}/{kind}/{WORK_ID}"
    assert INTERNAL_HOST not in body.resource_uri


@pytest.mark.parametrize(("expand", "sent"), [(False, None), (True, "true")])
def test_fetch_rdf_sends_expand_only_when_asked(upstream, bluecore, expand, sent):
    route = upstream.get(f"/works/{WORK_ID}").respond(
        content=b"", headers={"Content-Type": "text/turtle"}
    )

    fetch(bluecore, expand=expand)

    assert route.calls.last.request.url.params.get("expand") == sent


def test_fetch_rdf_sends_the_toolbox_user_agent(upstream, bluecore):
    route = upstream.get(f"/works/{WORK_ID}").respond(
        content=b"", headers={"Content-Type": "text/turtle"}
    )

    fetch(bluecore)

    assert route.calls.last.request.headers["User-Agent"] == deps.USER_AGENT


# The size limit


@pytest.mark.parametrize("size", [9, 10])
def test_fetch_rdf_accepts_a_body_up_to_the_limit(upstream, bluecore, size):
    upstream.get(f"/works/{WORK_ID}").respond(
        content=b"x" * size, headers={"Content-Type": "text/turtle"}
    )
    assert len(fetch(bluecore, max_bytes=10).content) == size


def test_fetch_rdf_refuses_a_body_one_byte_over(upstream, bluecore):
    upstream.get(f"/works/{WORK_ID}").respond(
        content=b"x" * 11, headers={"Content-Type": "text/turtle"}
    )

    with pytest.raises(errors.InputTooLarge) as caught:
        fetch(bluecore, max_bytes=10)
    assert caught.value.status_code == 413


def test_fetch_rdf_refuses_a_declared_length_without_reading(upstream, bluecore):
    pulled: list[int] = []
    upstream.get(f"/works/{WORK_ID}").mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/turtle", "Content-Length": "11"},
            content=counted([11], pulled),
        )
    )

    with pytest.raises(errors.InputTooLarge):
        fetch(bluecore, max_bytes=10)
    assert pulled == []


def test_fetch_rdf_stops_reading_a_stream_that_goes_over(upstream, bluecore):
    """With no Content-Length, the bytes are counted as they arrive, and
    reading stops at the first chunk over the limit."""
    pulled: list[int] = []
    upstream.get(f"/works/{WORK_ID}").mock(
        return_value=httpx.Response(
            200,
            headers={"Content-Type": "text/turtle"},
            content=counted([4, 4, 4, 4], pulled),
        )
    )

    with pytest.raises(errors.InputTooLarge):
        fetch(bluecore, max_bytes=10)
    assert pulled == [4, 4, 4]


def test_fetch_rdf_counts_the_bytes_after_decompressing(upstream, bluecore):
    """A gzip body that's small on the wire but over the limit unpacked."""
    packed = gzip.compress(b"x" * 1000)
    assert len(packed) < 100
    upstream.get(f"/works/{WORK_ID}").respond(
        content=packed,
        headers={"Content-Type": "text/turtle", "Content-Encoding": "gzip"},
    )

    with pytest.raises(errors.InputTooLarge):
        fetch(bluecore, max_bytes=100)


# Upstream answers that can't be passed on


@pytest.mark.parametrize(
    "content_type", ["text/html", "application/ld+json", "application/json", None]
)
def test_fetch_rdf_refuses_the_wrong_content_type(upstream, bluecore, content_type):
    headers = {"Content-Type": content_type} if content_type else {}
    upstream.get(f"/works/{WORK_ID}").respond(content=b"<html/>", headers=headers)

    with pytest.raises(errors.BadUpstreamResponse) as caught:
        fetch(bluecore, "turtle")
    assert caught.value.status_code == 502
    assert caught.value.upstream_status == 200
    assert INTERNAL_HOST not in json.dumps(caught.value.body("request-id"))


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (404, errors.NotFound),
        (500, errors.UpstreamUnavailable),
        (503, errors.UpstreamUnavailable),
        (302, errors.BadUpstreamResponse),
    ],
)
def test_fetch_rdf_checks_the_status_before_the_content_type(
    upstream, bluecore, status, error
):
    """An HTML error page is reported by its status, not as a wrong format."""
    upstream.get(f"/works/{WORK_ID}").respond(
        status,
        content=b"<html/>",
        headers={"Content-Type": "text/html", "Location": "/x"},
    )

    with pytest.raises(error) as caught:
        fetch(bluecore)
    assert caught.value.upstream_status == status


def test_fetch_rdf_leaves_a_timeout_to_the_shared_handler(upstream, bluecore):
    upstream.get(f"/works/{WORK_ID}").mock(side_effect=httpx.ReadTimeout("slow"))

    with pytest.raises(httpx.TimeoutException) as caught:
        fetch(bluecore)
    assert errors.from_exception(caught.value).status_code == 504


@pytest.mark.parametrize(
    ("header", "media_type"),
    [
        ("text/turtle", "text/turtle"),
        ("Text/Turtle; charset=UTF-8", "text/turtle"),
        (" application/ld+json ;profile=x", "application/ld+json"),
        ("", ""),
    ],
)
def test_media_type_drops_parameters_and_case(header, media_type):
    assert retrieval._media_type(header) == media_type
