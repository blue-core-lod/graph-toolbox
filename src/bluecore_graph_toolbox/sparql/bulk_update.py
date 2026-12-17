"""Bulk-update input checks for the SPARQL application (graph-toolbox #54).

The bulk_update DAG in bluecore-workflows applies one SPARQL UPDATE to each
resource listed in a CSV. These functions check a submission before the
Toolbox starts a run, so a mistake shows up on the form instead of failing
the run later. ``POST /sparql/bulk-update`` calls them in order.
"""

from __future__ import annotations

import csv
import hashlib
import pathlib
import uuid
from typing import Any

from bluecore_airflow_common.integration.errors import InvalidInput
from pydantic import UUID4, BaseModel, Field

from bluecore_graph_toolbox.sparql.limits import ENTITY_KINDS, MAX_BULK_UPDATE_URIS

# The column the DAG reads URIs from. It matches the header in any case.
URI_COLUMN = "uri"

# Every bulk-update run the Toolbox starts has an ID with this prefix, so the
# run list can ask Airflow for the Toolbox's runs only.
RUN_ID_PREFIX = "toolbox__bulk_update__"

# The most of a bad value an error message quotes back.
_QUOTE_LIMIT = 100


class CsvRejected(InvalidInput):
    """A bulk-update CSV that the DAG would refuse.

    Like common's ``QueryRejected``, it returns the reason, because the
    caller needs it to fix their own file. The reason quotes only their file.
    """

    code = "csv_rejected"
    message = "The CSV can't be used in a bulk update"

    def public_message(self) -> str:
        return str(self)


class BulkUpdateRequest(BaseModel):
    """The form fields sent with a bulk-update CSV."""

    query: str
    # Made by the browser when the form opens, so a retried submission gets
    # the same run ID and Airflow refuses to start it twice.
    submission_id: UUID4
    dry_run: bool = True
    # Left out of the conf when it's not set, so the DAG uses its own default.
    batch_size: int | None = Field(None, ge=1, le=1000)


def read_uri_csv(path: pathlib.Path, public_url: str) -> list[str]:
    """The resource URIs in a bulk-update CSV, in file order.

    It reads the file the way the DAG does: the first row is a header that
    names a ``uri`` column, in any case, and rows with no URI are skipped. It
    is stricter than the DAG in two ways. Every URI must be a Work, Instance
    or Hub in this Blue Core, and a repeated URI is an error rather than being
    dropped, so the file someone checks is the file that runs.
    """
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            return _read_uris(csv.DictReader(fh), public_url)
    except UnicodeDecodeError:
        raise CsvRejected("The CSV isn't UTF-8 text") from None
    except csv.Error as exc:
        raise CsvRejected(f"The CSV can't be read: {exc}") from None


def _read_uris(reader: csv.DictReader[str], public_url: str) -> list[str]:
    columns = {name.strip().lower(): name for name in reader.fieldnames or [] if name}
    if URI_COLUMN not in columns:
        raise CsvRejected(f"The first row must name a {URI_COLUMN} column")
    column = columns[URI_COLUMN]

    lines: dict[str, int] = {}
    for row in reader:
        # line_num is the file line a spreadsheet shows, header included.
        line = reader.line_num
        value = (row.get(column) or "").strip()
        if not value:
            continue
        if not is_resource_uri(value, public_url):
            raise CsvRejected(
                f"Line {line}: {_quote(value)} isn't a Work, Instance or Hub URI "
                f"in {public_url}"
            )
        if value in lines:
            raise CsvRejected(f"Line {line}: {value} repeats line {lines[value]}")
        lines[value] = line
        if len(lines) > MAX_BULK_UPDATE_URIS:
            raise CsvRejected(f"The CSV lists more than {MAX_BULK_UPDATE_URIS:,} URIs")

    if not lines:
        raise CsvRejected("The CSV lists no URIs")
    return list(lines)


def is_resource_uri(value: str, public_url: str) -> bool:
    """Whether a value is ``<public_url>/<kind>/<uuid>``, written as Blue Core does.

    The DAG looks resources up by their exact URI, so an uppercase UUID or
    one without hyphens would match nothing. Those are refused here.
    """
    prefix = f"{public_url}/"
    if not value.startswith(prefix):
        return False
    kind, _, resource_id = value.removeprefix(prefix).partition("/")
    try:
        return kind in ENTITY_KINDS and str(uuid.UUID(resource_id)) == resource_id
    except ValueError:
        return False


def run_id(user_uid: str, submission_id: uuid.UUID) -> str:
    """The run ID for one submission, the same every time it's sent.

    It hashes the user too, so one user can't guess another's run ID from a
    submission ID.
    """
    digest = hashlib.sha256(f"{user_uid}\n{submission_id}".encode()).hexdigest()
    return f"{RUN_ID_PREFIX}{digest[:24]}"


def dag_conf(
    user_uid: str, csv_path: pathlib.Path, uri_count: int, request: BulkUpdateRequest
) -> dict[str, Any]:
    """The ``conf`` a ``bulk_update`` run is started with.

    ``file``, ``query``, ``dry_run`` and ``batch_size`` are the DAG's params.
    ``user_uid`` is what the DAG records as the editor, and what the status
    and cancel routes check ownership against. ``resource_count`` is for the
    run list; the DAG doesn't need it.
    """
    conf: dict[str, Any] = {
        "file": str(csv_path),
        "query": request.query,
        "dry_run": request.dry_run,
        "user_uid": user_uid,
        "resource_count": uri_count,
    }
    if request.batch_size is not None:
        conf["batch_size"] = request.batch_size
    return conf


def _quote(value: str) -> str:
    if len(value) <= _QUOTE_LIMIT:
        return value
    return f"{value[:_QUOTE_LIMIT]}…"
