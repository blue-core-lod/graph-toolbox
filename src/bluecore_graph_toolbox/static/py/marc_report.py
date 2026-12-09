"""Showing a MARC to BIBFRAME job's reports on its page (graph-toolbox #40).

Runs in the browser under PyScript, next to ``marc_job.py``, which calls
``ReportView`` once the job has finished. The page fetches a report's CSV
once (``import.csv`` or ``duplicates.csv``, as the ``marc_loader`` DAG writes
them), counts its rows by status, and shows them a page of ``PAGE_SIZE`` at
a time, optionally only those with one status. The download links stay: the
table leaves out the ``003`` and ``source_uri`` columns, which the CSV has.

The functions above ``ReportView`` are plain data in, data out, and are tested
under pytest. All report text goes in with ``textContent``, never as HTML.
"""

from __future__ import annotations

import csv
import io
from typing import Any

PAGE_SIZE = 100

# The DAG's statuses, in the order they're counted; others follow, in the
# order they first appear.
STATUS_ORDER = (
    "created",
    "replaced",
    "skipped",
    "failed",
    "would create",
    "would replace",
    "would skip",
)

# The report columns the table shows, as (CSV column, heading).
COLUMNS = (
    ("record", "#"),
    ("001", "001"),
    ("title", "Title"),
    ("status", "Status"),
    ("work", "Work"),
    ("instance", "Instance"),
    ("note", "Note"),
)
# Columns holding a Blue Core URI, shown as a link.
LINKS = {"work": "Work", "instance": "Instance"}
WEB = ("http://", "https://")


def parse_report(text: str) -> list[dict[str, str]]:
    """A report's rows, as the CSV's header names them."""
    return list(csv.DictReader(io.StringIO(text)))


def statuses(rows: list[dict[str, str]]) -> list[str]:
    """The statuses in a report: the DAG's in their order, then any others."""
    seen = list(dict.fromkeys(row.get("status", "") for row in rows))
    known = [status for status in STATUS_ORDER if status in seen]
    return known + [status for status in seen if status not in STATUS_ORDER]


def status_counts(rows: list[dict[str, str]]) -> str:
    """How many rows have each status, e.g. "7 created · 1 skipped"."""
    counts: dict[str, int] = {}
    for row in rows:
        status = row.get("status", "")
        counts[status] = counts.get(status, 0) + 1
    return " · ".join(f"{counts[status]:,} {status}" for status in statuses(rows))


def filtered(rows: list[dict[str, str]], status: str) -> list[dict[str, str]]:
    """The rows with this status, or all of them for ""."""
    if not status:
        return rows
    return [row for row in rows if row.get("status") == status]


def cell(column: str, value: str) -> dict[str, Any]:
    """A table cell: its text, or for Blue Core URIs a link to each.

    The DAG separates several URIs with spaces, as for a record that converts
    to two Instances. Anything but web addresses stays text. The links have no
    target: Airflow's iframe sandbox blocks a link to another window, so they
    open in the Toolbox's frame.
    """
    uris = value.split() if column in LINKS else []
    if not uris or not all(uri.startswith(WEB) for uri in uris):
        return {"text": value, "links": []}
    label = LINKS[column]
    return {
        "text": "",
        "links": [
            {
                "text": f"{label} {number}" if len(uris) > 1 else label,
                "href": uri,
                "title": uri,
            }
            for number, uri in enumerate(uris, start=1)
        ],
    }


def page_of(rows: list[dict[str, str]], number: int) -> dict[str, Any]:
    """One page of rows, numbered from 1; out-of-range numbers are clamped."""
    if not rows:
        return {
            "rows": [],
            "number": 1,
            "has_previous": False,
            "has_next": False,
            "label": "No rows",
        }
    last_page = (len(rows) - 1) // PAGE_SIZE + 1
    number = min(max(number, 1), last_page)
    start = (number - 1) * PAGE_SIZE
    shown = rows[start : start + PAGE_SIZE]
    return {
        "rows": shown,
        "number": number,
        "has_previous": number > 1,
        "has_next": number < last_page,
        "label": f"Rows {start + 1:,}–{start + len(shown):,} of {len(rows):,}",
    }


