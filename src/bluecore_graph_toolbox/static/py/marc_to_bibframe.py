"""The MARC to BIBFRAME form (graph-toolbox #40).

Runs in the browser under PyScript, next to ``saved.py`` (the LocalStorage
adapter, #44). The page loads both through PyScript's ``files`` config and
calls ``main()``; the server describes the API and the choices in the
``#marc-form-config`` JSON block (see ``marc_bibframe_operations/page.py``).

The form can start from:

- the defaults
- a saved setting: ``?setting=<id>``, from the Dashboard's "Use this setting"
- a job's options and file: ``?from_job=<job_id>``, from a job page's Run again

Choosing a file uploads it at once. Submit asks for confirmation, starts the
job, saves the settings if asked, and opens the new job's page.

The functions above ``MarcForm`` are plain data in, data out, and are tested
under pytest; ``MarcForm`` only connects them to the page. All text goes in
with ``textContent``, never as HTML.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

import saved

# The saved.py operation for this form's settings.
SETTING_OPERATION = "marc-to-bibframe"

POLICIES = frozenset({"create_new", "export_only", "replace", "skip_report"})
FLAGS = ("duplicate_report", "export_to_lsp", "dry_run")

# How a note names a choice that isn't available.
NAMES = {
    "export_to_lsp": "Export to user's LSP",
    "export_only": "Do not import to Blue Core",
    "skip_report": "Do nothing and report",
}

# What happens to a record already in Blue Core, as the confirmation says it.
OUTCOMES = {
    "create_new": "loaded again as new entities",
    "replace": "replaced, keeping their URIs",
    "skip_report": "left alone and reported",
}

UNREADABLE = "This saved setting couldn't be read, so the defaults are shown."
NOT_FOUND = "That saved setting isn't in this browser, so the defaults are shown."
CHOOSE_AGAIN = "Choose the MARC file again to run this job's options."
UPLOAD_GONE = "The file from that job is no longer here. Choose the MARC file again."
CHECKING = "Checking records…"

# What can change the staged file, so is disabled while a request is out.
FILE_CONTROLS = ("marc-file", "upload-clear", "form-cancel")


def _valid(payload: object) -> bool:
    return (
        isinstance(payload, dict)
        and payload.get("duplicate_policy") in POLICIES
        and all(isinstance(payload.get(flag), bool) for flag in FLAGS)
    )


def _settings_of(payload: dict[str, Any]) -> dict[str, Any]:
    return {name: payload[name] for name in ("duplicate_policy", *FLAGS)}


def _available(
    settings: dict[str, Any],
    defaults: dict[str, Any],
    unavailable_options: list[str],
    unavailable_policies: list[str],
) -> tuple[dict[str, Any], list[str]]:
    """Settings with anything unavailable turned off, and a note for each."""
    settings = dict(settings)
    notes = []
    for option in unavailable_options:
        if settings.get(option):
            settings[option] = False
            name = NAMES.get(option, option)
            notes.append(f"{name} isn't available yet, so it was left off.")
    policy = settings["duplicate_policy"]
    if policy in unavailable_policies:
        chosen = defaults["duplicate_policy"]
        settings["duplicate_policy"] = chosen
        notes.append(
            f"{NAMES.get(policy, policy)} isn't available yet, "
            f"so {NAMES.get(chosen, chosen)} was chosen."
        )
    return settings, notes


def settings_from_payload(
    payload: object,
    defaults: dict[str, Any],
    unavailable_options: list[str],
    unavailable_policies: list[str],
) -> tuple[dict[str, Any], list[str]]:
    """The form's settings from a saved payload, and notes for the user.

    A payload that isn't four settings of the right types gives the defaults:
    LocalStorage can hold anything, including an older Toolbox's entries.
    """
    if not _valid(payload):
        return dict(defaults), [UNREADABLE]
    return _available(
        _settings_of(payload), defaults, unavailable_options, unavailable_policies
    )


def settings_from_job(
    job: dict[str, Any],
    user_id: str,
    defaults: dict[str, Any],
    unavailable_options: list[str],
    unavailable_policies: list[str],
) -> tuple[dict[str, Any], dict[str, Any] | None, list[str]]:
    """A job's settings, the upload to stage again, and notes, for Run again.

    Only the job's owner can submit its upload again, since uploads are kept
    per user; anyone else gets the options and chooses the file.
    """
    options = job.get("options")
    settings = _settings_of(options) if _valid(options) else dict(defaults)
    settings, notes = _available(
        settings, defaults, unavailable_options, unavailable_policies
    )
    if job.get("user_uid") == user_id and job.get("upload_id"):
        staged = {
            "upload_id": job["upload_id"],
            "filename": job.get("filename"),
            "record_count": job.get("record_count"),
            "from_job": True,
        }
    else:
        staged = None
        notes.append(CHOOSE_AGAIN)
    return settings, staged, notes


def job_request(settings: dict[str, Any], upload_id: str) -> dict[str, Any]:
    """The body for ``POST /jobs``, confirming the chosen policy."""
    return {
        **settings,
        "upload_id": upload_id,
        "confirmed_policy": settings["duplicate_policy"],
    }


def records(count: int | None) -> str:
    """ "3,657 records", "1 record", or "its records" when the count isn't known."""
    if count is None:
        return "its records"
    return f"{count:,} record{'' if count == 1 else 's'}"


