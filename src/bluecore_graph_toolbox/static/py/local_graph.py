"""The SPARQL page's local graph: Blue Core resources loaded into RDFLib.

This runs in the browser, in the SPARQL page's Pyodide worker, and never
talks to the server. The worker fetches each resource from the Toolbox's
``load_href`` and hands the text to ``LocalGraph.load``. It's plain Python
with no browser imports, so pytest tests it directly.

The page never has its own copy of a limit. The worker reads
``max_resources`` and ``max_triples`` from ``GET /sparql/config``, which
sends ``sparql/limits.py``'s values, and passes them in here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import islice
from typing import Any

from pyparsing import ParseException
from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import RDF
from rdflib.plugins.sparql import prepareQuery, prepareUpdate
from rdflib.plugins.sparql.parser import parseUpdate
from rdflib.plugins.sparql.parserutils import CompValue
from rdflib.plugins.sparql.sparql import Update

# The format names /sparql/config sends, mapped to RDFLib's parser names.
PARSERS = {"turtle": "turtle", "json-ld": "json-ld", "n-triples": "nt", "xml": "xml"}

# The update check is a copy of check_query in bluecore-airflow-common, which
# the page can't import. Keep the names, rules and messages the same: a test
# runs both copies over the same cases, so a difference fails it.
ALLOWED_OPERATIONS = frozenset({"Modify", "DeleteWhere", "InsertData", "DeleteData"})
FORBIDDEN_NODES = frozenset({"Graph", "GraphGraphPattern", "ServiceGraphPattern"})
_PARSE_ERROR_LIMIT = 300

# How many added and removed triples a preview lists for each resource. The
# counts are always exact. It matches the bulk_update DAG's MAX_DIFF_TRIPLES.
SAMPLE_TRIPLES = 10


class RdfError(Exception):
    """A resource couldn't be loaded. The message says which one and why."""

    def __init__(self, source: str, message: str) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source


class QueryError(Exception):
    """A query was refused or failed. The message says why, for the user."""