class ReportView:
    """Shows one of a job's reports, a page at a time.

    ``reports`` is the job's list of ``{"name", "href"}``; the view offers a
    choice between them when there's more than one.
    """

    def __init__(self, document: Any, window: Any, reports: list[dict]) -> None:
        self.document = document
        self.window = window
        self.reports = {report["name"]: report["href"] for report in reports}
        self.rows: list[dict[str, str]] = []
        self.status = ""
        self.number = 1
        # Loads started; only the newest one's report is shown, since the
        # user can choose another report before the last one arrives.
        self._loads = 0
        # Event listener proxies, kept so Pyodide doesn't free them.
        self._proxies: list[Any] = []

    async def start(self) -> None:
        if "import" not in self.reports:
            return
        self._el("job-report").hidden = False
        head = self._el("report-head")
        head.replaceChildren()
        for _, heading in COLUMNS:
            cell = self.document.createElement("th")
            cell.scope = "col"
            cell.textContent = heading
            head.appendChild(cell)
        which = self._el("report-which")
        which.replaceChildren()
        for name in ("import", "duplicates"):
            if name in self.reports:
                option = self.document.createElement("option")
                option.value = name
                option.textContent = f"{name.capitalize()} report"
                which.appendChild(option)
        self._el("report-which-field").hidden = len(self.reports) < 2
        self._listen("report-which", "change", self._on_which)
        self._listen("report-status", "change", self._on_status)
        self._listen("report-previous", "click", lambda _e: self._turn(-1))
        self._listen("report-next", "click", lambda _e: self._turn(1))
        await self.load("import")

    async def load(self, name: str) -> None:
        self._loads += 1
        load = self._loads
        self._text("report-counts", "Loading the report…")
        self._el("report-table").hidden = True
        status, text = await fetch_text(self.window, self.reports[name])
        if load != self._loads:
            return
        menu = self._el("report-status")
        menu.replaceChildren()
        self.status, self.number = "", 1
        if status != 200:
            self.rows = []
            self.render()
            self._text(
                "report-counts", "Couldn't load the report. Download it instead."
            )
            return
        self.rows = parse_report(text)
        self._text("report-counts", status_counts(self.rows) or "The report is empty.")
        for value in ["", *statuses(self.rows)]:
            option = self.document.createElement("option")
            option.value = value
            option.textContent = value or "All statuses"
            menu.appendChild(option)
        self.render()

    def render(self) -> None:
        shown = page_of(filtered(self.rows, self.status), self.number)
        self.number = shown["number"]
        body = self._el("report-rows")
        body.replaceChildren()
        for row in shown["rows"]:
            tr = self.document.createElement("tr")
            for column, _ in COLUMNS:
                shown_cell = cell(column, row.get(column) or "")
                td = self.document.createElement("td")
                td.textContent = shown_cell["text"]
                for shown_link in shown_cell["links"]:
                    link = self.document.createElement("a")
                    link.className = "marc-report__link"
                    link.textContent = shown_link["text"]
                    link.href = shown_link["href"]
                    link.title = shown_link["title"]
                    td.appendChild(link)
                tr.appendChild(td)
            body.appendChild(tr)
        self._el("report-table").hidden = not shown["rows"]
        self._text("report-range", shown["label"])
        self._el("report-previous").disabled = not shown["has_previous"]
        self._el("report-next").disabled = not shown["has_next"]

    def _turn(self, step: int) -> None:
        self.number += step
        self.render()
        self._el("job-report").scrollIntoView()

    def _on_which(self, _event: Any) -> Any:
        return self.load(str(self._el("report-which").value))

    def _on_status(self, _event: Any) -> None:
        self.status = str(self._el("report-status").value)
        self.number = 1
        self.render()

    def _listen(self, element_id: str, event: str, handler: Any) -> None:
        import asyncio

        from pyodide.ffi import create_proxy

        def run(js_event: Any) -> None:
            result = handler(js_event)
            if asyncio.iscoroutine(result):
                asyncio.ensure_future(result)

        proxy = create_proxy(run)
        self._proxies.append(proxy)
        self._el(element_id).addEventListener(event, proxy)

    def _el(self, element_id: str) -> Any:
        return self.document.getElementById(element_id)

    def _text(self, element_id: str, text: str) -> None:
        self._el(element_id).textContent = text


async def fetch_text(window: Any, url: str) -> tuple[int, str]:
    """GET a URL with the browser's fetch. The status (0 if none) and the text."""
    from pyodide.ffi import JsException

    try:
        response = await window.fetch(url)
        if not response.ok:
            return response.status, ""
        return response.status, str(await response.text())
    except (OSError, JsException):
        return 0, ""
