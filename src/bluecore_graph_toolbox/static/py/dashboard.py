"""The Dashboard's Pinned searches, Saved settings and Job status (#38, #61).

Runs in the browser under PyScript, next to ``saved.py`` (the LocalStorage
adapter, #44) and ``marc_job.py`` (a MARC to BIBFRAME job's page, whose
status wording the Job status table shares). The page loads all three
through PyScript's ``files`` config and calls ``main()``. The server describes
where entries open and where jobs come from in the ``#dashboard-config`` JSON
block (see ``dashboard/page.py``).

``search_rows``, ``setting_rows`` and ``job_rows`` turn saved entries and jobs
into plain row data and are tested under pytest; ``Dashboard`` and
``JobStatus`` only put those rows on the page. All saved and fetched text goes
in with ``textContent``, never as HTML.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

import marc_job
import saved

# Shown in a table before the browser code has run, and replaced by it.
EMPTY_SEARCHES = "No pinned searches yet. Searches you pin will show here."
EMPTY_SETTINGS = "No saved settings yet. Job settings you save will show here."
NO_STORAGE = (
    "This browser isn't letting the Toolbox save anything, "
    "so there's nothing to show here."
)
EMPTY_JOBS = "No jobs yet. MARC to BIBFRAME jobs you and others run will show here."
JOBS_FAILED = "Couldn't load jobs. Reload the page to try again."
MORE_FAILED = "Couldn't load more jobs. Try again."
REFRESH_FAILED = "Couldn't check for job updates. Trying again…"
NEWER_TOOLBOX = "Saved by a newer Toolbox"

# How often the Job status table is fetched again while a job is unfinished.
JOBS_REFRESH_SECONDS = 10

# Jobs per "Show more", and the most the job API returns at once.
PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
CANT_OPEN = "Can't be opened here"


def search_rows(
    entries: list[saved.Entry], pages: dict[str, dict[str, Any]], note: str
) -> list[dict[str, Any]]:
    """Rows for the Pinned searches table, most recently changed first.

    ``href`` is None when the search can't be rerun from here, and ``note``
    then says why.
    """
    rows = []
    for entry in entries:
        page = pages.get(entry.operation, {}).get("href") if entry.supported else None
        rows.append(
            {
                "id": entry.id,
                "name": entry.name,
                "href": f"{page}?search={quote(entry.id)}" if page else None,
                "note": None if page else (note if entry.supported else CANT_OPEN),
            }
        )
    return rows


def setting_rows(
    entries: list[saved.Entry], types: dict[str, dict[str, Any]], note: str
) -> list[dict[str, Any]]:
    """Rows for the Saved settings table, most recently changed first."""
    rows = []
    for entry in entries:
        if entry.supported:
            # A type this Toolbox can save but the server didn't describe still
            # gets its own name rather than being blamed on a newer Toolbox.
            kind = types.get(entry.operation, {"label": entry.operation, "href": None})
        else:
            kind = None
        page = kind["href"] if kind else None
        rows.append(
            {
                "id": entry.id,
                "name": entry.name,
                "type": kind["label"] if kind else NEWER_TOOLBOX,
                # Stored as an ISO timestamp; the design shows the date.
                "modified": entry.modified[:10],
                "href": f"{page}?setting={quote(entry.id)}" if page else None,
                "note": None if page else (note if kind else CANT_OPEN),
            }
        )
    return rows


def job_rows(
    jobs: list[dict[str, Any]],
    user_id: str,
    policy_labels: dict[str, str],
    job_href: str,
) -> list[dict[str, Any]]:
    """Rows for the Job status table, in the API's order (newest first).

    # entities stays blank until reports count entities (#51).
    """
    rows = []
    for job in jobs:
        count = job.get("record_count")
        rows.append(
            {
                "file": job.get("filename") or "MARC file",
                "href": f"{job_href}{quote(job['job_id'], safe='')}",
                "status": marc_job.status_view(job, user_id, policy_labels, False)[
                    "status"
                ],
                "records": "—" if count is None else f"{count:,}",
                "entities": "",
                "profile": marc_job.options_summary(job.get("options"), policy_labels),
                "user": job.get("username") or "—",
            }
        )
    return rows


def any_unfinished(jobs: list[dict[str, Any]]) -> bool:
    return any(job.get("state") in marc_job.UNFINISHED for job in jobs)


class Dashboard:
    """Puts the saved entries on the page and handles Unpin."""

    def __init__(self, document: Any, store: saved.SavedStore, config: dict) -> None:
        self.document = document
        self.store = store
        self.config = config
        # One click listener on the table body handles every Unpin button, so
        # re-rendering never creates (or leaks) per-button proxies.
        self._unpin_listener: Any = None
        self._search_rows: dict[str, dict[str, Any]] = {}

    def render(self) -> None:
        self.render_searches()
        self.render_settings()

    # ---- Pinned searches ------------------------------------------------------

    def render_searches(self) -> None:
        body = self._clear("pinned-searches-rows")
        self._listen_for_unpin(body)
        self._search_rows = {}
        if not self.store.available:
            self._message_row(body, NO_STORAGE, columns=2)
            return
        rows = search_rows(
            self.store.list(saved.SEARCH),
            self.config["searches"],
            self.config["unavailable_note"],
        )
        if not rows:
            self._message_row(body, EMPTY_SEARCHES, columns=2)
        for row in rows:
            self._search_rows[row["id"]] = row
            tr = self._add(body, "tr")
            name = self._add(tr, "td")
            if row["href"]:
                self._add(name, "a", row["name"]).href = row["href"]
            else:
                self._add(name, "span", row["name"])
                self._add(name, "span", row["note"], cls="dashboard-note")
            unpin_cell = self._add(tr, "td", cls="dashboard-table__action")
            button = self._add(unpin_cell, "button", cls="dashboard-unpin")
            button.type = "button"
            button.setAttribute("aria-label", f"Unpin {row['name']}")
            button.setAttribute("data-entry-id", row["id"])
            button.appendChild(self._icon("dashboard-pin-icon"))

    def _listen_for_unpin(self, body: Any) -> None:
        if self._unpin_listener is not None:
            return
        from pyodide.ffi import create_proxy

        self._unpin_listener = create_proxy(self._on_rows_click)
        body.addEventListener("click", self._unpin_listener)

    def _on_rows_click(self, event: Any) -> None:
        button = event.target.closest(".dashboard-unpin")
        # No match is JavaScript null, which Pyodide passes on as JsNull (falsy),
        # not None.
        if not button:
            return
        row = self._search_rows.get(button.getAttribute("data-entry-id"))
        if row is not None:
            self._unpin(row)

    def _unpin(self, row: dict[str, Any]) -> None:
        try:
            removed = self.store.delete(saved.SEARCH, row["id"])
        except saved.StorageError as error:
            self._status("pinned-searches-status", str(error))
            return
        # Re-render either way: if it was already gone (e.g. unpinned in another
        # tab) the list here is stale.
        self.render_searches()
        if removed:
            self._status("pinned-searches-status", f"Unpinned {row['name']}.")
        else:
            self._status(
                "pinned-searches-status", f"{row['name']} was already unpinned."
            )

    # ---- Saved settings -------------------------------------------------------

    def render_settings(self) -> None:
        body = self._clear("saved-settings-rows")
        if not self.store.available:
            self._message_row(body, NO_STORAGE, columns=4)
            return
        rows = setting_rows(
            self.store.list(saved.SETTING),
            self.config["settings"],
            self.config["unavailable_note"],
        )
        if not rows:
            self._message_row(body, EMPTY_SETTINGS, columns=4)
        for row in rows:
            tr = self._add(body, "tr")
            self._add(tr, "td", row["name"])
            self._add(tr, "td", row["type"])
            self._add(tr, "td", row["modified"])
            action = self._add(tr, "td", cls="dashboard-table__action")
            if row["href"]:
                link = self._add(action, "a", "Use this setting", cls="toolbox-button")
                link.href = row["href"]
            else:
                button = self._add(
                    action, "span", "Use this setting", cls="toolbox-button"
                )
                button.setAttribute("aria-disabled", "true")
                self._add(action, "span", row["note"], cls="dashboard-note")

    # ---- DOM helpers ----------------------------------------------------------

    def _add(self, parent: Any, tag: str, text: str | None = None, cls: str = ""):
        element = self.document.createElement(tag)
        if text is not None:
            element.textContent = text
        if cls:
            element.className = cls
        parent.appendChild(element)
        return element

    def _clear(self, element_id: str) -> Any:
        body = self.document.getElementById(element_id)
        body.replaceChildren()
        return body

    def _message_row(self, body: Any, text: str, columns: int) -> None:
        cell = self._add(self._add(body, "tr"), "td", text, cls="dashboard-empty")
        cell.colSpan = columns

    def _icon(self, template_id: str) -> Any:
        template = self.document.getElementById(template_id)
        return template.content.firstElementChild.cloneNode(True)

    def _status(self, element_id: str, text: str) -> None:
        self.document.getElementById(element_id).textContent = text


# A job API answer that a newer request has overtaken.
_STALE = object()


class JobStatus:
    """Fills the Job status table from the job API, and keeps it up to date."""

    def __init__(self, document: Any, window: Any, config: dict) -> None:
        self.document = document
        self.window = window
        self.config = config
        # The pages shown so far, all fetched again on each refresh.
        self.limit = PAGE_SIZE
        self.next_cursor: str | None = None
        self.jobs: list[dict[str, Any]] = []
        # Requests sent; only the newest one's answer is shown, since a slow
        # refresh can land after a later Show more.
        self._sent = 0
        # Refreshes in a row that failed, to wait longer before the next.
        self.failures = 0
        self._more_listener: Any = None

    async def start(self) -> None:
        from pyodide.ffi import create_proxy

        self._more_listener = create_proxy(
            lambda _event: asyncio.ensure_future(self.show_more())
        )
        self._el("job-status-more").addEventListener("click", self._more_listener)
        while True:
            jobs = await self.refresh()
            if jobs is None or not any_unfinished(jobs):
                return
            await asyncio.sleep(marc_job.backoff(JOBS_REFRESH_SECONDS, self.failures))

    async def refresh(self) -> list[dict[str, Any]] | None:
        """Fetch and show the jobs; None if the first load failed.

        A later failure keeps the rows shown and says so; the next refresh
        tries again.
        """
        first = self._sent == 0
        body = await self._fetch_jobs()
        if body is _STALE:
            return self.jobs
        if body is None:
            if first:
                self._message(JOBS_FAILED)
                return None
            self.failures += 1
            self._status(REFRESH_FAILED)
            return self.jobs
        if self.failures:
            self.failures = 0
            self._status("")
        return self._show(body)

    async def show_more(self) -> None:
        """Show the next page too. A failure leaves the rows shown as they were."""
        if not self.next_cursor or self.limit >= MAX_PAGE_SIZE:
            return
        self.limit += PAGE_SIZE
        body = await self._fetch_jobs()
        if body is _STALE:
            return
        if body is None:
            self.limit -= PAGE_SIZE
            self._status(MORE_FAILED)
            return
        self._status("")
        self._show(body)

    async def _fetch_jobs(self) -> Any:
        """The API's answer for ``self.limit`` jobs: None if it failed, or
        ``_STALE`` if a newer request has been sent since."""
        self._sent += 1
        sent = self._sent
        status, body = await marc_job.fetch_json(
            self.window, f"{self.config['jobs']['api']}/jobs?limit={self.limit}"
        )
        if sent != self._sent:
            return _STALE
        if status != 200 or not isinstance(body, dict):
            return None
        return body

    def _show(self, body: dict[str, Any]) -> list[dict[str, Any]]:
        self.jobs = body.get("jobs") or []
        self.render(self.jobs)
        self.next_cursor = body.get("next_cursor")
        self._el("job-status-more").hidden = (
            not self.next_cursor or self.limit >= MAX_PAGE_SIZE
        )
        return self.jobs

    def render(self, jobs: list[dict[str, Any]]) -> None:
        body = self.document.getElementById("job-status-rows")
        body.replaceChildren()
        if not jobs:
            self._message(EMPTY_JOBS)
            return
        rows = job_rows(
            jobs,
            self.config["user_id"],
            self.config["jobs"]["policy_labels"],
            self.config["jobs"]["job_href"],
        )
        for row in rows:
            tr = self.document.createElement("tr")
            file_cell = self.document.createElement("td")
            link = self.document.createElement("a")
            link.textContent = row["file"]
            link.href = row["href"]
            file_cell.appendChild(link)
            tr.appendChild(file_cell)
            for key, cls in [
                ("status", ""),
                ("records", "dashboard-table__number"),
                ("entities", "dashboard-table__number"),
                ("profile", ""),
                ("user", ""),
            ]:
                cell = self.document.createElement("td")
                cell.textContent = row[key]
                if cls:
                    cell.className = cls
                tr.appendChild(cell)
            body.appendChild(tr)

    def _message(self, text: str) -> None:
        body = self.document.getElementById("job-status-rows")
        body.replaceChildren()
        row = self.document.createElement("tr")
        cell = self.document.createElement("td")
        cell.textContent = text
        cell.className = "dashboard-empty"
        cell.colSpan = 6
        row.appendChild(cell)
        body.appendChild(row)

    def _status(self, text: str) -> None:
        self._el("job-status-status").textContent = text

    def _el(self, element_id: str) -> Any:
        return self.document.getElementById(element_id)


def main() -> None:
    """Fill in the Dashboard from this browser's saved entries and the job API."""
    import js
    from pyscript import document

    config = json.loads(document.getElementById("dashboard-config").textContent)
    Dashboard(document, saved.open_store(config["user_id"]), config).render()
    asyncio.ensure_future(JobStatus(document, js, config).start())
