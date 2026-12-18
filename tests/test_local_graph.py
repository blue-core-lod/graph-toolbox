"""Tests for the SPARQL page's local graph (static/py/local_graph.py).

The graph runs in the browser's Pyodide worker, so it isn't importable as part
of the package. It's loaded from its file. The fixtures in tests/fixtures/rdf
are a linked Work, Instance and Hub from Blue Core, each in the four formats
Blue Core serves.
"""

from __future__ import annotations

import importlib.util
import itertools
import pathlib
import sys
from types import ModuleType
from typing import Any

import pytest
from bluecore_airflow_common.integration.sparql_update import (
    QueryRejected,
    check_query,
)

from bluecore_graph_toolbox.plugin import STATIC_DIR
from bluecore_graph_toolbox.sparql import limits

LOCAL_GRAPH_PY = STATIC_DIR / "py" / "local_graph.py"
FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "rdf"

# Fixture file extensions (Blue Core's format names) and the page's names.
FORMATS = {"ttl": "turtle", "jsonld": "json-ld", "nt": "n-triples", "rdf": "xml"}

BF = "http://id.loc.gov/ontologies/bibframe/"
WORK = "https://bcld.info/works/b38bb359-4468-46d5-85e6-4bf9442432d5"
INSTANCE = "https://bcld.info/instances/3dbdedd4-c280-48f7-bd3e-598fed773321"
HUB = "https://bcld.info/hubs/69bf898e-12dc-4fe7-938c-540c0575185a"

# Common Prefix for SPARQL queries
PREFIX_BF = f"PREFIX bf: <{BF}>\n"

# Each fixture's URI and the number of triples in it.
RESOURCES = {"work": (WORK, 12), "instance": (INSTANCE, 9), "hub": (HUB, 7)}

# Two triples with no blank nodes, so loading them twice adds nothing new.
PLAIN_NT = (
    f"<{WORK}> <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{BF}Work> .\n"
    f"<{WORK}> <{BF}hasInstance> <{INSTANCE}> .\n"
)

