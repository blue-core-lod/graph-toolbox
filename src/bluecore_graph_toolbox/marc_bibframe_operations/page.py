"""The MARC to BIBFRAME pages (graph-toolbox #40): what their browser code is told.

Two pages share these choices:

- the form (``/marc-to-bibframe``), where a user uploads a MARC file, picks
  options and submits a job; its browser code is ``static/py/marc_to_bibframe.py``
- a job's page (``/marc-to-bibframe/jobs/<job_id>``), which the form goes to
  once a job is accepted; its browser code is ``static/py/marc_job.py``

Both talk to the routes in ``routes.py`` and nothing else.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import bluecore_airflow_common as common

from bluecore_graph_toolbox import deps
from bluecore_graph_toolbox.marc_bibframe_operations.routes import router

# The options, in the design's order, as (MarcJobSettings field, label).
OPTIONS: tuple[tuple[str, str], ...] = (
    ("duplicate_report", "Create duplicates report"),
    ("export_to_lsp", "Export to user's LSP"),
    ("dry_run", "Dry run: writes the import report, saves nothing"),
)

# What to do with a record already in Blue Core, as (policy, label).
POLICIES: tuple[tuple[str, str], ...] = (
    ("create_new", "Create as new entity"),
    ("export_only", "Do not import to Blue Core (only export to LSP)"),
    ("replace", "Replace existing entity"),
    ("skip_report", "Do nothing and report"),
)

# The marc_loader DAG refuses these until it can export to an LSP
# (blue-core-lod/bluecore-workflows#247), so the form shows them disabled.
UNAVAILABLE_OPTIONS = frozenset({"export_to_lsp"})
UNAVAILABLE_POLICIES = frozenset({"export_only"})
UNAVAILABLE_NOTE = "Not available yet"

# The DAG's own defaults: a dry run that leaves matched records alone.
DEFAULTS: dict[str, Any] = {
    "duplicate_policy": "skip_report",
    "duplicate_report": False,
    "export_to_lsp": False,
    "dry_run": True,
}


def _root(url_prefix: str) -> str:
    return f"{common.airflow_root_path()}{url_prefix}"


def form_href(url_prefix: str) -> str:
    return f"{_root(url_prefix)}/marc-to-bibframe"


def job_href(url_prefix: str) -> str:
    """Where a job's page is, less its quoted id."""
    return f"{form_href(url_prefix)}/jobs/"


def api_href(url_prefix: str) -> str:
    """Where the MARC to BIBFRAME API is, as a browser on the Toolbox reaches it."""
    return f"{_root(url_prefix)}{router.prefix}"


def run_href(job_id: str) -> str:
    """The job's DAG run in the Airflow UI, for its progress and task logs."""
    return (
        f"{common.airflow_root_path()}/dags/{deps.MARC_DAG}/runs/"
        f"{quote(job_id, safe='')}"
    )


def form_config(url_prefix: str, user_id: str) -> dict[str, Any]:
    """Everything the form's browser code needs, as JSON-safe data."""
    return {
        "user_id": user_id,
        "api": api_href(url_prefix),
        "job_href": job_href(url_prefix),
        "defaults": DEFAULTS,
        "unavailable_options": sorted(UNAVAILABLE_OPTIONS),
        "unavailable_policies": sorted(UNAVAILABLE_POLICIES),
        "unavailable_note": UNAVAILABLE_NOTE,
        "policy_labels": dict(POLICIES),
    }


def job_config(url_prefix: str, user_id: str, job_id: str) -> dict[str, Any]:
    """Everything a job page's browser code needs, as JSON-safe data."""
    return {
        "user_id": user_id,
        "api": api_href(url_prefix),
        "job_id": job_id,
        "form_href": form_href(url_prefix),
        "policy_labels": dict(POLICIES),
    }
