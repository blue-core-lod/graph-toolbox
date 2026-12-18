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
from rdflib import BNode, Graph, Literal
from rdflib.namespace import RDF
from rdflib.plugins.sparql import prepareQuery
from rdflib.plugins.sparql.parser import parseUpdate
from rdflib.plugins.sparql.parserutils import CompValue

# The format names /sparql/config sends, mapped to RDFLib's parser names.
PARSERS = {"turtle": "turtle", "json-ld": "json-ld", "n-triples": "nt", "xml": "xml"}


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