class LocalGraph:
    """The resources a user has loaded, merged into one graph.

    A failed load raises RdfError and leaves the graph as it was, so the
    graph only ever holds whole resources.
    """

    def __init__(
        self,
        *,
        max_resources: int,
        max_triples: int,
        max_rows: int,
        now: Callable[[], str] | None = None,
    ) -> None:
        self.max_resources = max_resources
        self.max_triples = max_triples
        self.max_rows = max_rows
        self._now = now or (lambda: datetime.now(UTC).isoformat(timespec="seconds"))
        self._graph = Graph()
        self._formats: dict[str, str] = {}
        self._texts: dict[str, str] = {}
        self._loaded_at: str | None = None

    def __len__(self) -> int:
        return len(self._graph)

    def load(self, data: str, fmt: str, source_uri: str) -> int:
        """Parse one resource's RDF and merge it in. Returns the triples added.

        Each source can be loaded once. Its triples are parsed into a
        separate graph first, so a parse error or a limit leaves this one
        unchanged.
        """
        if fmt not in PARSERS:
            raise RdfError(source_uri, f"{fmt!r} isn't a format the page can load.")
        if source_uri in self._formats:
            raise RdfError(source_uri, "This resource is already loaded.")
        if len(self._formats) >= self.max_resources:
            raise RdfError(
                source_uri,
                f"The graph already holds {self.max_resources} resources, the most allowed.",
            )
        parsed = Graph()
        try:
            parsed.parse(data=data, format=PARSERS[fmt])
        except Exception as err:  # RDFLib's parsers raise many unrelated types.
            raise RdfError(source_uri, f"This isn't valid {fmt}: {err}") from err
        added = sum(1 for triple in parsed if triple not in self._graph)
        if len(self._graph) + added > self.max_triples:
            raise RdfError(
                source_uri,
                f"Adding its {added} triples would pass the limit of "
                f"{self.max_triples} triples in the graph.",
            )
        self._graph += parsed
        self._formats[source_uri] = fmt
        self._texts[source_uri] = data
        self._loaded_at = self._now()
        return added

    def query(self, text: str) -> dict[str, Any]:
        """Run a SELECT, CONSTRUCT, ASK or DESCRIBE query against the graph.

        The result is JSON, keyed by ``form``:

        - ``select``: ``vars``, and ``rows`` with one dict per row that maps a
          variable to a term (unbound variables are left out). Each term is
          ``{type, value}`` plus ``datatype`` or ``xml:lang``, the shape of
          SPARQL's JSON results.
        - ``ask``: ``boolean``.
        - ``construct`` or ``describe``: ``turtle``, the result graph, and
          ``triples``, its size.

        Rows and result triples stop at ``max_rows``, and ``truncated`` says
        whether more were cut off. UPDATE operations and SERVICE are refused
        with QueryError, and so is text that isn't a query.
        """
        if not text.strip():
            raise QueryError("Enter a query to run.")
        try:
            prepared = prepareQuery(text)
        except ParseException as err:
            raise QueryError(_parse_message(text, err)) from err
        if _uses_service(prepared.algebra):
            raise QueryError(
                "SERVICE isn't allowed. Queries run only against the loaded graph."
            )
        try:
            result = self._graph.query(prepared)
            if result.type == "ASK":
                return {"form": "ask", "boolean": bool(result.askAnswer)}
            if result.type == "SELECT":
                rows = list(islice(result, self.max_rows + 1))
                return {
                    "form": "select",
                    "vars": [str(var) for var in result.vars],
                    "rows": [_row(row) for row in rows[: self.max_rows]],
                    "truncated": len(rows) > self.max_rows,
                }
            triples = list(islice(result.graph, self.max_rows + 1))
        except Exception as err:  # A query can fail while it runs, too.
            raise QueryError(f"The query failed: {err}") from err
        found = Graph()
        for triple in triples[: self.max_rows]:
            found.add(triple)
        return {
            "form": result.type.lower(),
            "turtle": found.serialize(format="turtle"),
            "triples": len(found),
            "truncated": len(triples) > self.max_rows,
        }

    def preview_update(self, text: str) -> dict[str, Any]:
        """Try a SPARQL UPDATE on each loaded resource, without changing any.

        The update is checked first, the way the server and the DAG check it,
        and a refused one raises QueryError. Then, like the bulk_update DAG,
        it runs once per resource, against that resource's triples alone,
        with ``?resource`` bound to its URI. Each resource is parsed again
        from the text it was loaded from, so it has its own blank nodes, and
        the update only ever changes that throwaway copy.

        ``resources`` has one entry per loaded resource, in load order: its
        ``uri`` with ``added_count``, ``removed_count``, up to
        ``SAMPLE_TRIPLES`` of each in ``added`` and ``removed`` (as
        N-Triples terms), and ``truncated``. A resource the update fails on
        has ``error`` in place of the counts.
        """
        prepared = check_update(text)
        return {
            "resources": [
                self._preview(source, fmt, prepared)
                for source, fmt in self._formats.items()
            ]
        }

    def _preview(self, source: str, fmt: str, prepared: Update) -> dict[str, Any]:
        """One resource's preview: what the update adds and removes."""
        before = Graph()
        before.parse(data=self._texts[source], format=PARSERS[fmt])
        after = Graph()
        after += before
        # An update can fail on one resource and not the next, so a failure
        # is reported for that resource instead of stopping the preview.
        try:
            after.update(prepared, initBindings={"resource": URIRef(source)})
            diff = _diff(set(after) - set(before), set(before) - set(after))
        except Exception as err:  # noqa: BLE001
            return {"uri": source, "error": f"The update failed: {err}"}
        return {"uri": source, **diff}

    @property
    def scope(self) -> dict[str, Any]:
        """What the graph holds, as JSON. Saved definitions refer to it.

        ``sources`` lists the loaded resources in the order they were loaded,
        and ``formats`` gives the format each was loaded in, which is enough
        to load the same graph again. ``loaded_at`` is when the last one was
        loaded, or None before the first.
        """
        return {
            "sources": list(self._formats),
            "formats": dict(self._formats),
            "triples": len(self._graph),
            "loaded_at": self._loaded_at,
        }

    def summary(self) -> dict[str, dict[str, Any]]:
        """Counts that describe the graph, each as ``{value, meaning, scope}``.

        - ``triples``: the number of distinct triples.
        - ``subjects``, ``predicates``, ``objects``: the number of distinct
          terms in that position. A term used in two positions counts in
          both.
        - ``entity_types``: for each ``rdf:type`` object, the number of
          distinct subjects that have it, keyed by the type's URI.

        ``scope`` says what each value counts. ``value`` is None when nothing
        is loaded, because "not computed" isn't the same as a count of 0.
        """
        empty = not self._formats
        count = len(self._formats)
        scope = "no resources loaded" if empty else f"all {count} loaded resources"

        def metric(meaning: str, compute: Callable[[], Any]) -> dict[str, Any]:
            return {
                "value": None if empty else compute(),
                "meaning": meaning,
                "scope": scope,
            }

        graph = self._graph
        return {
            "triples": metric("Distinct triples", lambda: len(graph)),
            "subjects": metric("Distinct subjects", lambda: len(set(graph.subjects()))),
            "predicates": metric(
                "Distinct predicates", lambda: len(set(graph.predicates()))
            ),
            "objects": metric("Distinct objects", lambda: len(set(graph.objects()))),
            "entity_types": metric(
                "Subjects of each rdf:type",
                lambda: _type_counts(graph),
            ),
        }


