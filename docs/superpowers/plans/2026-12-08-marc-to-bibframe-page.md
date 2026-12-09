# MARC to BIBFRAME page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A MARC to BIBFRAME form and a page per job in the Graph Toolbox (graph-toolbox #40), on the existing `/marc-bibframe-operations` API.

**Architecture:** Two server-rendered Jinja pages on `toolbox/base.html`, each with a JSON config block and a PyScript module in `static/py/`, as the Dashboard does. The browser modules split into pure functions (tested under pytest) and a thin DOM class. The API gains two `Job` fields (`upload_id`, `username`) and records `username` in the run conf; no new API routes.

**Tech Stack:** Python 3.12, FastAPI (Airflow 3 plugin), Jinja2, PyScript/Pyodide, pytest, ruff, uv.

**Spec:** `docs/superpowers/specs/2026-12-08-marc-to-bibframe-page-design.md`

## Global Constraints

- Branch `40-marc-page` off `main` in graph-toolbox.
- No new API routes. Only `Job` and `job_conf` change in `marc_bibframe_operations/routes.py`.
- Browser code builds the DOM with `textContent`, never HTML from data; no `alert`/`confirm`/`prompt`.
- Saved settings: `saved.py` store, kind `saved.SETTING`, operation `"marc-to-bibframe"`, payload keys exactly `duplicate_policy`, `duplicate_report`, `export_to_lsp`, `dry_run`.
- Unavailable until bluecore-workflows#247: the `export_to_lsp` option and the `export_only` policy, shown disabled with the note "Not available yet".
- Defaults: `dry_run=True`, `duplicate_policy="skip_report"`, `duplicate_report=False`, `export_to_lsp=False`.
- Job page polls every 5 seconds while the state is `queued` or `running`.
- The pages never show or send a batch size.
- Never commit, push or open a PR without showing the diff and message to the user and getting a yes (user's standing rule). "Commit" steps below mean: stage, show, ask.
- `uv run ruff format --diff` and `uv run ruff check` clean; never add a lint suppression.

## Review Focus

1. A saved setting from an older or edited LocalStorage entry with wrong types or unknown policy: the form falls back to defaults with a note, never a broken form (test in Task 3).
2. Run again on a job the user doesn't own, or one with no `upload_id`: options are filled in but no file is staged (test in Task 3).
3. A job whose conf has no Toolbox options (started from the Airflow UI): the job page shows state and reports without crashing (test in Task 4).
4. A failed dry run with an import report must say nothing was saved, not "the other records were saved" (test in Task 4).
5. Job ids with characters that need quoting reach the API quoted, and reach the page only as JSON (tests in Tasks 2 and 4).

---

### Task 1: `username` and `upload_id` on jobs

**Files:**
- Modify: `src/bluecore_graph_toolbox/deps.py` (after `user_roles`)
- Modify: `src/bluecore_graph_toolbox/marc_bibframe_operations/routes.py` (`Job`, `job_conf`, `submit_job`, `job`)
- Modify: `docs/openapi.json` (regenerated)
- Test: `tests/test_marc_bibframe_operations.py`

**Interfaces:**
- Produces: `deps.user_name(user) -> str` and `deps.UserName = Annotated[str, Depends(user_name)]`; `job_conf(user_uid: str, username: str, marc_file: pathlib.Path, job: MarcJobRequest)`; `Job.upload_id: str | None`, `Job.username: str | None` (JSON keys `upload_id`, `username`).

- [ ] **Step 0: Branch**

Run: `git switch main && git pull && git switch -c 40-marc-page`

- [ ] **Step 1: Write the failing tests**

In `test_submit_starts_a_dag_run_with_the_conf_contract`, add `"username": USER` to the expected `body.conf` (StubUser's name and id are both `USER`). In `test_job_shows_state_options_and_available_reports`, add `username="cataloger"` to `dag_runs.add(...)`, use `marc_file=f"/uploads/{'a' * 32}.mrc"`, and expect `"upload_id": "a" * 32, "username": "cataloger"`. New test:

```python
@pytest.mark.parametrize("marc_file", [None, 3, "/x/not-an-upload.mrc", ""])
def test_a_job_without_a_usable_upload_or_username_has_none(
    signed_in_client: TestClient,
    reports_dir: pathlib.Path,
    dag_runs: FakeDagRuns,
    marc_file: object,
) -> None:
    dag_runs.add(RUN, "success", user_uid=USER, marc_file=marc_file, **OPTIONS)
    body = signed_in_client.get(f"{BASE}/jobs/{RUN}").json()
    assert body["upload_id"] is None
    assert body["username"] is None
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_marc_bibframe_operations.py -q`
Expected: the three tests FAIL on the missing keys.

- [ ] **Step 3: Implement**

`deps.user_name` returns `user.get_name()`. `job_conf` takes `username` and adds `"username": username` right after `"user_uid"`; `submit_job` takes `username: deps.UserName`. `Job` gets `upload_id` and `username` (after `user_uid`); `job()` sets `username=_conf_value(conf, "username", str)` and `upload_id` = the stem of `_conf_value(conf, "marc_file", str)` when that stem matches `UPLOAD_ID` exactly (`fullmatch`), else None. Docstring of `Job.upload_id`: usable only by the run's owner.

- [ ] **Step 4: Regenerate the OpenAPI document and run everything**

Run: `uv run python scripts/openapi.py && uv run pytest -q && uv run ruff format --diff && uv run ruff check`
Expected: all pass, `test_openapi.py` included.

- [ ] **Step 5: Commit (ask first)**

Message: `Record the username on MARC jobs, and return it and the upload id`

---

### Task 2: The two pages, server side

**Files:**
- Modify: `src/bluecore_graph_toolbox/nav.py` (MARC item gets `path="/marc-to-bibframe"`; update the module comment about #40)
- Create: `src/bluecore_graph_toolbox/marc_bibframe_operations/page.py`
- Modify: `src/bluecore_graph_toolbox/plugin.py` (two routes; docstring route list)
- Create: `src/bluecore_graph_toolbox/templates/marc_to_bibframe.html`
- Create: `src/bluecore_graph_toolbox/templates/marc_to_bibframe_job.html`
- Create (empty stubs for now, filled in Tasks 3 and 4): `static/py/marc_to_bibframe.py`, `static/py/marc_job.py` with a docstring and `def main() -> None: ...`
- Test: `tests/test_marc_to_bibframe_pages.py` (new), `tests/test_nav.py`, `tests/test_dashboard.py`

**Interfaces:**
- Produces, in `page.py`:
  - `UNAVAILABLE_NOTE = "Not available yet"`
  - `UNAVAILABLE_OPTIONS = frozenset({"export_to_lsp"})`, `UNAVAILABLE_POLICIES = frozenset({"export_only"})`, with a comment naming bluecore-workflows#247
  - `OPTIONS: tuple[tuple[str, str], ...]` = (`duplicate_report`, "Create duplicates report"), (`export_to_lsp`, "Export to user's LSP"), (`dry_run`, "Dry run: writes the import report, saves nothing")
  - `POLICIES: tuple[tuple[str, str], ...]` = (`create_new`, "Create as new entity"), (`export_only`, "Do not import to Blue Core (only export to LSP)"), (`replace`, "Replace existing entity"), (`skip_report`, "Do nothing and report")
  - `DEFAULTS = {"duplicate_policy": "skip_report", "duplicate_report": False, "export_to_lsp": False, "dry_run": True}`
  - `form_config(url_prefix: str, user_id: str) -> dict` with keys `user_id`, `api` (absolute `/marc-bibframe-operations` base), `job_href` (absolute `/marc-to-bibframe/jobs/`), `defaults`, `unavailable_options`, `unavailable_policies` (sorted lists), `unavailable_note`, `policy_labels` (dict)
  - `job_config(url_prefix: str, user_id: str, job_id: str) -> dict` with `user_id`, `api`, `job_id`, `form_href` (absolute `/marc-to-bibframe`), `policy_labels`
- Element ids the browser modules use (form): `marc-form`, `opt-<option>`, `policy-<policy>` (radio `name="duplicate_policy"`), `marc-file`, `upload-status`, `upload-summary`, `upload-preview` (`<pre>`), `upload-download` (`<a>`), `upload-clear`, `save-settings`, `save-name`, `form-cancel`, `form-submit`, `form-status` (`role="status"`), `confirm-dialog` (`<dialog>`), `confirm-text`, `confirm-ok`, `confirm-back`, config `<script type="application/json" id="marc-form-config">`.
- Element ids (job page): `job-summary`, `job-started`, `job-status` (`role="status" aria-live="polite"`), `job-message`, `job-cancel`, `job-reports`, `job-run-again`, `job-poll-status`, config `id="marc-job-config"`.

- [ ] **Step 1: Write the failing tests**

`tests/test_marc_to_bibframe_pages.py`, using `signed_in_client`, `client` and a `config_block(text, id)` helper like the Dashboard's:

- `test_pages_require_sign_in`: `/marc-to-bibframe` and `/marc-to-bibframe/jobs/x` are 401 for `client`.
- `test_form_is_current_in_the_menu` and `test_job_page_is_current_in_the_menu`: the one `aria-current="page"` link contains `/marc-to-bibframe`.
- `test_form_lists_options_and_policies_in_design_order`: labels in the rendered `<label>`s equal `[label for _, label in page.OPTIONS]` then `[... page.POLICIES]`.
- `test_unavailable_choices_are_disabled_with_a_note`: inputs `opt-export_to_lsp` and `policy-export_only` carry `disabled`, and `Not available yet` follows each; no other input is disabled.
- `test_defaults_are_checked`: `opt-dry_run` and `policy-skip_report` are `checked`; `opt-duplicate_report` and `opt-export_to_lsp` aren't.
- `test_file_input_accepts_marc_suffixes`: `accept=".mrc,.xml"` (from `deps.MARC_SUFFIXES`, sorted).
- `test_form_config`: equals `page.form_config(...)` and `api` ends with `/graph-toolbox/marc-bibframe-operations`, `job_href` ends with `/graph-toolbox/marc-to-bibframe/jobs/`.
- `test_job_page_config_carries_the_job_id_as_json`: GET `/marc-to-bibframe/jobs/<b>x</b>` (URL-quoted); `<b>x</b>` isn't in the HTML, and the config's `job_id == "<b>x</b>"`.
- `test_pyscript_loads_saved_and_the_page_module`: form loads `saved.py` + `marc_to_bibframe.py`; job page loads `marc_job.py`; URLs hashed as in `test_pyscript_loads_both_modules_from_the_plugin`.

Update `tests/test_nav.py` (`UNAVAILABLE` drops `marc-to-bibframe`; `test_unavailable_tools_are_not_links` expects two links, Dashboard and MARC to BIBFRAME) and `tests/test_dashboard.py::test_config_hides_destinations_that_have_no_page` (marc-to-bibframe `href` is now `f"{root_path}/graph-toolbox/marc-to-bibframe"`; take `root_path`).

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_marc_to_bibframe_pages.py tests/test_nav.py tests/test_dashboard.py -q`
Expected: new tests FAIL with 404s; nav/dashboard tests FAIL on the MARC link.

- [ ] **Step 3: Implement**

Routes on `pages` in `plugin.py`, `active="marc-to-bibframe"`, title `"MARC to BIBFRAME"`, rendering through `nav.page_context` and `_browser_module_url` as `index` does. Templates follow `dashboard.html`: `{% include "bluecore/_pyscript.html" %}` in `page_head`, `fieldset`/`legend` per group, loops over `options`/`policies` passed from `page`, the `<dialog>` in the form template. Job page markup is a skeleton the browser fills ("Loading job…" in `job-status`).

- [ ] **Step 4: Run everything**

Run: `uv run pytest -q && uv run ruff format --diff && uv run ruff check`
Expected: all pass.

- [ ] **Step 5: Commit (ask first)**

Message: `Add the MARC to BIBFRAME form and job pages (server side)`

---

### Task 3: The form's browser code

**Files:**
- Modify: `src/bluecore_graph_toolbox/static/py/marc_to_bibframe.py`
- Test: `tests/test_marc_to_bibframe_browser.py` (new; load modules with the `_load` helper from `test_dashboard.py`, and its `FakeStore`-style storage)

**Interfaces:**
- Consumes: Task 2's config keys and element ids; `saved.SavedStore` (`get`, `create`, `update`), `saved.SETTING`.
- Produces (pure):
  - `SETTING_OPERATION = "marc-to-bibframe"`
  - `settings_from_payload(payload: object, defaults: dict, unavailable_options: list[str], unavailable_policies: list[str]) -> tuple[dict, list[str]]`: the four settings and notes for the user
  - `settings_from_job(job: dict, user_id: str, defaults, unavailable_options, unavailable_policies) -> tuple[dict, dict | None, list[str]]`: settings, the staged upload (`{"upload_id", "filename", "record_count", "from_job": True}`) or None, notes
  - `job_request(settings: dict, upload_id: str) -> dict`: settings plus `upload_id` and `confirmed_policy` equal to `duplicate_policy`
  - `confirmation_text(settings: dict, filename: str, record_count: int, policy_labels: dict) -> str`
  - `error_message(body: object, fallback: str) -> str`: `body["error"]["message"]` when present, else `fallback`
  - `deletes_upload_on_clear(staged: dict) -> bool`: True only when `from_job` is false
- DOM: `class MarcForm(document, store, config, fetch)` and `main()`.

- [ ] **Step 1: Write the failing tests**

- `test_a_valid_payload_restores_its_settings`: `{"duplicate_policy": "replace", "duplicate_report": True, "export_to_lsp": False, "dry_run": False}` comes back as is, no notes.
- `test_a_broken_payload_falls_back_to_defaults` (parametrize: `None`, `[]`, `{"duplicate_policy": "nope", ...}`, `dry_run="yes"`): returns `DEFAULTS` and the note `"This saved setting couldn't be read, so the defaults are shown."`.
- `test_unavailable_saved_choices_are_dropped_with_a_note`: `export_to_lsp=True` → False; `duplicate_policy="export_only"` → `"skip_report"`; notes `"Export to user's LSP isn't available yet, so it was left off."` and `"Do not import to Blue Core isn't available yet, so Do nothing and report was chosen."`.
- `test_run_again_stages_the_owners_upload`: job with `user_uid == user_id`, `upload_id`, `filename="records.mrc"`, `record_count=3`, `options` → staged `{"upload_id": ..., "filename": "records.mrc", "record_count": 3, "from_job": True}`.
- `test_run_again_on_someone_elses_job_stages_nothing` and `..._on_a_job_without_an_upload_...`: staged is None, note `"Choose the MARC file again to run this job's options."`.
- `test_run_again_without_options_uses_defaults`: `options=None` → `DEFAULTS`.
- `test_job_request_confirms_the_policy`.
- `test_confirmation_text` (parametrize): replace + dry run → `"Load 3,657 records from AwesomeMARCfile.xml. Records already in Blue Core: replaced, keeping their URIs. Dry run: nothing will be saved."`; skip_report real run ends `"Records already in Blue Core: left alone and reported. This will save to Blue Core."`; create_new → `"Records already in Blue Core: loaded again as new entities."`; 1 record → `"Load 1 record from …"`.
- `test_error_message_uses_the_api_message_or_the_fallback`.
- `test_clearing_deletes_only_this_forms_upload`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_marc_to_bibframe_browser.py -q`
Expected: FAIL with `AttributeError` on the missing functions.

- [ ] **Step 3: Implement the pure functions**

Validate payloads by hand against `POLICIES`/types (the browser has no pydantic).

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_marc_to_bibframe_browser.py -q`
Expected: PASS.

- [ ] **Step 5: Implement `MarcForm` and `main()`**

On load: read the config; `?setting=` → `store.get(saved.SETTING, id)` → `settings_from_payload` (wrong operation or missing → note); `?from_job=` → `GET {api}/jobs/{quote(id, safe='')}` → `settings_from_job`. File change → `POST {api}/uploads` with `FormData`, "Checking records…", then summary, preview, download link `{api}/uploads/{id}/marcxml`. Clear and Cancel → `DELETE` only when `deletes_upload_on_clear`. Submit (disabled with no staged file, and while a request is pending) → dialog with `confirmation_text` → `POST {api}/jobs` with `job_request`; on 201 save the setting if asked (`update` when opened from that setting, else `create`; on `StorageError` put the message in `sessionStorage["marc-save-error"]`), then `location.assign(job_href + quote(job_id, safe=''))`. Refusals show `error_message` in `form-status`. Use `pyscript.fetch` or `js.fetch`; same-origin cookies carry the sign-in.

- [ ] **Step 6: Run everything**

Run: `uv run pytest -q && uv run ruff format --diff && uv run ruff check`
Expected: all pass.

- [ ] **Step 7: Commit (ask first)**

Message: `MARC to BIBFRAME form: upload, preview, options, saved settings, submit`

---

### Task 4: The job page's browser code

**Files:**
- Modify: `src/bluecore_graph_toolbox/static/py/marc_job.py`
- Test: `tests/test_marc_to_bibframe_browser.py`

**Interfaces:**
- Consumes: Task 1's `Job` JSON (`job_id`, `user_uid`, `username`, `upload_id`, `filename`, `record_count`, `state`, `options`, `queued_at`, `started_at`, `ended_at`, `reports`); Task 2's job config and element ids.
- Produces (pure):
  - `POLL_SECONDS = 5`; `UNFINISHED = frozenset({"queued", "running"})`
  - `status_view(job: dict, user_id: str, policy_labels: dict, cancelled_here: bool) -> dict` with keys `summary` (str), `started_by` (str), `status` (str), `message` (str | None), `can_cancel` (bool), `can_run_again` (bool), `reports` (list of `{"text", "href"}`)
  - `job_api_url(api: str, job_id: str, *parts: str) -> str` (quotes `job_id` with `safe=''`)
- DOM: `class JobPage(document, config, fetch)` and `main()`.

- [ ] **Step 1: Write the failing tests**

- `test_status_wording` (parametrize over state, dry run, reports, `cancelled_here`), exact strings:
  - queued → `"Queued"`; running → `"Running…"`
  - success, real → `"Finished"`; success, dry run → `"Finished (dry run, nothing saved)"`
  - failed + import report, real → `"Failed"`, message `"Some records weren't loaded; the import report says why. The other records were saved."`
  - failed + import report, dry run → message `"Some records couldn't be loaded; the import report says why. It was a dry run, so nothing was saved."`
  - failed, no import report → `"Stopped"`, message `"Stopped before it finished. There's no import report; any records it had already loaded stay saved."`
  - failed + `cancelled_here` → `"Cancelled"`, message `"Cancelling stops the load. Records already saved stay saved."`
- `test_started_by`: `username="developer"` → `"Started by developer"`; no username and owner → `"Started by you"`; otherwise `"Started by another user"`.
- `test_only_the_owner_can_cancel_an_unfinished_job` and `test_only_the_owner_can_run_a_finished_job_again`.
- `test_report_links_name_the_file`: `"Download import report for records.mrc"`, `"Download duplicates report for records.mrc"`, hrefs from the job; filename None → `"… for this job"`.
- `test_a_job_without_toolbox_options_still_shows` : `options=None`, `filename=None` → summary `"MARC file · records unknown"` and no exception.
- `test_summary` : `"AwesomeMARCfile.xml · 3,657 records · Dry run · Do nothing and report · Duplicates report"`.
- `test_job_api_url_quotes_the_id`: `job_api_url("/a", "x/y z", "cancel") == "/a/jobs/x%2Fy%20z/cancel"`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_marc_to_bibframe_browser.py -q`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement the pure functions**

- [ ] **Step 4: Run the tests**

Expected: PASS.

- [ ] **Step 5: Implement `JobPage` and `main()`**

Fetch the job, render `status_view`, poll every `POLL_SECONDS` while `state in UNFINISHED` (one timer at a time); a failed poll writes `"Couldn't check the job. Trying again…"` to `job-poll-status` and keeps polling; 404/403 shows `error_message`-style text and stops. Cancel → `POST job_api_url(api, id, "cancel")`, then render with `cancelled_here=True`. Run again → `form_href + "?from_job=" + quote(job_id, safe='')`. Show and clear `sessionStorage["marc-save-error"]` if set. Times: `started_at` or `queued_at`, in the browser's locale.

- [ ] **Step 6: Run everything**

Run: `uv run pytest -q && uv run ruff format --diff && uv run ruff check`
Expected: all pass.

- [ ] **Step 7: Commit (ask first)**

Message: `MARC to BIBFRAME job page: status, cancel, reports, run again`

---

### Task 5: Styles and the end-to-end check

**Files:**
- Modify: `src/bluecore_graph_toolbox/static/toolbox.css`
- Modify: `README.md` if it lists the pages

- [ ] **Step 1: Styles** for the form groups, notes for unavailable choices, the preview `<pre>` (scrolls, wraps long lines, max height), the dialog, and the job page, reusing the Dashboard's classes and tokens. Check at phone width.

- [ ] **Step 2: Run the stack** (bluecore-stack `scripts/dev/run --airflow`, which mounts graph-toolbox `src/`); sign in as `developer` / `123456`; open http://localhost/workflows/graph-toolbox/marc-to-bibframe in Chrome.

- [ ] **Step 3: Walk through** with the scratchpad test files (`e2e-small.xml`, `.mrc`, `e2e-corrected.xml`):
  - upload XML and binary; preview shows 10 records max; download works; clear removes it
  - a non-MARC file and a `.txt` show the API's message
  - dry run → job page → Finished (dry run) → import report downloads → Run again → untick dry run → submit → new job id, records created
  - replace with `e2e-corrected.xml`; create_new
  - cancel the 10,631-record file while running → "Cancelled"; reload → "Stopped"
  - reload a job page mid-run; it keeps polling
  - save a setting, open it from the Dashboard, check it fills in
  - "Started by developer" on new jobs

Expected: each behaves as the spec says; fix and re-test anything that doesn't.

- [ ] **Step 4: Run everything**

Run: `uv run pytest -q && uv run ruff format --diff && uv run ruff check`

- [ ] **Step 5: Commit (ask first), then draft the PR text for the user**

Message: `Style the MARC to BIBFRAME pages`. PR body: closes #40; notes #61/#62 can link to job pages; follow-up for bluecore-workflows to set `CURRENT_USERNAME` from `conf["username"]`; #63 still open.

---

### Task 6: The Dashboard's Job status table (#61)

**Files:**
- Modify: `src/bluecore_graph_toolbox/static/py/marc_job.py` (module-level `fetch_json`, `options_summary`)
- Modify: `src/bluecore_graph_toolbox/static/py/dashboard.py` (`job_rows`, `JobStatus`, `main`)
- Modify: `src/bluecore_graph_toolbox/dashboard/page.py` (`jobs` in `client_config`)
- Modify: `src/bluecore_graph_toolbox/plugin.py` (drop `JOBS_UNAVAILABLE`; load `marc_job.py` on the Dashboard)
- Modify: `src/bluecore_graph_toolbox/templates/dashboard.html`
- Test: `tests/test_dashboard.py`, `tests/test_marc_to_bibframe_browser.py`

**Interfaces:**
- Produces: `marc_job.options_summary(options: dict | None, policy_labels: dict) -> str`; `marc_job.fetch_json(window, url: str, method: str = "GET") -> (int, Any)`; `dashboard.job_rows(jobs: list[dict], user_id: str, policy_labels: dict, job_href: str) -> list[dict]` with keys `file`, `href`, `status`, `records`, `entities`, `profile`, `user`; config `jobs = {"api", "job_href", "policy_labels"}`; element ids `job-status-rows`, `job-status-more`, `job-status-status`.

- [ ] Tests first: `options_summary`; `job_rows` (link quoting, unknown counts "—", blank entities, username or "—", status wording shared with the job page); page renders a loading row, the config's `jobs`, `marc_job.py` in PyScript files, no "coming soon" text.
- [ ] Watch them fail, implement, run `uv run pytest -q`, ruff; check in the browser.