def confirmation_text(
    settings: dict[str, Any],
    filename: str | None,
    record_count: int | None,
    policy_labels: dict[str, str],
) -> str:
    """What submitting will do, in words, for the confirmation dialog."""
    policy = settings["duplicate_policy"]
    outcome = OUTCOMES.get(policy, policy_labels.get(policy, policy))
    saving = (
        "Dry run: nothing will be saved."
        if settings["dry_run"]
        else "This will save to Blue Core."
    )
    return (
        f"Load {records(record_count)} from {filename or 'the MARC file'}. "
        f"Records already in Blue Core: {outcome}. {saving}"
    )


def error_message(body: object, fallback: str) -> str:
    """The API's message from an error body, or ``fallback``.

    The Toolbox's own errors are ``{"error": {"message"}}``; a request FastAPI
    or Airflow refuses before it reaches the Toolbox has a ``detail`` string.
    """
    if isinstance(body, dict):
        error = body.get("error")
        message = (
            error.get("message") if isinstance(error, dict) else body.get("detail")
        )
        if isinstance(message, str) and message:
            return message
    return fallback


def deletes_upload_on_clear(staged: dict[str, Any]) -> bool:
    """Whether clearing the file deletes the upload: not when a job used it."""
    return not staged.get("from_job")


class NoResponse:
    """Stands in for the response to a request the browser couldn't send."""

    ok = False
    status = 0


