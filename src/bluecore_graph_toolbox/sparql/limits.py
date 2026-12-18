"""Limits and choices for the Toolbox SPARQL application (graph-toolbox #54).

The server enforces some of these limits and the browser enforces the rest.
``GET /sparql/config`` sends them all to the page, so the page never has its
own copy of a number. To change a limit, change it here.
"""

from __future__ import annotations

# Search, enforced by the server. Blue Core allows up to 100 results per
# page, and the Toolbox allows fewer so each page loads quickly.
SEARCH_PER_PAGE = 10
MAX_SEARCH_PER_PAGE = 50

# The most RDF the server passes through for one resource. Anything larger
# gets a 413.
MAX_RDF_BYTES = 5 * 1024**2

# The local graph, enforced by the browser. Pyodide runs in a single tab,
# so these keep a query from using up that tab's memory.
MAX_GRAPH_RESOURCES = 200
MAX_GRAPH_TRIPLES = 500_000
QUERY_TIMEOUT_SECONDS = 60
MAX_RESULT_ROWS = 10_000

# Bulk-update CSV uploads, enforced by the server. The URI limit is a copy of
# the bulk_update DAG's default MAX_RESOURCES in bluecore-workflows.
# A deployment that sets BLUECORE_BULK_UPDATE_MAX in bluecore-workflows
# should keep the two in step, or the Toolbox will accept files the DAG rejects
# (or the reverse).
BULK_UPDATE_SUFFIXES = frozenset({".csv"})
MAX_BULK_UPDATE_BYTES = 1024**2
MAX_BULK_UPDATE_URIS = 1000

# The RDF formats the page can ask for, mapping the Toolbox's names to
# Blue Core's ``format`` values. The Toolbox uses the media-type names that
# RDFLib's parser takes, and Blue Core uses file extensions.
RDF_FORMATS = {"turtle": "ttl", "json-ld": "jsonld", "n-triples": "nt", "xml": "rdf"}

# The kinds of Blue Core resource that search returns and the page can load.
ENTITY_KINDS = ("works", "instances", "hubs")
