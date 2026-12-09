"""A MARC to BIBFRAME job's page (graph-toolbox #40).

Runs in the browser under PyScript. The page loads it through PyScript's
``files`` config and calls ``main()``; the server gives only the job's id and
where things are, in the ``#marc-job-config`` JSON block (see
``marc_bibframe_operations/page.py``).

The page fetches the job from ``GET /jobs/{id}`` and fetches it again every
``POLL_SECONDS`` until it finishes, waiting longer after each failed check
(see ``backoff``). The job's owner can cancel it while it runs, and run it
again (back through the form) once it has finished.

``status_view`` turns a job into what the page shows, and is tested under
pytest; ``JobPage`` only puts it on the page. All text goes in with
``textContent``, never as HTML.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

POLL_SECONDS = 5
# The longest wait between checks, however many have failed.
MAX_POLL_SECONDS = 60
UNFINISHED = frozenset({"queued", "running"})

# Set by the form when saving its settings failed, for this page to show.
SAVE_ERROR_KEY = "marc-save-error"

POLL_FAILED = "Couldn't check the job. Trying again…"

SOME_FAILED = (
    "Some records weren't loaded; the import report says why. "
    "The other records were saved."
)
SOME_FAILED_DRY_RUN = (
    "Some records couldn't be loaded; the import report says why. "
    "It was a dry run, so nothing was saved."
)
STOPPED = (
    "Stopped before it finished. There's no import report; "
    "any records it had already loaded stay saved."
)
CANCELLED = "Cancelling stops the load. Records already saved stay saved."


def options_summary(options: object, policy_labels: dict[str, str]) -> str:
    """A job's options in words, as the job page and the Dashboard show them.

    "—" for a run the Toolbox didn't start, which has no options.
    """
    if not isinstance(options, dict):
        return "—"
    parts = ["Dry run"] if options.get("dry_run") else []
    policy = options.get("duplicate_policy")
    parts.append(policy_labels.get(policy, str(policy)))
    if options.get("duplicate_report"):
        parts.append("Duplicates report")
    return " · ".join(parts)


def _yes_no(value: object) -> str:
    return "Yes" if value else "No"


def _details(
    job: dict[str, Any], started_by: str, policy_labels: dict[str, str]
) -> list[list[str]]:
    """The job's file and options, one [label, value] row each."""
    count = job.get("record_count")
    rows = [
        ["File", job.get("filename") or "MARC file"],
        ["Records", "unknown" if count is None else f"{count:,}"],
    ]
    options = job.get("options")
    if isinstance(options, dict):
        policy = options.get("duplicate_policy")
        rows += [
            ["Dry run", _yes_no(options.get("dry_run"))],
            [
                "When duplicate found in Blue Core",
                policy_labels.get(policy, str(policy)),
            ],
            ["Duplicates report", _yes_no(options.get("duplicate_report"))],
            ["Export to user's LSP", _yes_no(options.get("export_to_lsp"))],
        ]
    rows += [["Started by", started_by], ["Job ID", job.get("job_id", "")]]
    return rows


def _status(job: dict[str, Any], cancelled_here: bool) -> tuple[str, str | None]:
    state = job.get("state")
    options = job.get("options")
    dry_run = isinstance(options, dict) and bool(options.get("dry_run"))
    if cancelled_here:
        return "Cancelled", CANCELLED
    if state == "queued":
        return "Queued", None
    if state == "running":
        return "Running…", None
    if state == "success":
        return ("Finished (dry run, nothing saved)" if dry_run else "Finished"), None
    if state == "failed":
        names = {report.get("name") for report in job.get("reports") or []}
        if "import" not in names:
            return "Stopped", STOPPED
        return "Failed", SOME_FAILED_DRY_RUN if dry_run else SOME_FAILED
    return str(state).capitalize(), None


def status_view(
    job: dict[str, Any],
    user_id: str,
    policy_labels: dict[str, str],
    cancelled_here: bool,
) -> dict[str, Any]:
    """What the page shows for a job, as plain data.

    The API reports a cancelled run as ``failed``, so it reads as Cancelled
    only on the page that cancelled it; anywhere else it reads as Stopped.
    """
    owner = job.get("user_uid") == user_id
    unfinished = job.get("state") in UNFINISHED
    status, message = _status(job, cancelled_here)
    started_by = job.get("username") or ("you" if owner else "another user")
    filename = job.get("filename")
    reports = [
        {
            "text": f"Download {report['name']} report for {filename or 'this job'}",
            "href": report["href"],
        }
        for report in job.get("reports") or []
    ]
    return {
        "details": _details(job, started_by, policy_labels),
        # [label, ISO timestamp] for the times the API knows, shown in the
        # browser's locale.
        "times": [
            [label, job[key]]
            for label, key in (
                ("Queued", "queued_at"),
                ("Started", "started_at"),
                ("Finished", "ended_at"),
            )
            if job.get(key)
        ],
        "status": status,
        "message": message,
        "can_cancel": owner and unfinished and not cancelled_here,
        "can_run_again": owner and not unfinished,
        "reports": reports,
    }


def backoff(seconds: float, failures: int) -> float:
    """How long to wait before asking again: ``seconds``, doubled for each
    failure in a row, up to ``MAX_POLL_SECONDS``."""
    return min(seconds * 2**failures, MAX_POLL_SECONDS)


def job_api_url(api: str, job_id: str, *parts: str) -> str:
    """The API URL for a job, or one of its actions, with its id quoted."""
    return "/".join([f"{api}/jobs", quote(job_id, safe=""), *parts])