class MarcForm:
    """Connects the form's elements to the API and the saved settings."""

    def __init__(
        self, document: Any, window: Any, store: saved.SavedStore, config: dict
    ) -> None:
        self.document = document
        self.window = window
        self.store = store
        self.config = config
        # The upload Submit will use: upload_id, filename, record_count, from_job.
        self.staged: dict[str, Any] | None = None
        # The saved setting this form was opened from, which saving updates.
        self.setting_id: str | None = None
        self.busy = False
        # Event listener proxies, kept so Pyodide doesn't free them.
        self._proxies: list[Any] = []

    # ---- Starting -------------------------------------------------------------

    async def start(self) -> None:
        self._listen("marc-file", "change", self.on_file)
        self._listen("upload-clear", "click", self.on_clear)
        self._listen("form-cancel", "click", self.on_cancel)
        self._listen("marc-form", "submit", self.on_submit)
        self._listen("confirm-ok", "click", self.on_confirm)
        self._listen("confirm-back", "click", self.on_back)
        params = self.window.URLSearchParams.new(self.window.location.search)
        setting_id, job_id = params.get("setting"), params.get("from_job")
        # A missing parameter is JavaScript null, which Pyodide passes on as
        # JsNull (falsy), not None.
        if setting_id:
            self.restore_setting(str(setting_id))
        elif job_id:
            await self.restore_job(str(job_id))
        self._update_submit()

    def restore_setting(self, setting_id: str) -> None:
        entry = self.store.get(saved.SETTING, setting_id)
        if entry is None or entry.operation != SETTING_OPERATION:
            self._notes([NOT_FOUND])
            return
        settings, notes = self._from_payload(entry.payload)
        self._set_settings(settings)
        self._notes(notes)
        if UNREADABLE not in notes:
            self.setting_id = entry.id
            self._el("save-settings").checked = True
            self._el("save-name").value = entry.name

    async def restore_job(self, job_id: str) -> None:
        self._set_busy(True)
        try:
            response, body = await self._fetch(f"/jobs/{quote(job_id, safe='')}")
            if not response.ok:
                self._notes([error_message(body, "That job couldn't be found.")])
                return
            settings, staged, notes = settings_from_job(
                body,
                self.config["user_id"],
                self.config["defaults"],
                self.config["unavailable_options"],
                self.config["unavailable_policies"],
            )
            if staged is not None and not await self._upload_exists(
                staged["upload_id"]
            ):
                staged = None
                notes.append(UPLOAD_GONE)
        finally:
            self._set_busy(False)
        self._set_settings(settings)
        self._notes(notes)
        if staged is not None:
            self._show_upload(staged, preview=None)

    # ---- The file -------------------------------------------------------------

    async def on_file(self, _event: Any) -> None:
        files = self._el("marc-file").files
        if not files.length:
            return
        self._set_busy(True)
        try:
            await self._discard_upload()
            form_data = self.window.FormData.new()
            form_data.append("file", files.item(0))
            self._text("upload-status", CHECKING)
            response, body = await self._fetch(
                "/uploads", method="POST", body=form_data
            )
        finally:
            self._set_busy(False)
        if not response.ok:
            self._el("marc-file").value = ""
            self._text(
                "upload-status", error_message(body, "That file couldn't be uploaded.")
            )
            self._update_submit()
            return
        self._text("upload-status", "")
        self._show_upload(
            {
                "upload_id": body["upload_id"],
                "filename": body["filename"],
                "record_count": body["record_count"],
                "from_job": False,
            },
            preview=body["preview_marcxml"],
        )

    async def on_clear(self, _event: Any) -> None:
        await self._discard_upload()
        self._el("marc-file").value = ""

    async def on_cancel(self, _event: Any) -> None:
        await self.on_clear(None)
        self._set_settings(self.config["defaults"])
        self.setting_id = None
        self._el("save-settings").checked = False
        self._el("save-name").value = ""
        self._notes([])
        self._text("form-status", "")
        self._text("upload-status", "")

    async def _discard_upload(self) -> None:
        staged = self.staged
        self._show_upload(None, preview=None)
        if staged and deletes_upload_on_clear(staged):
            # Best effort: an upload left behind does no harm.
            await self._fetch(
                f"/uploads/{quote(staged['upload_id'], safe='')}", method="DELETE"
            )

    def _show_upload(self, staged: dict[str, Any] | None, preview: str | None) -> None:
        self.staged = staged
        self._el("upload-clear").hidden = staged is None
        section = self._el("upload-preview-section")
        if staged is None:
            self._text("upload-summary", "")
            section.hidden = True
        else:
            name = staged["filename"] or "MARC file"
            self._text("upload-summary", f"{name}: {records(staged['record_count'])}")
            self._text("upload-preview", preview or "")
            self._el("upload-preview").hidden = not preview
            self._el("upload-download").href = (
                f"{self.config['api']}/uploads/"
                f"{quote(staged['upload_id'], safe='')}/marcxml"
            )
            section.hidden = False
        self._update_submit()

    # ---- Submitting -----------------------------------------------------------

    def on_submit(self, event: Any) -> None:
        event.preventDefault()
        if self.staged is None or self.busy:
            return
        self._text(
            "confirm-text",
            confirmation_text(
                self._settings(),
                self.staged["filename"],
                self.staged["record_count"],
                self.config["policy_labels"],
            ),
        )
        self._el("confirm-dialog").showModal()

    def on_back(self, _event: Any) -> None:
        self._el("confirm-dialog").close()

    async def on_confirm(self, _event: Any) -> None:
        self._el("confirm-dialog").close()
        if self.staged is None or self.busy:
            return
        settings = self._settings()
        self._set_busy(True)
        self._text("form-status", "Submitting…")
        try:
            response, body = await self._fetch(
                "/jobs",
                method="POST",
                content_type="application/json",
                body=json.dumps(job_request(settings, self.staged["upload_id"])),
            )
        finally:
            self._set_busy(False)
        if not response.ok:
            self._text(
                "form-status", error_message(body, "The job couldn't be submitted.")
            )
            self._update_submit()
            return
        self._save(settings)
        self.window.location.assign(
            f"{self.config['job_href']}{quote(body['job_id'], safe='')}"
        )

    def _save(self, settings: dict[str, Any]) -> None:
        """Save the settings if asked. A failure is shown on the job page."""
        if not self._el("save-settings").checked:
            return
        name = str(self._el("save-name").value).strip() or "MARC to BIBFRAME"
        try:
            if self.setting_id and self.store.get(saved.SETTING, self.setting_id):
                self.store.update(
                    saved.SETTING, self.setting_id, name=name, payload=settings
                )
            else:
                self.store.create(saved.SETTING, name, SETTING_OPERATION, settings)
        except saved.StorageError as error:
            try:
                self.window.sessionStorage.setItem("marc-save-error", str(error))
            except saved.BrowserError:
                # Session storage is blocked too; the job still started.
                pass

    # ---- Form state -----------------------------------------------------------

    def _from_payload(self, payload: object) -> tuple[dict[str, Any], list[str]]:
        return settings_from_payload(
            payload,
            self.config["defaults"],
            self.config["unavailable_options"],
            self.config["unavailable_policies"],
        )

    def _settings(self) -> dict[str, Any]:
        checked = self.document.querySelector('input[name="duplicate_policy"]:checked')
        policy = (
            str(checked.value)
            if checked
            else self.config["defaults"]["duplicate_policy"]
        )
        return {
            "duplicate_policy": policy,
            **{flag: bool(self._el(f"opt-{flag}").checked) for flag in FLAGS},
        }

    def _set_settings(self, settings: dict[str, Any]) -> None:
        for flag in FLAGS:
            self._el(f"opt-{flag}").checked = settings[flag]
        self._el(f"policy-{settings['duplicate_policy']}").checked = True

    def _set_busy(self, busy: bool) -> None:
        """While a request is out, the staged file can't change or be sent."""
        self.busy = busy
        for element_id in FILE_CONTROLS:
            self._el(element_id).disabled = busy
        self._update_submit()

    def _update_submit(self) -> None:
        self._el("form-submit").disabled = self.staged is None or self.busy

    # ---- Plumbing -------------------------------------------------------------

    async def _fetch(
        self,
        path: str,
        method: str = "GET",
        body: Any = None,
        content_type: str | None = None,
    ) -> tuple[Any, Any]:
        """Call the API. Returns the response and its JSON body, or None.

        Uses the browser's fetch, not pyodide.http.pyfetch. pyfetch (Pyodide
        314.0.3) builds a Request from its options and then fetches it with the
        same options again, so a FormData body is encoded twice: the request
        carries the first encoding's multipart boundary and the second's body,
        and the API can't parse it.
        """
        options = self.window.Object.new()
        options.method = method
        if body is not None:
            options.body = body
        if content_type:
            headers = self.window.Headers.new()
            headers.append("Content-Type", content_type)
            options.headers = headers
        try:
            response = await self.window.fetch(f"{self.config['api']}{path}", options)
        except (OSError, saved.BrowserError):
            return NoResponse(), None
        try:
            result = await response.json()
        except (ValueError, saved.BrowserError):
            return response, None
        return response, result.to_py() if hasattr(result, "to_py") else result

    async def _upload_exists(self, upload_id: str) -> bool:
        """Whether this user still has the upload. True when it can't tell:
        submitting then says what's wrong.

        Asks for the upload's MARC XML and stops once the response starts, so
        nothing is downloaded.
        """
        controller = self.window.AbortController.new()
        options = self.window.Object.new()
        options.signal = controller.signal
        url = f"{self.config['api']}/uploads/{quote(upload_id, safe='')}/marcxml"
        try:
            response = await self.window.fetch(url, options)
        except (OSError, saved.BrowserError):
            return True
        finally:
            controller.abort()
        return response.status != 404

    def _listen(self, element_id: str, event: str, handler: Any) -> None:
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

    def _notes(self, notes: list[str]) -> None:
        self._text("form-notes", " ".join(notes))


def main() -> None:
    """Wire up the form."""
    import js
    from pyscript import document

    config = json.loads(document.getElementById("marc-form-config").textContent)
    marc_form = MarcForm(document, js, saved.open_store(config["user_id"]), config)
    asyncio.ensure_future(marc_form.start())
