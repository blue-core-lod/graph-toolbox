"""Tests for the MARC to BIBFRAME pages' browser code (graph-toolbox #40).

static/py/marc_to_bibframe.py (the form) and marc_job.py (a job's page) run
under PyScript. Their pure functions are loaded and tested here the way
test_dashboard.py loads dashboard.py; the DOM wiring is checked in a browser.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from types import ModuleType

import pytest
from fake_dom import FakeDocument, FakeFiles, FakeResponse, FakeWindow

from bluecore_graph_toolbox.marc_bibframe_operations import page
from bluecore_graph_toolbox.plugin import STATIC_DIR


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        name, STATIC_DIR / "py" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_load("saved")
form = _load("marc_to_bibframe")
job_page = _load("marc_job")
report = _load("marc_report")

DEFAULTS = page.DEFAULTS
UNAVAILABLE_OPTIONS = sorted(page.UNAVAILABLE_OPTIONS)
UNAVAILABLE_POLICIES = sorted(page.UNAVAILABLE_POLICIES)
LABELS = dict(page.POLICIES)
USER = "user-1"
UPLOAD = "a" * 32
REPLACE = {
    "duplicate_policy": "replace",
    "duplicate_report": True,
    "export_to_lsp": False,
    "dry_run": False,
}


def from_payload(payload: object) -> tuple[dict, list[str]]:
    return form.settings_from_payload(
        payload, DEFAULTS, UNAVAILABLE_OPTIONS, UNAVAILABLE_POLICIES
    )


def from_job(job: dict) -> tuple[dict, dict | None, list[str]]:
    return form.settings_from_job(
        job, USER, DEFAULTS, UNAVAILABLE_OPTIONS, UNAVAILABLE_POLICIES
    )


def a_job(**changes: object) -> dict:
    return {
        "job_id": "toolbox__1",
        "user_uid": USER,
        "username": "cataloger",
        "upload_id": UPLOAD,
        "filename": "records.mrc",
        "record_count": 3,
        "state": "success",
        "options": REPLACE,
        "reports": [],
        **changes,
    }


# ---- Saved settings -----------------------------------------------------------


def test_the_operation_is_the_one_saved_knows() -> None:
    assert form.SETTING_OPERATION == "marc-to-bibframe"
    assert form.SETTING_OPERATION in sys.modules["saved"].OPERATIONS["setting"]


def test_a_valid_payload_restores_its_settings() -> None:
    assert from_payload(REPLACE) == (REPLACE, [])


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "replace",
        {**REPLACE, "duplicate_policy": "nope"},
        {**REPLACE, "dry_run": "yes"},
        {**REPLACE, "duplicate_report": 1},
        {k: v for k, v in REPLACE.items() if k != "dry_run"},
    ],
)
def test_a_broken_payload_falls_back_to_defaults(payload: object) -> None:
    assert from_payload(payload) == (
        DEFAULTS,
        ["This saved setting couldn't be read, so the defaults are shown."],
    )


def test_extra_payload_keys_are_ignored() -> None:
    assert from_payload({**REPLACE, "batch_size": 1000}) == (REPLACE, [])


def test_unavailable_saved_choices_are_dropped_with_a_note() -> None:
    settings, notes = from_payload(
        {**REPLACE, "export_to_lsp": True, "duplicate_policy": "export_only"}
    )

    assert settings == {
        **REPLACE,
        "export_to_lsp": False,
        "duplicate_policy": "skip_report",
    }
    assert notes == [
        "Export to user's LSP isn't available yet, so it was left off.",
        (
            "Do not import to Blue Core isn't available yet, "
            "so Do nothing and report was chosen."
        ),
    ]


# ---- Run again -------------------------------------------------------------------


def test_run_again_stages_the_owners_upload() -> None:
    assert from_job(a_job()) == (
        REPLACE,
        {
            "upload_id": UPLOAD,
            "filename": "records.mrc",
            "record_count": 3,
            "from_job": True,
        },
        [],
    )


@pytest.mark.parametrize(
    "job",
    [a_job(user_uid="someone-else"), a_job(user_uid=None), a_job(upload_id=None)],
)
def test_run_again_without_the_users_own_upload_stages_nothing(job: dict) -> None:
    settings, staged, notes = from_job(job)

    assert settings == REPLACE
    assert staged is None
    assert notes == ["Choose the MARC file again to run this job's options."]


def test_run_again_without_options_uses_defaults() -> None:
    settings, staged, notes = from_job(a_job(options=None))

    assert settings == DEFAULTS
    assert staged is not None
    assert notes == []


def test_run_again_drops_options_that_are_now_unavailable() -> None:
    settings, _, notes = from_job(a_job(options={**REPLACE, "export_to_lsp": True}))

    assert settings["export_to_lsp"] is False
    assert notes == ["Export to user's LSP isn't available yet, so it was left off."]


# ---- Submitting -------------------------------------------------------------------


def test_job_request_confirms_the_policy() -> None:
    assert form.job_request(REPLACE, UPLOAD) == {
        **REPLACE,
        "upload_id": UPLOAD,
        "confirmed_policy": "replace",
    }


@pytest.mark.parametrize(
    ("settings", "count", "text"),
    [
        (
            {**REPLACE, "dry_run": True},
            3657,
            (
                "Load 3,657 records from AwesomeMARCfile.xml. Records already in "
                "Blue Core: replaced, keeping their URIs. Dry run: nothing will be saved."
            ),
        ),
        (
            {**DEFAULTS, "dry_run": False},
            3657,
            (
                "Load 3,657 records from AwesomeMARCfile.xml. Records already in "
                "Blue Core: left alone and reported. This will save to Blue Core."
            ),
        ),
        (
            {**DEFAULTS, "duplicate_policy": "create_new"},
            1,
            (
                "Load 1 record from AwesomeMARCfile.xml. Records already in "
                "Blue Core: loaded again as new entities. Dry run: nothing will be saved."
            ),
        ),
    ],
)
def test_confirmation_text(settings: dict, count: int, text: str) -> None:
    assert (
        form.confirmation_text(settings, "AwesomeMARCfile.xml", count, LABELS) == text
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"error": {"code": "invalid_marc", "message": "Record 3 is bad"}},
            "Record 3 is bad",
        ),
        (
            {"detail": "Missing boundary in multipart."},
            "Missing boundary in multipart.",
        ),
        ({"error": {"message": ""}}, "It didn't work"),
        (None, "It didn't work"),
        ("text", "It didn't work"),
    ],
)
def test_error_message_uses_the_api_message_or_the_fallback(
    body: object, message: str
) -> None:
    assert form.error_message(body, "It didn't work") == message


def test_clearing_deletes_only_this_forms_upload() -> None:
    assert form.deletes_upload_on_clear({"upload_id": UPLOAD, "from_job": False})
    assert not form.deletes_upload_on_clear({"upload_id": UPLOAD, "from_job": True})


# ---- A job's page ---------------------------------------------------------------

IMPORT = {"name": "import", "href": "/r/import"}
DUPLICATES = {"name": "duplicates", "href": "/r/duplicates"}
SAVED_NOTHING = "It was a dry run, so nothing was saved."


def view(job: dict, cancelled_here: bool = False, user_id: str = USER) -> dict:
    return job_page.status_view(job, user_id, LABELS, cancelled_here)


def test_it_polls_every_five_seconds_until_the_job_finishes() -> None:
    assert job_page.POLL_SECONDS == 5
    assert job_page.UNFINISHED == frozenset({"queued", "running"})


@pytest.mark.parametrize(
    ("state", "dry_run", "reports", "cancelled_here", "status", "message"),
    [
        ("queued", False, [], False, "Queued", None),
        ("running", True, [], False, "Running…", None),
        ("success", False, [IMPORT], False, "Finished", None),
        ("success", True, [IMPORT], False, "Finished (dry run, nothing saved)", None),
        (
            "failed",
            False,
            [IMPORT],
            False,
            "Failed",
            (
                "Some records weren't loaded; the import report says why. "
                "The other records were saved."
            ),
        ),
        (
            "failed",
            True,
            [IMPORT],
            False,
            "Failed",
            "Some records couldn't be loaded; the import report says why. "
            + SAVED_NOTHING,
        ),
        (
            "failed",
            False,
            [],
            False,
            "Stopped",
            (
                "Stopped before it finished. There's no import report; "
                "any records it had already loaded stay saved."
            ),
        ),
        (
            "failed",
            False,
            [],
            True,
            "Cancelled",
            "Cancelling stops the load. Records already saved stay saved.",
        ),
    ],
)
def test_status_wording(
    state: str,
    dry_run: bool,
    reports: list,
    cancelled_here: bool,
    status: str,
    message: str | None,
) -> None:
    job = a_job(state=state, options={**REPLACE, "dry_run": dry_run}, reports=reports)

    shown = view(job, cancelled_here)

    assert (shown["status"], shown["message"]) == (status, message)


@pytest.mark.parametrize(
    ("changes", "user_id", "started_by"),
    [
        ({"username": "developer"}, USER, "developer"),
        ({"username": None}, USER, "you"),
        ({"username": None}, "someone-else", "another user"),
    ],
)
def test_started_by(changes: dict, user_id: str, started_by: str) -> None:
    details = dict(view(a_job(**changes), user_id=user_id)["details"])
    assert details["Started by"] == started_by


@pytest.mark.parametrize(
    ("state", "can_cancel"),
    [("queued", True), ("running", True), ("success", False), ("failed", False)],
)
def test_only_the_owner_can_cancel_an_unfinished_job(
    state: str, can_cancel: bool
) -> None:
    assert view(a_job(state=state))["can_cancel"] is can_cancel
    assert view(a_job(state=state), user_id="someone-else")["can_cancel"] is False


def test_a_job_just_cancelled_here_cant_be_cancelled_again() -> None:
    assert view(a_job(state="running"), cancelled_here=True)["can_cancel"] is False


@pytest.mark.parametrize(
    ("state", "can_run_again"),
    [("running", False), ("success", True), ("failed", True)],
)
def test_only_the_owner_can_run_a_finished_job_again(
    state: str, can_run_again: bool
) -> None:
    assert view(a_job(state=state))["can_run_again"] is can_run_again
    assert view(a_job(state=state), user_id="someone-else")["can_run_again"] is False


def test_report_links_name_the_file() -> None:
    assert view(a_job(reports=[IMPORT, DUPLICATES]))["reports"] == [
        {"text": "Download import report for records.mrc", "href": "/r/import"},
        {"text": "Download duplicates report for records.mrc", "href": "/r/duplicates"},
    ]
    assert view(a_job(filename=None, reports=[IMPORT]))["reports"] == [
        {"text": "Download import report for this job", "href": "/r/import"},
    ]


def test_details_list_every_option_one_per_row() -> None:
    job = a_job(
        job_id="toolbox__20261208T140210_abc",
        filename="AwesomeMARCfile.xml",
        record_count=3657,
        username="developer",
        options={**DEFAULTS, "duplicate_report": True},
    )

    assert view(job)["details"] == [
        ["File", "AwesomeMARCfile.xml"],
        ["Records", "3,657"],
        ["Dry run", "Yes"],
        ["When duplicate found in Blue Core", "Do nothing and report"],
        ["Duplicates report", "Yes"],
        ["Export to user's LSP", "No"],
        ["Started by", "developer"],
        ["Job ID", "toolbox__20261208T140210_abc"],
    ]


def test_details_count_one_record_and_say_no() -> None:
    details = dict(view(a_job(options=REPLACE, record_count=1))["details"])

    assert details["Records"] == "1"
    assert details["Dry run"] == "No"
    assert details["When duplicate found in Blue Core"] == "Replace existing entity"


def test_times_are_listed_only_when_known() -> None:
    job = a_job(
        queued_at="2026-12-08T14:02:10Z",
        started_at="2026-12-08T14:02:12Z",
        ended_at=None,
    )

    assert view(job)["times"] == [
        ["Queued", "2026-12-08T14:02:10Z"],
        ["Started", "2026-12-08T14:02:12Z"],
    ]
    assert view(a_job())["times"] == []


def test_a_job_without_toolbox_options_still_shows() -> None:
    shown = view(
        a_job(
            options=None,
            filename=None,
            record_count=None,
            username=None,
            state="failed",
            reports=[IMPORT],
        )
    )

    assert shown["details"] == [
        ["File", "MARC file"],
        ["Records", "unknown"],
        ["Started by", "you"],
        ["Job ID", "toolbox__1"],
    ]
    assert shown["status"] == "Failed"


def test_job_api_url_quotes_the_id() -> None:
    assert job_page.job_api_url("/a", "x/y z", "cancel") == "/a/jobs/x%2Fy%20z/cancel"
    assert job_page.job_api_url("/a", "toolbox__1") == "/a/jobs/toolbox__1"


@pytest.mark.parametrize(
    ("options", "summary"),
    [
        (
            {**DEFAULTS, "duplicate_report": True},
            "Dry run · Do nothing and report · Duplicates report",
        ),
        (REPLACE, "Replace existing entity · Duplicates report"),
        ({**REPLACE, "duplicate_report": False}, "Replace existing entity"),
        (None, "—"),
    ],
)
def test_options_summary(options: dict | None, summary: str) -> None:
    assert job_page.options_summary(options, LABELS) == summary


# ---- Showing a report -----------------------------------------------------------

HEADER = "record,001,003,title,status,work,instance,source_uri,note\r\n"


def a_report(*statuses: str) -> str:
    rows = [
        f'{n},rec{n},DLC,"Title, {n}",{status},https://bcld.info/works/{n},'
        f"https://bcld.info/instances/{n},urn:x:{n},\r\n"
        for n, status in enumerate(statuses, start=1)
    ]
    return HEADER + "".join(rows)


def test_a_report_parses_into_rows() -> None:
    [row] = report.parse_report(a_report("created"))

    assert row["record"] == "1"
    assert row["title"] == "Title, 1"
    assert row["work"] == "https://bcld.info/works/1"
    assert row["note"] == ""


def test_an_empty_or_header_only_report_has_no_rows() -> None:
    assert report.parse_report("") == []
    assert report.parse_report(HEADER) == []


def test_counts_list_statuses_in_a_fixed_order() -> None:
    rows = report.parse_report(
        a_report("skipped", "created", "failed", "created", "replaced")
    )

    assert report.status_counts(rows) == "2 created · 1 replaced · 1 skipped · 1 failed"


def test_dry_run_and_unknown_statuses_are_counted_too() -> None:
    rows = report.parse_report(a_report("would skip", "would create", "odd"))

    assert report.status_counts(rows) == "1 would create · 1 would skip · 1 odd"
    assert report.statuses(rows) == ["would create", "would skip", "odd"]


def test_filtering_by_status() -> None:
    rows = report.parse_report(a_report("created", "failed", "created"))

    assert [r["record"] for r in report.filtered(rows, "failed")] == ["2"]
    assert len(report.filtered(rows, "")) == 3


@pytest.mark.parametrize(
    ("number", "first", "last", "has_previous", "has_next", "label"),
    [
        (1, 1, 100, False, True, "Rows 1–100 of 250"),
        (2, 101, 200, True, True, "Rows 101–200 of 250"),
        (3, 201, 250, True, False, "Rows 201–250 of 250"),
        (9, 201, 250, True, False, "Rows 201–250 of 250"),
        (0, 1, 100, False, True, "Rows 1–100 of 250"),
    ],
)
def test_pages_of_a_hundred(
    number: int, first: int, last: int, has_previous: bool, has_next: bool, label: str
) -> None:
    rows = report.parse_report(a_report(*["created"] * 250))

    shown = report.page_of(rows, number)

    assert report.PAGE_SIZE == 100
    assert [r["record"] for r in shown["rows"]] == [
        str(n) for n in range(first, last + 1)
    ]
    assert shown["number"] == (3 if number > 3 else max(number, 1))
    assert (shown["has_previous"], shown["has_next"]) == (has_previous, has_next)
    assert shown["label"] == label


def test_a_page_of_nothing() -> None:
    shown = report.page_of([], 1)

    assert shown["rows"] == []
    assert shown["label"] == "No rows"
    assert (shown["has_previous"], shown["has_next"]) == (False, False)


def test_thousands_are_separated_in_the_label() -> None:
    rows = report.parse_report(a_report(*["created"] * 1001))

    assert report.page_of(rows, 11)["label"] == "Rows 1,001–1,001 of 1,001"


def test_work_and_instance_cells_link_to_blue_core_in_the_same_frame() -> None:
    uri = "http://localhost/works/1"

    # Airflow's iframe sandbox blocks links that target another window, so
    # the cell has no target.
    assert report.cell("work", uri) == {
        "text": "",
        "links": [{"text": "Work", "href": uri, "title": uri}],
    }
    assert report.cell("instance", "") == {"text": "", "links": []}
    assert report.cell("title", "A title") == {"text": "A title", "links": []}


def test_a_cell_with_several_uris_links_to_each() -> None:
    first, second = "https://bcld.info/instances/a", "https://bcld.info/instances/b"

    assert report.cell("instance", f"{first} {second}")["links"] == [
        {"text": "Instance 1", "href": first, "title": first},
        {"text": "Instance 2", "href": second, "title": second},
    ]


def test_only_web_addresses_become_links() -> None:
    assert report.cell("work", "javascript:alert(1)") == {
        "text": "javascript:alert(1)",
        "links": [],
    }


# ---- The pages' classes, with a fake DOM ---------------------------------------

JOB_CONFIG = {
    "user_id": USER,
    "api": "/api",
    "job_id": "toolbox__1",
    "form_href": "/form",
    "policy_labels": LABELS,
}


def test_a_settings_save_error_stays_after_the_job_loads(
    proxies: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fetch_json(_window, _url: str, _method: str = "GET"):
        return 200, a_job()

    monkeypatch.setattr(job_page, "fetch_json", fetch_json)
    document = FakeDocument()
    window = FakeWindow(session={job_page.SAVE_ERROR_KEY: "Storage is full"})

    asyncio.run(job_page.JobPage(document, window, JOB_CONFIG).start())

    assert document.getElementById("job-save-error").textContent == (
        "Your settings weren't saved: Storage is full"
    )
    assert job_page.SAVE_ERROR_KEY not in window.sessionStorage.items


FORM_CONFIG = {
    "user_id": USER,
    "api": "/api",
    "job_href": "/jobs/",
    "defaults": DEFAULTS,
    "unavailable_options": UNAVAILABLE_OPTIONS,
    "unavailable_policies": UNAVAILABLE_POLICIES,
    "policy_labels": LABELS,
}
# What can change the staged file, so is disabled while a request is out.
FILE_CONTROLS = ("marc-file", "upload-clear", "form-cancel")


def form_for() -> tuple:
    document, window = FakeDocument(), FakeWindow()
    return form.MarcForm(document, window, None, FORM_CONFIG), document, window


def disabled_controls(document: FakeDocument) -> dict[str, bool]:
    return {name: document.getElementById(name).disabled for name in FILE_CONTROLS}


def test_the_file_cant_change_while_it_uploads(proxies: list) -> None:
    marc_form, document, window = form_for()
    document.getElementById("marc-file").files = FakeFiles("records.mrc")
    window.responses["/api/uploads"] = FakeResponse(
        201,
        {
            "upload_id": UPLOAD,
            "filename": "records.mrc",
            "record_count": 3,
            "preview_marcxml": "<record/>",
        },
    )
    during: list[dict[str, bool]] = []
    window.on_fetch = lambda _url: during.append(disabled_controls(document))

    asyncio.run(marc_form.on_file(None))

    assert during == [dict.fromkeys(FILE_CONTROLS, True)]
    assert disabled_controls(document) == dict.fromkeys(FILE_CONTROLS, False)
    assert marc_form.staged["upload_id"] == UPLOAD


def test_the_file_cant_change_while_run_again_loads_the_job(proxies: list) -> None:
    marc_form, document, window = form_for()
    window.responses["/api/jobs/toolbox__1"] = FakeResponse(200, a_job())
    window.responses[f"/api/uploads/{UPLOAD}/marcxml"] = FakeResponse(200)
    during: list[dict[str, bool]] = []
    window.on_fetch = lambda _url: during.append(disabled_controls(document))

    asyncio.run(marc_form.restore_job("toolbox__1"))

    assert during[0] == dict.fromkeys(FILE_CONTROLS, True)
    assert disabled_controls(document) == dict.fromkeys(FILE_CONTROLS, False)


def test_run_again_stages_the_upload_while_it_is_still_there(proxies: list) -> None:
    marc_form, _document, window = form_for()
    window.responses["/api/jobs/toolbox__1"] = FakeResponse(200, a_job())
    window.responses[f"/api/uploads/{UPLOAD}/marcxml"] = FakeResponse(200)

    asyncio.run(marc_form.restore_job("toolbox__1"))

    assert marc_form.staged["upload_id"] == UPLOAD
    # It checked the upload is there without downloading it.
    [controller] = window.controllers
    assert controller.aborted


def test_run_again_asks_for_the_file_when_its_upload_is_gone(proxies: list) -> None:
    marc_form, document, window = form_for()
    window.responses["/api/jobs/toolbox__1"] = FakeResponse(200, a_job())
    # No response for the upload: the fake answers 404.

    asyncio.run(marc_form.restore_job("toolbox__1"))

    assert marc_form.staged is None
    assert document.getElementById("form-notes").textContent == form.UPLOAD_GONE
    assert document.getElementById("form-submit").disabled


TWO_REPORTS = [
    {"name": "import", "href": "/import.csv"},
    {"name": "duplicates", "href": "/duplicates.csv"},
]
IMPORT_CSV = "record,001,title,status\n1,a,Alpha,created\n"


def report_view_for(monkeypatch: pytest.MonkeyPatch, answers: dict) -> tuple:
    """A ReportView whose fetches of each URL return ``answers[url]``.

    An answer may be an asyncio.Future, which the fetch waits on.
    """

    async def fetch_text(_window, url: str):
        answer = answers[url]
        return await answer if isinstance(answer, asyncio.Future) else answer

    monkeypatch.setattr(report, "fetch_text", fetch_text)
    document = FakeDocument()
    return report.ReportView(document, None, TWO_REPORTS), document


def test_a_report_that_fails_to_load_leaves_none_of_the_last_ones_rows(
    monkeypatch: pytest.MonkeyPatch, proxies: list
) -> None:
    view, document = report_view_for(
        monkeypatch, {"/import.csv": (200, IMPORT_CSV), "/duplicates.csv": (500, "")}
    )
    asyncio.run(view.start())

    asyncio.run(view.load("duplicates"))
    document.getElementById("report-status").value = ""
    view._on_status(None)

    assert document.getElementById("report-table").hidden
    assert document.getElementById("report-rows").children == []
    assert document.getElementById("report-status").children == []
    assert document.getElementById("report-range").textContent == "No rows"
    assert document.getElementById("report-next").disabled


def test_the_report_last_chosen_is_shown_when_an_earlier_one_lands_last(
    monkeypatch: pytest.MonkeyPatch, proxies: list
) -> None:
    async def run() -> FakeDocument:
        slow_import = asyncio.get_running_loop().create_future()
        dupes_csv = "record,001,title,status\n1,b,Beta,skipped\n2,c,Gamma,skipped\n"
        view, document = report_view_for(
            monkeypatch,
            {"/import.csv": slow_import, "/duplicates.csv": (200, dupes_csv)},
        )
        first = asyncio.ensure_future(view.load("import"))
        await asyncio.sleep(0)
        await view.load("duplicates")
        slow_import.set_result((200, IMPORT_CSV))
        await first
        return document

    document = asyncio.run(run())

    assert len(document.getElementById("report-rows").children) == 2
    assert document.getElementById("report-counts").textContent == "2 skipped"


def test_the_job_page_waits_longer_after_each_failed_check(
    proxies: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = [(502, None)] * 5 + [(200, a_job())]

    async def fetch_json(_window, _url: str, _method: str = "GET"):
        return answers.pop(0)

    async def show_report(_self) -> None:
        pass

    waits: list[float] = []
    sleep = asyncio.sleep

    async def no_wait(seconds: float) -> None:
        waits.append(seconds)
        await sleep(0)

    monkeypatch.setattr(job_page, "fetch_json", fetch_json)
    monkeypatch.setattr(job_page.JobPage, "show_report", show_report)
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    document = FakeDocument()

    asyncio.run(job_page.JobPage(document, FakeWindow(), JOB_CONFIG).start())

    assert waits == [10, 20, 40, 60, 60]
    assert document.getElementById("job-poll-status").textContent == ""


def test_backoff_doubles_up_to_a_minute() -> None:
    assert [job_page.backoff(5, failures) for failures in range(6)] == [
        5,
        10,
        20,
        40,
        60,
        60,
    ]
    assert job_page.backoff(10, 0) == 10
    assert job_page.MAX_POLL_SECONDS == 60