class JobPage:
    """Shows one job and keeps it up to date."""

    def __init__(self, document: Any, window: Any, config: dict) -> None:
        self.document = document
        self.window = window
        self.config = config
        self.cancelled_here = False
        self.job: dict[str, Any] | None = None
        # Checks in a row that failed.
        self.failures = 0
        # Event listener proxies, kept so Pyodide doesn't free them.
        self._proxies: list[Any] = []

    async def start(self) -> None:
        self._show_save_error()
        self._listen("job-cancel", "click", self.on_cancel)
        self._el("job-run-again").href = (
            f"{self.config['form_href']}?from_job="
            f"{quote(self.config['job_id'], safe='')}"
        )
        while True:
            if not await self.refresh():
                return
            if self.job is not None and self.job.get("state") not in UNFINISHED:
                await self.show_report()
                return
            await asyncio.sleep(backoff(POLL_SECONDS, self.failures))

    async def show_report(self) -> None:
        """Show the finished job's reports on the page (marc_report.py)."""
        import marc_report

        await marc_report.ReportView(
            self.document, self.window, self.job.get("reports") or []
        ).start()

    async def refresh(self) -> bool:
        """Fetch the job and show it. False once there's no point asking again."""
        status, body = await self._fetch(
            job_api_url(self.config["api"], self.config["job_id"])
        )
        if status in (401, 403, 404):
            self._text("job-status", _error(body, "This job couldn't be found."))
            return False
        if status != 200 or not isinstance(body, dict):
            self.failures += 1
            self._text("job-poll-status", POLL_FAILED)
            return True
        self.failures = 0
        self._text("job-poll-status", "")
        self.job = body
        self.render()
        return True

    def render(self) -> None:
        shown = status_view(
            self.job,
            self.config["user_id"],
            self.config["policy_labels"],
            self.cancelled_here,
        )
        details = self._el("job-details")
        details.replaceChildren()
        rows = (
            shown["details"][:-1]
            + [
                [label, self.window.Date.new(when).toLocaleString()]
                for label, when in shown["times"]
            ]
            + shown["details"][-1:]
        )
        for label, value in rows:
            row = self.document.createElement("div")
            term = self.document.createElement("dt")
            term.textContent = label
            description = self.document.createElement("dd")
            description.textContent = value
            row.appendChild(term)
            row.appendChild(description)
            details.appendChild(row)
        self._text("job-status", f"Status: {shown['status']}")
        self._text("job-message", shown["message"] or "")
        self._el("job-cancel").hidden = not shown["can_cancel"]
        self._el("job-run-again").hidden = not shown["can_run_again"]
        reports = self._el("job-reports")
        reports.replaceChildren()
        for report in shown["reports"]:
            item = self.document.createElement("li")
            link = self.document.createElement("a")
            link.textContent = report["text"]
            link.href = report["href"]
            item.appendChild(link)
            reports.appendChild(item)

    async def on_cancel(self, _event: Any) -> None:
        button = self._el("job-cancel")
        button.disabled = True
        status, body = await self._fetch(
            job_api_url(self.config["api"], self.config["job_id"], "cancel"),
            method="POST",
        )
        button.disabled = False
        if status != 200 or not isinstance(body, dict):
            self._text("job-message", _error(body, "The job couldn't be cancelled."))
            return
        # A run that had already finished comes back as it was.
        self.cancelled_here = body.get("state") == "failed" and (
            self.job is None or self.job.get("state") in UNFINISHED
        )
        self.job = body
        self.render()

    def _show_save_error(self) -> None:
        try:
            storage = self.window.sessionStorage
            error = storage.getItem(SAVE_ERROR_KEY)
            storage.removeItem(SAVE_ERROR_KEY)
        except _BROWSER_ERRORS:
            return
        if error:
            self._text("job-save-error", f"Your settings weren't saved: {error}")

    async def _fetch(self, url: str, method: str = "GET") -> tuple[int, Any]:
        return await fetch_json(self.window, url, method)

    def _listen(self, element_id: str, event: str, handler: Any) -> None:
        from pyodide.ffi import create_proxy

        def run(js_event: Any) -> None:
            asyncio.ensure_future(handler(js_event))

        proxy = create_proxy(run)
        self._proxies.append(proxy)
        self._el(element_id).addEventListener(event, proxy)

    def _el(self, element_id: str) -> Any:
        return self.document.getElementById(element_id)

    def _text(self, element_id: str, text: str) -> None:
        self._el(element_id).textContent = text


async def fetch_json(window: Any, url: str, method: str = "GET") -> tuple[int, Any]:
    """Call the API. Returns the status (0 if no response) and the JSON body.

    Uses the browser's fetch, as the form does (see marc_to_bibframe.py), not
    pyodide.http.pyfetch.
    """
    options = window.Object.new()
    options.method = method
    try:
        response = await window.fetch(url, options)
    except _BROWSER_ERRORS:
        return 0, None
    try:
        result = await response.json()
    except (ValueError, *_BROWSER_ERRORS):
        return response.status, None
    return response.status, result.to_py() if hasattr(result, "to_py") else result


def _error(body: object, fallback: str) -> str:
    """The API's message from an error body, or ``fallback``."""
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        message = body["error"].get("message")
        if isinstance(message, str) and message:
            return message
    return fallback


try:
    # Pyodide raises JavaScript errors (a failed fetch, blocked storage) as
    # JsException.
    from pyodide.ffi import JsException

    _BROWSER_ERRORS: tuple[type[BaseException], ...] = (OSError, JsException)
except ImportError:
    # Outside the browser, as under pytest.
    _BROWSER_ERRORS = (OSError,)


def main() -> None:
    """Show the job and keep it up to date."""
    import js
    from pyscript import document

    config = json.loads(document.getElementById("marc-job-config").textContent)
    asyncio.ensure_future(JobPage(document, js, config).start())