def check_update(text: str) -> Update:
    """Parse a SPARQL UPDATE and refuse what a bulk update can't run.

    A copy of check_query in bluecore-airflow-common, with QueryError in
    place of QueryRejected. Returns the prepared update.
    """
    if not text or not text.strip():
        raise QueryError("Missing SPARQL update query")
    try:
        prepared = prepareUpdate(text)
    except Exception as err:
        reason = str(err)[:_PARSE_ERROR_LIMIT]
        raise QueryError(f"Could not parse SPARQL update: {reason}") from err
    for operation in prepared.algebra:
        if operation.name not in ALLOWED_OPERATIONS:
            raise QueryError(
                f"{operation.name} is not allowed in a bulk update: use "
                "INSERT/DELETE ... WHERE, DELETE WHERE, INSERT DATA or DELETE DATA"
            )
        # dict.get, because CompValue.get returns the key for a missing key.
        if dict.get(operation, "withClause") is not None:
            raise QueryError(
                "WITH is not allowed in a bulk update: the update always applies "
                "to the resource being updated"
            )
        if dict.get(operation, "using") is not None:
            raise QueryError(
                "USING is not allowed in a bulk update: the update reads and "
                "writes the resource's own triples, not another graph"
            )
        _check_no_named_graphs(operation, set())
    return prepared


def _check_no_named_graphs(node: Any, seen: set[int]) -> None:
    """Raise if any part of an operation names a graph or a remote service."""
    if id(node) in seen:
        return
    seen.add(id(node))
    match node:
        case CompValue(name=name) if name in FORBIDDEN_NODES:
            raise QueryError(
                "GRAPH and SERVICE are not allowed in a bulk update: the update "
                "applies to the resource's own triples"
            )
        case dict():
            for key, value in node.items():
                # quads maps a graph URI to triples, so it only comes from GRAPH.
                if key == "quads" and value:
                    raise QueryError(
                        "GRAPH is not allowed in a bulk update: the update "
                        "applies to the resource's own triples"
                    )
                _check_no_named_graphs(value, seen)
        case list() | tuple() | set():
            for value in node:
                _check_no_named_graphs(value, seen)


def _diff(added: set[Any], removed: set[Any]) -> dict[str, Any]:
    """The counts and a sample of the triples an update adds and removes."""

    def sample(triples: set[Any]) -> list[str]:
        ordered = sorted(triples, key=str)[:SAMPLE_TRIPLES]
        return [" ".join(term.n3() for term in triple) for triple in ordered]

    return {
        "added_count": len(added),
        "removed_count": len(removed),
        "added": sample(added),
        "removed": sample(removed),
        "truncated": len(added) > SAMPLE_TRIPLES or len(removed) > SAMPLE_TRIPLES,
    }


def _parse_message(text: str, err: ParseException) -> str:
    """A readable message for text that doesn't parse as a query."""
    try:
        parseUpdate(text)
    except ParseException:
        return f"This isn't a valid query, at line {err.lineno}, column {err.col}: {err.msg}"
    return "This is an UPDATE. Use the update preview to try it on the graph."


def _row(row: Any) -> dict[str, dict[str, str]]:
    """One SELECT row, mapping each bound variable to its term."""
    return {str(var): _term(term) for var, term in row.asdict().items()}


def _term(term: Any) -> dict[str, str]:
    """A term in the shape of SPARQL 1.1's JSON results."""
    if isinstance(term, Literal):
        found = {"type": "literal", "value": str(term)}
        if term.language:
            found["xml:lang"] = term.language
        elif term.datatype:
            found["datatype"] = str(term.datatype)
        return found
    if isinstance(term, BNode):
        return {"type": "bnode", "value": str(term)}
    return {"type": "uri", "value": str(term)}


def _type_counts(graph: Graph) -> dict[str, int]:
    """The number of subjects of each ``rdf:type``, sorted by type URI."""
    counts = Counter(str(type_) for _, type_ in graph.subject_objects(RDF.type))
    return dict(sorted(counts.items()))


def _uses_service(node: Any) -> bool:
    """Whether a query's algebra has a SERVICE anywhere in it."""
    if isinstance(node, CompValue):
        if node.name == "ServiceGraphPattern":
            return True
        return any(_uses_service(value) for value in node.values())
    if isinstance(node, list | tuple):
        return any(_uses_service(value) for value in node)
    return False
