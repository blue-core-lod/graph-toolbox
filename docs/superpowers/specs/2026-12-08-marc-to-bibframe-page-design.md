# MARC to BIBFRAME page (graph-toolbox #40): design

## Why

Metadata librarians need to load a MARC file into Blue Core from the Toolbox,
without asking someone with Airflow access to trigger the `marc_loader` DAG.
The backend is done: the Toolbox MARC API (#46, merged in #60), the
`marc_loader` DAG (bluecore-workflows#245, with `replace` from #250) and the
reports volume (bluecore-stack#127). Today the only way to run a load is
through the API by hand. These pages are the missing front end.

## Goals

- A form at the "MARC to BIBFRAME" menu item where a signed-in user chooses a
  MARC file, previews it, picks options and a duplicate policy, confirms, and
  submits a job.
- A page for each job, which Submit goes to, as with creating any other
  resource. It shows what was submitted and the job's real state, lets the
  owner cancel it, links its reports when they exist, and offers "Run again".
- Saving the options under a name, and restoring them when the Dashboard's
  "Use this setting" opens the form with `?setting=<id>`.

## Non-goals

- The Dashboard's Job status table and report downloads: #61 and #62. Their
  rows can link to the job page later.
- Report contents beyond today's `import.csv` / `duplicates.csv` (#51).
- Removing `batch_size` / `batch_count` from the API (#63). The pages ignore
  `batch_count` and never show a batch size.
- Export to LSP and "Do not import" (bluecore-workflows#247).
- Showing payloads in a dry run. A dry run's result is its import report.
- A list of jobs in the Toolbox (that's #61).

## Anti-goals

- A user can submit a job the DAG will refuse straight away.
- A user loses track of a job: every job has a page at a stable address.
- The pages imply that cancelling undoes records already saved, or that
  records were saved when the run stopped before loading any.

## Constraints

- Follow the Dashboard's pattern (#38, PR #59): Jinja templates extending
  `toolbox/base.html`, rendered with `nav.page_context`; browser code in
  `static/py/` run by PyScript, loaded through `_browser_module_url`; a
  server-built JSON config block; DOM built with `textContent`, never HTML
  from data.
- No new API routes. Two backend changes in
  `marc_bibframe_operations/routes.py`:
  - `Job` gains `upload_id: str | None`, the stem of the run conf's
    `marc_file`, so "Run again" can reuse the file. It's only usable by the
    job's owner, since uploads live in each user's own directory and
    `find_upload` looks only there.
  - `job_conf` records `username` (the Keycloak username, `user.get_name()`,
    through a new `deps.UserName`) beside `user_uid`, and `Job` gains
    `username: str | None`, read from the conf like `filename`. Runs from
    before this change have none.
- API errors come back as `{"error": {"code", "message", ...}}`.
- Saved settings use `saved.py`'s store, operation `marc-to-bibframe`, with
  the payload shaped like `MarcJobSettings` (`duplicate_policy`,
  `duplicate_report`, `export_to_lsp`, `dry_run`).
- Upload limit is `deps.MAX_UPLOAD_BYTES` (512 MiB); the preview is the first
  10 records (`marc.PREVIEW_RECORDS`).
- Accessible as the Dashboard is: real labels, `fieldset`/`legend` for each
  group, a live region for job status, no browser `alert`/`confirm`.

## Approaches

Where the user follows a submitted job:

1. **A job page, which Submit goes to (chosen).** The usual "submit a form,
   land on the new resource" flow. Each job has a stable address, so reloads,
   several jobs at once, and links from the Dashboard (#61) all work.
2. **A job panel under the form.** Keeps everything on one page, but loses
   track of earlier jobs when a second is submitted, and needs guesswork on
   reload about which job to show.
3. **Send the user to the Dashboard.** Needs #61/#62 (and parts of #45)
   first, so #40 would wait on them.

Going from a dry run to the real run:

1. **"Run again" on the job page (chosen).** Back to the form with the same
   file and options filled in. Submitting is a new `POST /jobs`, so a new
   run with its own job id; the old job is untouched. Needs `upload_id` on
   `Job`.
2. **Upload again.** No backend change, but every real run after a dry run
   means re-uploading a file of up to 512 MiB.
3. **Also a "Run for real" button** on a dry run's job page, submitting the
   same options with dry run off after the confirmation dialog. Saves a few
   clicks; left out for now, to add if going back through the form proves a
   chore.

Run again always goes back through the form: the user changes what they
need (usually dry run off), presses Submit and confirms, as for any job.

Browser code: PyScript, as the Dashboard does (my call; the existing work
uses it, and its pure functions are testable under pytest). Plain
JavaScript would split the Toolbox's browser code in two.

## The form (`/marc-to-bibframe`)

Layout follows astridu's Figma mockup (comment on #40), top to bottom.

**Select options** (checkboxes):

- Create duplicates report → `duplicate_report`
- Export to user's LSP → disabled, "Not available yet"
- Dry run: writes the import report, saves nothing → `dry_run`. Checked by
  default (my call, matching the DAG's default).

**When duplicate found in Blue Core** (radios):

- Create as new entity → `create_new`
- Do not import to Blue Core (only export to LSP) → disabled, "Not available yet"
- Replace existing entity → `replace`
- Do nothing and report → `skip_report`, selected by default (my call,
  the safest and the DAG's default)

Which options are unavailable comes from the server config, from one
constant in the page module that names bluecore-workflows#247, so turning
them on later is a one-line change.

**Choose MARC file.** A file input accepting `.mrc` and `.xml`. Choosing a
file uploads it at once (`POST /uploads`, multipart) and shows progress
("Checking records…"). On success: file name, record count, and the
preview as text in a `<pre>`, followed by "Download complete MARC XML file"
(`GET /uploads/{id}/marcxml`). The trash button clears the file from the
form, and deletes the upload (`DELETE /uploads/{id}`) only if this form
uploaded it and no job used it. An upload error (bad record, too large,
wrong type) shows the API's message and leaves nothing staged.

**Save settings as.** Checkbox plus a name field. When checked, the options
are saved (create, or update if the form was opened from that setting) once
the job is accepted, before going to the job page. A storage failure is
shown on the job page and doesn't affect the job.

**Cancel / Submit.** Submit is disabled until a file is staged. Submit opens
a `<dialog>` that restates what will happen in words, e.g. "Load 3,657
records from AwesomeMARCfile.xml. Records already in Blue Core: replaced,
keeping their URIs. Dry run: nothing will be saved." Confirming sends
`POST /jobs` with `confirmed_policy` equal to `duplicate_policy`, then opens
the job page. A refused submit (for example, the upload is gone) stays on
the form with the API's message. The form's Cancel clears the form, deleting
an upload it made that no job used; it never touches a job.

**Restoring a setting.** `?setting=<id>` loads the entry from the store and
fills in the options and the name. A missing entry, one for another
operation, or one that fails validation shows a short note and leaves the
defaults. A saved option that is now unavailable is left off, with a note.

**Run again.** `?from_job=<job_id>` fetches the job (`GET /jobs/{id}`) and
fills in its options, and stages its `upload_id` with the job's file name
and record count. There's no preview in this case (no route returns an
existing upload's preview; my call not to add one), but the download link
works. If the upload is gone, the form says so and asks for the file again.

## The job page (`/marc-to-bibframe/jobs/{job_id}`)

```
MARC to BIBFRAME job
 AwesomeMARCfile.xml · 3,657 records
 Dry run · Do nothing and report · Duplicates report
 Started by developer at 2026-12-08 14:02

 Status: Running…                              [Cancel job]

   ↓ when it finishes

 Status: Finished (dry run, nothing saved)
 Download import report · Download duplicates report
 [Run again]
```

- The page is server-rendered with the job id; its browser code polls
  `GET /jobs/{id}` every 5 seconds while the state is `queued` or
  `running`, and stops on any other state. An unknown or unreadable job
  shows the API's 404/403 message.
- "Started by <username>"; for an older run with no `username`, "Started by
  you" for the owner, otherwise "Started by another user".
- Status wording, chosen from the state and the reports present:
  - Queued, Running.
  - Finished: "Finished" (plus "dry run, nothing saved" for a dry run).
  - Failed with an import report: "Some records weren't loaded; the import
    report says why. The other records were saved." (dry run: "nothing was
    saved").
  - Failed with no import report: "Stopped before it finished. There's no
    import report; any records it had already loaded stay saved." This
    also covers a cancelled run, which the API reports as `failed`.
  - Right after this page sends a cancel: "Cancelled".
- Cancel job sends `POST /jobs/{id}/cancel` and says "Cancelling stops the
  load. Records already saved stay saved." Shown only to the job's owner
  (`user_uid` matches the signed-in user), while it's unfinished.
- Report links come from the job's `reports` list, with link text naming
  the file ("Download import report for AwesomeMARCfile.xml").
- Run again: shown to the owner once the job has finished, linking to
  `/marc-to-bibframe?from_job=<job_id>`.
- A failed poll shows "Couldn't check the job" and keeps trying.

## Code layout (proposal)

- `nav.py`: give "MARC to BIBFRAME" `path="/marc-to-bibframe"`; the job page
  marks the same item active.
- `plugin.py`: `GET /marc-to-bibframe` and `GET /marc-to-bibframe/jobs/{job_id}`
  on the `pages` router.
- `deps.py`: `UserName`.
- `marc_bibframe_operations/routes.py`: `username` in `job_conf`;
  `upload_id` and `username` on `Job`; regenerate `docs/openapi.json`.
- Follow-up, not in this work: bluecore-workflows' `marc_loader` can set
  `CURRENT_USERNAME` from `conf["username"]`, so loaded resources' versions
  record a name as well as `keycloak_user_id`. Mention it on the PR.
- `marc_bibframe_operations/page.py`: `client_config()` for each page (user
  id, API base, unavailable options, labels, job id), like
  `dashboard/page.py`.
- `templates/marc_to_bibframe.html`, `templates/marc_to_bibframe_job.html`.
- `static/py/marc_to_bibframe.py` and `static/py/marc_job.py`: pure functions
  (form state → job request and saved payload, saved payload or job → form
  state, Job JSON → status view, confirmation text) plus a thin DOM class and
  `main()` each.
- `toolbox.css`: styles for the new parts, reusing the Dashboard's.
- Tests: rendered pages and config; the browser modules' pure functions,
  loaded as `test_dashboard.py` loads `dashboard.py`; `upload_id` on `Job`;
  `test_nav.py` for the new path.

## Verification

- `uv run pytest` and ruff.
- On the local stack (bluecore-stack `scripts/dev/run --airflow`), in
  Chrome as `developer`: upload binary and XML files, preview and download,
  clear; dry run, then Run again as a real run; replace and create_new;
  cancel a running job; reload a job page mid-run; save and restore a
  setting from the Dashboard; check a refused upload shows its message.

## Left to the builder

Exact copy, CSS details, PyScript event wiring, how the dialog is built,
whether polling uses `setTimeout` or `setInterval`, and how times are shown.

## Addendum: the Dashboard's Job status table (#61), folded in

Decided after the pages above were built, so a user can find a job again
once they've left its page.

- The Dashboard's Job status table lists MARC to BIBFRAME jobs from
  `GET /marc-bibframe-operations/jobs`: the 25 newest, every user's, with
  "Show more" while there's a `next_cursor`. It refreshes every 10 seconds
  while a listed job is queued or running.
- Columns: File name (links to the job page), Status (the job page's
  wording, from `marc_job.py`, which the Dashboard also loads), # MARC
  records ("—" when unknown), # entities (blank, for #51 to fill),
  Job profile (the options: "Dry run · Do nothing and report · Duplicates
  report"), User (the username, "—" for older runs).
- Job profile is the options, not a saved setting's name: saved settings
  live only in one browser's LocalStorage (#44), so a name would mean
  nothing to other users.
- Loading row, an empty state ("No jobs yet. MARC to BIBFRAME jobs you and
  others run will show here."), and an error row if the API fails.
- Report downloads stay on the job page; #62 is not part of this.