# Text that each format's parser rejects.
INVALID = {
    "turtle": "<https://example.org/a> <https://example.org/b> .",
    "json-ld": '{"@id": ',
    "n-triples": "<https://example.org/a> <https://example.org/b> .\n",
    "xml": "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>",
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("local_graph", LOCAL_GRAPH_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules["local_graph"] = module
    spec.loader.exec_module(module)
    return module


local_graph = _load()


def _read(name: str, ext: str = "ttl") -> str:
    return (FIXTURES / f"{name}.{ext}").read_text(encoding="utf-8")


def _graph(
    max_resources: int = limits.MAX_GRAPH_RESOURCES,
    max_triples: int = limits.MAX_GRAPH_TRIPLES,
    max_rows: int = limits.MAX_RESULT_ROWS,
) -> local_graph.LocalGraph:
    """A graph with the Toolbox's limits and a clock that counts loads."""
    ticks = itertools.count(1)
    return local_graph.LocalGraph(
        max_resources=max_resources,
        max_triples=max_triples,
        max_rows=max_rows,
        now=lambda: f"tick-{next(ticks)}",
    )


def _load_all(graph: local_graph.LocalGraph) -> None:
    for name, (uri, _) in RESOURCES.items():
        graph.load(_read(name), "turtle", uri)


# ---- Formats -------------------------------------------------------------


def test_every_config_format_has_a_parser() -> None:
    # /sparql/config sends limits.RDF_FORMATS' names to the page, which
    # passes them to load(), so each one needs a parser.
    assert set(limits.RDF_FORMATS) <= set(local_graph.PARSERS)


@pytest.mark.parametrize("ext", FORMATS)
@pytest.mark.parametrize("name", RESOURCES)
def test_loads_each_fixture_in_each_format(name: str, ext: str) -> None:
    graph = _graph()
    uri, triples = RESOURCES[name]

    assert graph.load(_read(name, ext), FORMATS[ext], uri) == triples
    assert len(graph) == triples
    assert graph.scope["formats"] == {uri: FORMATS[ext]}


def test_loads_linked_resources_into_one_graph() -> None:
    graph = _graph()

    _load_all(graph)

    assert len(graph) == sum(triples for _, triples in RESOURCES.values())
    assert graph.scope["sources"] == [WORK, INSTANCE, HUB]


def test_blank_nodes_from_separate_loads_stay_apart() -> None:
    # RDFLib gives every parse new blank nodes, so the same resource loaded
    # under a second URI only shares its two triples without blank nodes.
    graph = _graph()
    graph.load(_read("work"), "turtle", WORK)

    assert graph.load(_read("work", "nt"), "n-triples", f"{WORK}#copy") == 10


# ---- Refused loads -------------------------------------------------------


def _assert_unchanged(graph: local_graph.LocalGraph, before: dict) -> None:
    assert graph.scope == before
    assert len(graph) == before["triples"]


def test_unknown_format_is_refused() -> None:
    graph = _graph()

    with pytest.raises(local_graph.RdfError, match="'rdfa' isn't a format"):
        graph.load(_read("work"), "rdfa", WORK)

    _assert_unchanged(
        graph, {"sources": [], "formats": {}, "triples": 0, "loaded_at": None}
    )


@pytest.mark.parametrize("fmt", INVALID)
def test_invalid_rdf_leaves_the_graph_unchanged(fmt: str) -> None:
    graph = _graph()
    graph.load(_read("work"), "turtle", WORK)
    before = graph.scope

    with pytest.raises(local_graph.RdfError, match=f"isn't valid {fmt}") as caught:
        graph.load(INVALID[fmt], fmt, INSTANCE)

    assert caught.value.source == INSTANCE
    assert str(caught.value).startswith(f"{INSTANCE}: ")
    assert caught.value.__cause__ is not None
    _assert_unchanged(graph, before)


def test_a_source_can_only_be_loaded_once() -> None:
    graph = _graph()
    graph.load(_read("work"), "turtle", WORK)
    before = graph.scope

    with pytest.raises(local_graph.RdfError, match="already loaded"):
        graph.load(_read("work", "nt"), "n-triples", WORK)

    _assert_unchanged(graph, before)


# ---- Limits --------------------------------------------------------------


def test_loads_up_to_the_resource_limit() -> None:
    graph = _graph(max_resources=3)

    _load_all(graph)

    assert len(graph.scope["sources"]) == 3


def test_refuses_one_resource_over_the_limit() -> None:
    graph = _graph(max_resources=2)
    graph.load(_read("work"), "turtle", WORK)
    graph.load(_read("instance"), "turtle", INSTANCE)
    before = graph.scope

    with pytest.raises(local_graph.RdfError, match="already holds 2 resources"):
        graph.load(_read("hub"), "turtle", HUB)

    _assert_unchanged(graph, before)


def test_the_resource_limit_is_checked_before_parsing() -> None:
    graph = _graph(max_resources=0)

    # Invalid RDF, but the limit is reported, not the parse error.
    with pytest.raises(local_graph.RdfError, match="already holds 0 resources"):
        graph.load(INVALID["turtle"], "turtle", WORK)


def test_loads_up_to_the_triple_limit() -> None:
    graph = _graph(max_triples=12)

    assert graph.load(_read("work"), "turtle", WORK) == 12
    assert len(graph) == 12


def test_refuses_one_triple_over_the_limit() -> None:
    graph = _graph(max_triples=19)
    graph.load(_read("work"), "turtle", WORK)
    before = graph.scope

    with pytest.raises(local_graph.RdfError, match="its 9 triples .* limit of 19"):
        graph.load(_read("instance"), "turtle", INSTANCE)

    _assert_unchanged(graph, before)


def test_the_triple_limit_counts_only_new_triples() -> None:
    graph = _graph(max_triples=2)
    graph.load(PLAIN_NT, "n-triples", WORK)

    assert graph.load(PLAIN_NT, "n-triples", INSTANCE) == 0
    assert len(graph) == 2
    assert graph.scope["sources"] == [WORK, INSTANCE]


# ---- Refused queries -----------------------------------------------------

SERVICE = "SERVICE <https://example.org/sparql> { ?a ?b ?c }"


@pytest.mark.parametrize(
    "text",
    [
        f"SELECT * WHERE {{ {SERVICE} }}",
        f"SELECT * WHERE {{ ?s ?p ?o OPTIONAL {{ {SERVICE} }} }}",
        f"SELECT * WHERE {{ ?s ?p ?o FILTER EXISTS {{ {SERVICE} }} }}",
        f"SELECT * WHERE {{ {{ SELECT ?a WHERE {{ {SERVICE} }} }} }}",
        "SELECT * WHERE { SERVICE SILENT <https://example.org/sparql> { ?a ?b ?c } }",
        f"CONSTRUCT {{ ?a ?b ?c }} WHERE {{ {SERVICE} }}",
    ],
    ids=["plain", "optional", "filter-exists", "subquery", "silent", "construct"],
)
def test_service_is_refused(text: str) -> None:
    with pytest.raises(local_graph.QueryError, match="SERVICE isn't allowed"):
        _loaded().query(text)


def test_service_in_a_string_is_not_refused() -> None:
    result = _loaded().query('ASK { ?s ?p "SERVICE" }')

    assert result["boolean"] is False


@pytest.mark.parametrize(
    "text",
    [
        f"INSERT DATA {{ <{WORK}> <{BF}note> 'x' }}",
        f"DELETE WHERE {{ <{WORK}> ?p ?o }}",
        PREFIX_BF + "DELETE { ?s bf:title ?t } WHERE { ?s bf:title ?t }",
        "CLEAR ALL",
    ],
    ids=["insert-data", "delete-where", "delete-insert", "clear"],
)
def test_update_is_refused_and_leaves_the_graph_unchanged(text: str) -> None:
    graph = _loaded()
    before = graph.scope

    with pytest.raises(local_graph.QueryError, match="This is an UPDATE"):
        graph.query(text)

    assert graph.scope == before


@pytest.mark.parametrize("text", ["", "   \n\t"])
def test_blank_text_asks_for_a_query(text: str) -> None:
    with pytest.raises(local_graph.QueryError, match="Enter a query"):
        _loaded().query(text)


def test_a_parse_error_says_where() -> None:
    with pytest.raises(local_graph.QueryError) as caught:
        _loaded().query("SELECT ?s\nWHERE { ?s ?p }")

    message = str(caught.value)
    assert message.startswith("This isn't a valid query, at line 2, column ")
    assert isinstance(caught.value.__cause__, local_graph.ParseException)


# ---- Result limit --------------------------------------------------------

ALL_TRIPLES_QUERY = "SELECT * WHERE { ?s ?p ?o }"


def test_rows_stop_at_the_limit() -> None:
    result = _loaded(max_rows=5).query(ALL_TRIPLES_QUERY)

    assert len(result["rows"]) == 5
    assert result["truncated"] is True


def test_rows_exactly_at_the_limit_are_not_truncated() -> None:
    result = _loaded(max_rows=28).query(ALL_TRIPLES_QUERY)

    assert len(result["rows"]) == 28
    assert result["truncated"] is False


def test_construct_triples_stop_at_the_limit() -> None:
    result = _loaded(max_rows=5).query("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }")

    assert result["triples"] == 5
    assert result["truncated"] is True


# ---- Scope ---------------------------------------------------------------


def test_scope_of_an_empty_graph() -> None:
    assert _graph().scope == {
        "sources": [],
        "formats": {},
        "triples": 0,
        "loaded_at": None,
    }


def test_scope_lists_sources_in_load_order() -> None:
    graph = _graph()
    graph.load(_read("hub", "jsonld"), "json-ld", HUB)
    graph.load(_read("work", "rdf"), "xml", WORK)

    assert graph.scope == {
        "sources": [HUB, WORK],
        "formats": {HUB: "json-ld", WORK: "xml"},
        "triples": 19,
        "loaded_at": "tick-2",
    }


def test_a_failed_load_keeps_loaded_at() -> None:
    graph = _graph()
    graph.load(_read("work"), "turtle", WORK)

    with pytest.raises(local_graph.RdfError):
        graph.load(INVALID["turtle"], "turtle", INSTANCE)

    assert graph.scope["loaded_at"] == "tick-1"


def test_scope_is_a_copy() -> None:
    graph = _graph()
    graph.load(_read("work"), "turtle", WORK)

    graph.scope["sources"].append(HUB)
    graph.scope["formats"][HUB] = "turtle"

    assert graph.scope["sources"] == [WORK]
    assert graph.scope["formats"] == {WORK: "turtle"}


# ---- Summary -------------------------------------------------------------

METRICS = {"triples", "subjects", "predicates", "objects", "entity_types"}


def test_summary_of_an_empty_graph_is_not_computed() -> None:
    summary = _graph().summary()

    assert set(summary) == METRICS
    for metric in summary.values():
        assert metric["value"] is None
        assert metric["meaning"]
        assert metric["scope"] == "no resources loaded"


def test_summary_after_a_failed_first_load_is_not_computed() -> None:
    graph = _graph()

    with pytest.raises(local_graph.RdfError):
        graph.load(INVALID["turtle"], "turtle", WORK)

    assert all(metric["value"] is None for metric in graph.summary().values())


def test_summary_of_the_loaded_fixtures() -> None:
    graph = _graph()
    _load_all(graph)

    summary = graph.summary()

    assert {name: metric["value"] for name, metric in summary.items()} == {
        "triples": 28,
        "subjects": 10,
        "predicates": 15,
        "objects": 23,
        "entity_types": {
            f"{BF}Contribution": 1,
            f"{BF}Hub": 1,
            f"{BF}Instance": 1,
            f"{BF}Isbn": 1,
            f"{BF}Relation": 1,
            f"{BF}Title": 3,
            f"{BF}Topic": 1,
            f"{BF}Work": 1,
        },
    }
    assert {metric["scope"] for metric in summary.values()} == {
        "all 3 loaded resources"
    }


def test_summary_counts_zero_types_as_empty_not_none() -> None:
    graph = _graph()
    graph.load(f"<{WORK}> <{BF}hasInstance> <{INSTANCE}> .\n", "n-triples", WORK)

    summary = graph.summary()

    assert summary["entity_types"]["value"] == {}
    assert summary["triples"]["value"] == 1


# ---- Queries -------------------------------------------------------------

XSD = "http://www.w3.org/2001/XMLSchema#"
TITLE = "Hip, hip, hooray! Every day is a holiday!"


def _loaded(max_rows: int = limits.MAX_RESULT_ROWS) -> local_graph.LocalGraph:
    graph = _graph(max_rows=max_rows)
    _load_all(graph)
    return graph


def test_select_returns_vars_and_rows() -> None:
    result = _loaded().query(
        PREFIX_BF + "SELECT ?work ?instance WHERE { ?work bf:hasInstance ?instance }"
    )

    assert result == {
        "form": "select",
        "vars": ["work", "instance"],
        "rows": [
            {
                "work": {"type": "uri", "value": WORK},
                "instance": {"type": "uri", "value": INSTANCE},
            }
        ],
        "truncated": False,
    }


def test_select_gives_each_kind_of_term() -> None:
    result = _loaded().query(
        PREFIX_BF + "SELECT ?title ?label ?count WHERE {"
        f" <{HUB}> bf:title ?title . ?title bf:mainTitle ?label ."
        " { SELECT (COUNT(*) AS ?count) WHERE { ?s ?p ?o } } }"
    )

    (row,) = result["rows"]
    assert row["title"]["type"] == "bnode"
    assert row["label"] == {"type": "literal", "value": TITLE, "xml:lang": "en"}
    assert row["count"] == {
        "type": "literal",
        "value": "28",
        "datatype": f"{XSD}integer",
    }


def test_select_leaves_out_unbound_variables() -> None:
    result = _loaded().query(
        PREFIX_BF + "SELECT ?s ?instance WHERE {"
        " ?s a bf:Hub OPTIONAL { ?s bf:hasInstance ?instance } }"
    )

    assert result["vars"] == ["s", "instance"]
    assert result["rows"] == [{"s": {"type": "uri", "value": HUB}}]


def test_ask() -> None:
    graph = _loaded()

    assert graph.query(PREFIX_BF + "ASK { ?s a bf:Hub }") == {
        "form": "ask",
        "boolean": True,
    }
    assert graph.query(PREFIX_BF + "ASK { ?s a bf:Agent }")["boolean"] is False


def test_construct_returns_turtle() -> None:
    result = _loaded().query(
        PREFIX_BF + "CONSTRUCT { ?work bf:hasInstance ?instance }"
        " WHERE { ?work bf:hasInstance ?instance }"
    )

    assert result["form"] == "construct"
    assert result["triples"] == 1
    assert result["truncated"] is False
    parsed = local_graph.Graph().parse(data=result["turtle"], format="turtle")
    assert len(parsed) == 1


def test_describe_returns_turtle() -> None:
    result = _loaded().query(f"DESCRIBE <{HUB}>")

    assert result["form"] == "describe"
    assert result["triples"] > 0
    assert HUB in result["turtle"]


def test_an_empty_graph_can_be_queried() -> None:
    result = _graph().query("SELECT * WHERE { ?s ?p ?o }")

    assert result["rows"] == []
    assert result["truncated"] is False


# ---- Update check --------------------------------------------------------

# Two operations in one request, which the DAG accepts.
SEVERAL_OPERATIONS = PREFIX_BF + (
    "DELETE WHERE { ?resource bf:note ?n } ;"
    f" INSERT DATA {{ <{WORK}> bf:note 'new' }}"
)
SERVICE_UPDATE = PREFIX_BF + (
    "INSERT { ?resource bf:note 'x' }"
    " WHERE { SERVICE <http://example.com/sparql> { ?resource ?p ?o } }"
)

# The cases from bluecore-airflow-common's own check_query tests
# (tests/test_sparql_update.py). Its wheel doesn't ship them, so they're
# copied here and run through both copies of the check.
UPDATE_CASES = [
    # Accepted
    PREFIX_BF
    + (
        "DELETE { ?resource bf:note ?note . ?note ?p ?o }"
        " WHERE { ?resource bf:note ?note . ?note ?p ?o }"
    ),
    PREFIX_BF + "DELETE WHERE { ?s bf:note ?n }",
    PREFIX_BF + "INSERT { ?resource bf:note 'x' } WHERE { ?resource a bf:Work }",
    f"INSERT DATA {{ <{WORK}> <{BF}note> 'a' }}",
    f"DELETE DATA {{ <{WORK}> <{BF}note> 'a' }}",
    SEVERAL_OPERATIONS,
    (
        "# DROP ALL, SERVICE, GRAPH\n"
        "INSERT DATA { <http://x> <http://y> 'DROP GRAPH <http://g> SERVICE' }"
    ),
    # Refused
    "",
    "   ",
    "DELETE WHERE { ?s ?p",
    "SELECT * WHERE { ?s ?p ?o }",
    "DELETE WHERE { " + "?s <http://example.com/p> ?o . " * 500 + "!!!",
    "DROP ALL",
    "drop all",
    "# just a comment\nDrOp AlL",
    "DROP GRAPH <http://example.com/g>",
    "CLEAR DEFAULT",
    "LOAD <http://example.com/data.ttl>",
    "ADD DEFAULT TO GRAPH <http://example.com/g>",
    "MOVE DEFAULT TO GRAPH <http://example.com/g>",
    "COPY DEFAULT TO GRAPH <http://example.com/g>",
    "CREATE GRAPH <http://example.com/g>",
    "WITH <http://example.com/g> DELETE { ?s ?p ?o } WHERE { ?s ?p ?o }",
    "DELETE { GRAPH <http://example.com/g> { ?s ?p ?o } } WHERE { ?s ?p ?o }",
    "DELETE { ?s ?p ?o } WHERE { GRAPH <http://example.com/g> { ?s ?p ?o } }",
    "INSERT DATA { GRAPH <http://example.com/g> { <http://x> <http://y> 'z' } }",
    (
        "DELETE { ?s ?p ?o } WHERE { ?s ?p ?o"
        " FILTER NOT EXISTS { GRAPH <http://example.com/g> { ?s ?p ?o } } }"
    ),
    (
        "DELETE { ?s ?p ?o } WHERE { ?s ?p ?o"
        " FILTER NOT EXISTS { GRAPH ?g { ?s ?p ?o } } }"
    ),
    (
        "DELETE { ?s ?p ?o } WHERE { ?s ?p ?o"
        " FILTER EXISTS { GRAPH <http://example.com/g> { ?s ?p ?o } } }"
    ),
    SERVICE_UPDATE,
    "insert { ?r <http://x/> 1 } where { service <http://e/> { ?r ?p ?o } }",
    (
        "PREFIX ex: <http://example.org/> INSERT { ?resource ex:injected ?v }"
        " USING <http://example.com/side.ttl> WHERE { ?resource ex:injected ?v }"
    ),
    (
        "INSERT { ?s <http://x/> 1 } USING NAMED <http://example.com/g>"
        " WHERE { ?s ?p ?o }"
    ),
    "INSERT DATA { <http://x> <http://y> 'z' }; DROP ALL",
]


def _outcome(check: Any, error: type[Exception], text: str) -> str:
    """ "accepted", or the message the check refused the text with."""
    try:
        check(text)
    except error as err:
        return str(err)
    return "accepted"


@pytest.mark.parametrize("text", UPDATE_CASES)
def test_update_check_matches_common(text: str) -> None:
    # Same accept or refuse, and the same message, as common's check_query.
    ours = _outcome(local_graph.check_update, local_graph.QueryError, text)

    assert ours == _outcome(check_query, QueryRejected, text)


def test_update_check_returns_every_operation() -> None:
    prepared = local_graph.check_update(SEVERAL_OPERATIONS)

    assert [op.name for op in prepared.algebra] == ["DeleteWhere", "InsertData"]


# ---- Update preview ------------------------------------------------------

# Swaps each resource's title for a note: 1 triple added, 3 removed.
RETITLE = PREFIX_BF + (
    "DELETE { ?resource bf:title ?t . ?t ?p ?o }"
    " INSERT { ?resource bf:note 'retitled' }"
    " WHERE { ?resource bf:title ?t . ?t ?p ?o }"
)


def _note(uri: str, text: str) -> str:
    """A bf:note triple as the preview writes it."""
    return f'<{uri}> <{BF}note> "{text}"'


def test_preview_leaves_the_graph_unchanged() -> None:
    graph = _loaded()
    scope, summary = graph.scope, graph.summary()

    graph.preview_update(RETITLE)

    assert graph.scope == scope
    assert graph.summary() == summary


def test_preview_counts_each_resource() -> None:
    resources = _loaded().preview_update(RETITLE)["resources"]

    assert [r["uri"] for r in resources] == [WORK, INSTANCE, HUB]
    for resource in resources:
        uri = resource["uri"]
        assert resource["added_count"] == 1
        assert resource["removed_count"] == 3
        assert resource["added"] == [_note(uri, "retitled")]
        assert any(t.startswith(f"<{uri}> <{BF}title> _:") for t in resource["removed"])
        assert any(f'"{TITLE}"@en' in t for t in resource["removed"])
        assert resource["truncated"] is False


def test_preview_binds_resource_to_each_uri() -> None:
    # With nothing to match, only the binding gives ?resource a value.
    resources = _loaded().preview_update(
        PREFIX_BF + "INSERT { ?resource bf:note 'seen' } WHERE {}"
    )["resources"]

    assert [r["added"] for r in resources] == [
        [_note(uri, "seen")] for uri in (WORK, INSTANCE, HUB)
    ]


def test_preview_runs_on_each_resource_alone() -> None:
    # Only the Work says bf:hasInstance, though all three are loaded.
    resources = _loaded().preview_update(
        PREFIX_BF + "DELETE WHERE { ?s bf:hasInstance ?i }"
    )["resources"]

    assert [r["removed_count"] for r in resources] == [1, 0, 0]


def test_preview_runs_every_operation() -> None:
    # The second operation sees what the first one added.
    resources = _loaded().preview_update(
        PREFIX_BF + "INSERT { ?resource bf:note 'a' } WHERE {} ;"
        " DELETE { ?resource bf:note 'a' } INSERT { ?resource bf:note 'b' }"
        " WHERE { ?resource bf:note 'a' }"
    )["resources"]

    for resource in resources:
        assert resource["added"] == [_note(resource["uri"], "b")]
        assert resource["removed_count"] == 0


def test_preview_samples_but_counts_every_triple() -> None:
    work = _loaded().preview_update("DELETE WHERE { ?s ?p ?o }")["resources"][0]

    assert work["removed_count"] == RESOURCES["work"][1]
    assert len(work["removed"]) == local_graph.SAMPLE_TRIPLES
    assert work["truncated"] is True


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "Missing SPARQL update query"),
        ("DROP ALL", "Drop is not allowed"),
        ("SELECT * WHERE { ?s ?p ?o }", "Could not parse SPARQL update"),
        (SERVICE_UPDATE, "GRAPH and SERVICE are not allowed"),
    ],
    ids=["blank", "drop", "select", "service"],
)
def test_refused_update_previews_nothing(
    text: str, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph = _loaded()

    def preview(*args: Any) -> None:
        raise AssertionError("previewed a refused update")

    monkeypatch.setattr(graph, "_preview", preview)

    with pytest.raises(local_graph.QueryError, match=message):
        graph.preview_update(text)


@pytest.mark.parametrize(
    "expression",
    ["REGEX('a', '[')", "URI(' not a uri')"],
    ids=["bad-regex", "bad-uri"],
)
def test_an_update_failing_on_one_resource_spares_the_rest(expression: str) -> None:
    # Only the Hub matches, so only the Hub's preview fails.
    resources = _loaded().preview_update(
        PREFIX_BF + "INSERT { ?resource bf:note ?x }"
        f" WHERE {{ ?resource a bf:Hub . BIND({expression} AS ?x) }}"
    )["resources"]

    work, instance, hub = resources
    assert work["added_count"] == instance["added_count"] == 0
    assert hub["uri"] == HUB
    assert hub["error"].startswith("The update failed: ")
    assert "added_count" not in hub


def test_preview_with_nothing_loaded() -> None:
    assert _graph().preview_update(RETITLE) == {"resources": []}
