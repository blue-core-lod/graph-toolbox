"""Tests for the Toolbox Dashboard page (graph-toolbox #38).

The page is rendered by the server; its Pinned searches and Saved settings rows
are filled in the browser by static/py/dashboard.py, whose row logic is tested
here by loading it the same way test_saved.py loads saved.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import importlib.util
import json
import re
import sys
from types import ModuleType

import pytest
from fake_dom import FakeDocument, FakeElement
from fastapi.testclient import TestClient

from bluecore_graph_toolbox import nav
from bluecore_graph_toolbox.dashboard import page
from bluecore_graph_toolbox.marc_bibframe_operations import page as marc_page
from bluecore_graph_toolbox.plugin import STATIC_DIR

# ---- The page ---------------------------------------------------------------


@pytest.fixture
def dashboard_html(signed_in_client: TestClient) -> str:
    response = signed_in_client.get("/")
    assert response.status_code == 200
    return response.text


def config_block(text: str) -> dict:
    [raw] = re.findall(
        r'<script type="application/json" id="dashboard-config">(.*?)</script>', text
    )
    return json.loads(raw)


def test_dashboard_requires_sign_in(client: TestClient) -> None:
    assert client.get("/").status_code == 401


def test_dashboard_has_heading_and_three_collapsible_sections(
    dashboard_html: str,
) -> None:
    assert '<h1 class="dashboard-title">Toolbox dashboard</h1>' in dashboard_html
    headings = re.findall(
        r'<details class="dashboard-section" id="[^"]+" data-remember open>\s*'
        r"<summary>\s*"
        r'<h2 class="dashboard-section__heading">\s*([^<]+?)\s*<',
        dashboard_html,
    )
    assert headings == ["Pinned searches", "Saved settings", "Job status"]


def test_sections_remember_open_or_closed(dashboard_html: str, root_path: str) -> None:
    ids = re.findall(
        r'<details class="dashboard-section" id="([^"]+)" data-remember', dashboard_html
    )
    assert ids == ["pinned-searches", "saved-settings", "job-status"]
    assert (
        f'<script src="{root_path}/graph-toolbox/static/collapsible-sections.js"></script>'
        in (dashboard_html)
    )


def test_section_memory_script_is_served(client: TestClient) -> None:
    assert client.get("/static/collapsible-sections.js").status_code == 200


def test_table_headers_match_the_design(dashboard_html: str) -> None:
    headers = [
        re.sub(r"<[^>]+>", "", cell).strip()
        for cell in re.findall(r'<th scope="col"[^>]*>(.*?)</th>', dashboard_html)
    ]
    assert headers == [
        "Search",
        "Unpin",
        "Setting name",
        "Type",
        "Last modified",
        "Open",
        "File name",
        "Status",
        "# MARC records",
        "# entities",
        "Job profile",
        "User",
    ]


def test_job_status_starts_with_a_loading_row(dashboard_html: str) -> None:
    [body] = re.findall(
        r'<tbody id="job-status-rows">(.*?)</tbody>', dashboard_html, re.DOTALL
    )
    assert "Loading jobs…" in body
    assert "Job status is coming soon" not in dashboard_html


def test_job_status_has_show_more_and_a_status_line(dashboard_html: str) -> None:
    assert re.search(r'<button[^>]*id="job-status-more"[^>]*hidden', dashboard_html)
    assert 'id="job-status-status" role="status"' in dashboard_html


def test_config_says_where_jobs_come_from(dashboard_html: str, root_path: str) -> None:
    assert config_block(dashboard_html)["jobs"] == {
        "api": f"{root_path}/graph-toolbox/marc-bibframe-operations",
        "job_href": f"{root_path}/graph-toolbox/marc-to-bibframe/jobs/",
        "policy_labels": dict(marc_page.POLICIES),
    }


def test_dashboard_is_current_in_the_menu(dashboard_html: str) -> None:
    [current] = re.findall(r"<a[^>]*aria-current=\"page\"[^>]*>", dashboard_html)
    assert "graph-toolbox/" in current


def test_config_names_the_signed_in_user(dashboard_html: str) -> None:
    # StubUser's id is "<b>cataloger</b>": it must reach the browser intact
    # as JSON, never as markup.
    assert "<b>cataloger</b>" not in dashboard_html
    assert config_block(dashboard_html)["user_id"] == "<b>cataloger</b>"


def test_config_hides_destinations_that_have_no_page(
    dashboard_html: str, root_path: str
) -> None:
    config = config_block(dashboard_html)

    assert config["searches"] == {"sparql": {"href": None}}
    assert config["settings"] == {
        "marc-to-bibframe": {
            "label": "MARC to BIBFRAME",
            "href": f"{root_path}/graph-toolbox/marc-to-bibframe",
        },
        "bulk-update": {"label": "SPARQL update", "href": None},
    }
    assert config["unavailable_note"] == nav.UNAVAILABLE_NOTE


def test_pyscript_loads_both_modules_from_the_plugin(
    dashboard_html: str, root_path: str
) -> None:
    [raw] = re.findall(r"<script type=\"py\" config='([^']*)'>", dashboard_html)
    files = json.loads(html.unescape(raw))["files"]
    static = f"{root_path}/graph-toolbox/static"

    # Each URL carries a hash of the file, so a changed file is a new URL.
    assert sorted(files.values()) == ["./dashboard.py", "./marc_job.py", "./saved.py"]
    for url, name in files.items():
        path, version = url.split("?v=")
        assert path == f"{static}/py/{name[2:]}"
        digest = hashlib.sha256((STATIC_DIR / "py" / name[2:]).read_bytes())
        assert version == digest.hexdigest()[:12]


def test_dashboard_module_is_served(client: TestClient) -> None:
    assert client.get("/static/py/dashboard.py").status_code == 200


def test_destinations_follow_the_menu(
    plugin: ModuleType, root_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Once a tool's page exists, its saved entries link to it.
    menu = tuple(
        nav.NavGroup(
            group.heading,
            tuple(
                nav.NavItem(item.id, item.label, f"/{item.id}")
                if item.path is None
                else item
                for item in group.items
            ),
        )
        for group in nav.MENU
    )
    monkeypatch.setattr(nav, "MENU", menu)

    config = page.client_config("/graph-toolbox", "u")

    assert (
        config["searches"]["sparql"]["href"]
        == f"{root_path}/graph-toolbox/sparql-update"
    )
    assert (
        config["settings"]["bulk-update"]["href"]
        == f"{root_path}/graph-toolbox/sparql-update"
    )


def test_unknown_menu_item_is_an_error() -> None:
    with pytest.raises(ValueError, match="nope"):
        nav.href("/graph-toolbox", "nope")


# ---- Row logic (static/py/dashboard.py) --------------------------------------


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        name, STATIC_DIR / "py" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


saved = _load("saved")
marc_job = _load("marc_job")
dashboard = _load("dashboard")

NOTE = "Coming soon"


def entry(kind: str, operation: str, **fields) -> saved.Entry:
    values = {
        "id": "id 1",
        "kind": kind,
        "name": "My entry",
        "operation": operation,
        "payload": {},
        "created": "2026-08-01T10:00:00+00:00",
        "modified": "2026-08-20T10:00:00+00:00",
        "user": "u",
        "schema_version": saved.SCHEMA_VERSION,
    }
    return saved.Entry(**{**values, **fields})


def test_search_row_links_to_its_page_with_the_id() -> None:
    [row] = dashboard.search_rows(
        [entry(saved.SEARCH, "sparql")], {"sparql": {"href": "/t/search"}}, NOTE
    )

    assert row == {
        "id": "id 1",
        "name": "My entry",
        "href": "/t/search?search=id%201",
        "note": None,
    }


def test_search_row_without_a_page_is_not_a_link() -> None:
    [row] = dashboard.search_rows(
        [entry(saved.SEARCH, "sparql")], {"sparql": {"href": None}}, NOTE
    )

    assert (row["href"], row["note"]) == (None, NOTE)


def test_search_from_a_newer_toolbox_is_listed_but_not_linked() -> None:
    [row] = dashboard.search_rows(
        [entry(saved.SEARCH, "ai-search")], {"sparql": {"href": "/t/search"}}, NOTE
    )

    assert (row["name"], row["href"], row["note"]) == (
        "My entry",
        None,
        dashboard.CANT_OPEN,
    )


def test_setting_row_has_type_date_and_link() -> None:
    types = {"marc-to-bibframe": {"label": "MARC to BIBFRAME", "href": "/t/m2bf"}}

    [row] = dashboard.setting_rows(
        [entry(saved.SETTING, "marc-to-bibframe")], types, NOTE
    )

    assert row == {
        "id": "id 1",
        "name": "My entry",
        "type": "MARC to BIBFRAME",
        "modified": "2026-08-20",
        "href": "/t/m2bf?setting=id%201",
        "note": None,
    }


def test_setting_row_without_a_page_says_coming_soon() -> None:
    types = {"bulk-update": {"label": "SPARQL update", "href": None}}

    [row] = dashboard.setting_rows([entry(saved.SETTING, "bulk-update")], types, NOTE)

    assert (row["type"], row["href"], row["note"]) == ("SPARQL update", None, NOTE)


def test_setting_from_a_newer_toolbox_is_listed_but_not_linked() -> None:
    [row] = dashboard.setting_rows([entry(saved.SETTING, "load-rdf")], {}, NOTE)

    assert (row["type"], row["href"], row["note"]) == (
        dashboard.NEWER_TOOLBOX,
        None,
        dashboard.CANT_OPEN,
    )


def test_ids_are_escaped_in_links() -> None:
    [row] = dashboard.search_rows(
        [entry(saved.SEARCH, "sparql", id="a&b=c")],
        {"sparql": {"href": "/t/search"}},
        NOTE,
    )

    assert row["href"] == "/t/search?search=a%26b%3Dc"


def test_setting_types_cover_every_saveable_operation() -> None:
    assert set(page.SETTING_TYPES) == saved.OPERATIONS[saved.SETTING]
    assert set(page.SEARCH_PAGES) == saved.OPERATIONS[saved.SEARCH]


def test_supported_setting_the_server_did_not_describe_is_not_blamed_on_a_newer_toolbox() -> (
    None
):
    [row] = dashboard.setting_rows([entry(saved.SETTING, "bulk-update")], {}, NOTE)

    assert (row["type"], row["href"], row["note"]) == ("bulk-update", None, NOTE)


# ---- Unpin (Dashboard class, with a fake DOM) --------------------------------


class FakeStore:
    available = True

    def __init__(self, ids: list[str]) -> None:
        self.ids = ids

    def list(self, _kind: str) -> list:
        return [
            entry(saved.SEARCH, "sparql", id=i, name=f"Search {i}") for i in self.ids
        ]

    def delete(self, _kind: str, entry_id: str) -> bool:
        if entry_id not in self.ids:
            return False
        self.ids.remove(entry_id)
        return True


def board_for(store: FakeStore) -> tuple:
    document = FakeDocument()
    config = {"searches": {"sparql": {"href": "/t/search"}}, "unavailable_note": NOTE}
    return dashboard.Dashboard(document, store, config), document


def unpin_buttons(document: FakeDocument) -> list[FakeElement]:
    rows = document.getElementById("pinned-searches-rows").children
    return [tr.children[1].children[0] for tr in rows]


class JsNull:
    """Stands in for Pyodide's JsNull: falsy, but not None."""

    def __bool__(self) -> bool:
        return False


def click(document: FakeDocument, button: FakeElement | JsNull) -> None:
    class Event:
        class target:
            @staticmethod
            def closest(_selector):
                return button

    for listener in document.getElementById("pinned-searches-rows").listeners:
        listener(Event)


def test_rerendering_does_not_create_more_click_handlers(proxies: list) -> None:
    board, document = board_for(FakeStore(["s0", "s1", "s2"]))

    board.render_searches()
    board.render_searches()

    assert len(proxies) == 1
    assert len(document.getElementById("pinned-searches-rows").listeners) == 1


def test_unpin_button_removes_its_search(proxies: list) -> None:
    store = FakeStore(["s0", "s1"])
    board, document = board_for(store)
    board.render_searches()

    click(document, unpin_buttons(document)[0])

    assert store.ids == ["s1"]
    assert len(unpin_buttons(document)) == 1
    assert document.getElementById("pinned-searches-status").textContent == (
        "Unpinned Search s0."
    )


def test_unpin_of_an_already_removed_search_says_so(proxies: list) -> None:
    store = FakeStore(["s0", "s1"])
    board, document = board_for(store)
    board.render_searches()
    store.ids.remove("s0")  # e.g. unpinned in another tab

    click(document, unpin_buttons(document)[0])

    assert document.getElementById("pinned-searches-status").textContent == (
        "Search s0 was already unpinned."
    )
    assert len(unpin_buttons(document)) == 1


def test_click_outside_an_unpin_button_does_nothing(proxies: list) -> None:
    store = FakeStore(["s0"])
    board, document = board_for(store)
    board.render_searches()

    click(document, JsNull())  # closest() found no Unpin button

    assert store.ids == ["s0"]
    assert document.getElementById("pinned-searches-status").textContent == ""


# ---- Job status (graph-toolbox #61) -----------------------------------------

LABELS = dict(marc_page.POLICIES)
JOB = {
    "job_id": "toolbox__1/x",
    "user_uid": "u1",
    "username": "developer",
    "upload_id": None,
    "filename": "records.mrc",
    "record_count": 3657,
    "state": "running",
    "options": {
        "duplicate_policy": "skip_report",
        "duplicate_report": True,
        "export_to_lsp": False,
        "dry_run": True,
    },
    "reports": [],
}


def test_job_rows_describe_each_job() -> None:
    [row] = dashboard.job_rows([JOB], "u1", LABELS, "/t/marc-to-bibframe/jobs/")

    assert row == {
        "file": "records.mrc",
        "href": "/t/marc-to-bibframe/jobs/toolbox__1%2Fx",
        "status": "Running…",
        "records": "3,657",
        "entities": "",
        "profile": "Dry run · Do nothing and report · Duplicates report",
        "user": "developer",
    }


def test_job_rows_mark_what_isnt_recorded() -> None:
    job = {
        **JOB,
        "filename": None,
        "record_count": None,
        "username": None,
        "options": None,
        "state": "failed",
    }

    [row] = dashboard.job_rows([job], "u1", LABELS, "/j/")

    assert row["file"] == "MARC file"
    assert row["records"] == "—"
    assert row["entities"] == ""
    assert row["profile"] == "—"
    assert row["user"] == "—"
    assert row["status"] == "Stopped"


def test_job_rows_use_the_job_pages_status_wording() -> None:
    for state in ["queued", "running", "success", "failed"]:
        job = {**JOB, "state": state}
        [row] = dashboard.job_rows([job], "u1", LABELS, "/j/")
        assert row["status"] == marc_job.status_view(job, "u1", LABELS, False)["status"]


def test_job_rows_keep_the_apis_order() -> None:
    jobs = [{**JOB, "filename": name} for name in ["new.mrc", "old.mrc"]]

    rows = dashboard.job_rows(jobs, "u1", LABELS, "/j/")

    assert [row["file"] for row in rows] == ["new.mrc", "old.mrc"]


def test_jobs_refresh_while_any_is_unfinished() -> None:
    assert dashboard.JOBS_REFRESH_SECONDS == 10
    assert dashboard.any_unfinished([{**JOB, "state": "success"}, JOB])
    assert not dashboard.any_unfinished([{**JOB, "state": "success"}])


# ---- Job status table (JobStatus class, with a fake DOM) ---------------------


def job_status_for(monkeypatch: pytest.MonkeyPatch, answers: list) -> tuple:
    """A JobStatus whose fetches return ``answers`` in turn, (status, body) each.

    An answer may be an asyncio.Future, which the fetch waits on.
    """
    document = FakeDocument()
    asked: list[str] = []

    async def fetch_json(_window, url: str, _method: str = "GET"):
        asked.append(url)
        answer = answers.pop(0)
        return await answer if isinstance(answer, asyncio.Future) else answer

    monkeypatch.setattr(marc_job, "fetch_json", fetch_json)
    config = {
        "user_id": "u1",
        "jobs": {"api": "/api", "job_href": "/j/", "policy_labels": LABELS},
    }
    return dashboard.JobStatus(document, None, config), document, asked


def page_of_jobs(count: int, more: bool = True) -> tuple[int, dict]:
    jobs = [{**JOB, "job_id": f"j{n}", "state": "success"} for n in range(count)]
    return 200, {"jobs": jobs, "next_cursor": "next" if more else None}


def shown_rows(document: FakeDocument) -> int:
    return len(document.getElementById("job-status-rows").children)


def test_a_failed_show_more_keeps_the_rows_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs, document, asked = job_status_for(
        monkeypatch, [page_of_jobs(25), (500, None), page_of_jobs(50)]
    )
    asyncio.run(jobs.refresh())

    asyncio.run(jobs.show_more())

    assert shown_rows(document) == 25
    assert document.getElementById("job-status-status").textContent == (
        dashboard.MORE_FAILED
    )

    # Trying again asks for the next 25 once, and clears the message.
    asyncio.run(jobs.show_more())

    assert asked[-1] == "/api/jobs?limit=50"
    assert shown_rows(document) == 50
    assert document.getElementById("job-status-status").textContent == ""


def test_show_more_stays_hidden_at_the_most_jobs_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs, document, _ = job_status_for(monkeypatch, [page_of_jobs(100)])
    jobs.limit = dashboard.MAX_PAGE_SIZE

    asyncio.run(jobs.refresh())

    assert document.getElementById("job-status-more").hidden


def test_an_older_response_landing_last_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> FakeDocument:
        poll = asyncio.get_running_loop().create_future()
        jobs, document, _ = job_status_for(
            monkeypatch, [page_of_jobs(25), poll, page_of_jobs(50)]
        )
        await jobs.refresh()
        polling = asyncio.ensure_future(jobs.refresh())  # the 10-second refresh
        await asyncio.sleep(0)
        await jobs.show_more()  # answered first
        poll.set_result(page_of_jobs(25))  # the older answer, last
        await polling
        return document

    assert shown_rows(asyncio.run(scenario())) == 50


def test_one_failed_refresh_keeps_the_job_rows_and_keeps_polling(
    monkeypatch: pytest.MonkeyPatch, proxies: list
) -> None:
    running = {**JOB, "job_id": "j0", "state": "running"}
    jobs, document, asked = job_status_for(
        monkeypatch,
        [
            (200, {"jobs": [running], "next_cursor": None}),
            (502, None),  # one passing failure while the job runs
            (200, {"jobs": [{**running, "state": "success"}], "next_cursor": None}),
        ],
    )
    waits: list[float] = []
    statuses: list[str] = []
    sleep = asyncio.sleep

    async def no_wait(seconds: float) -> None:
        waits.append(seconds)
        statuses.append(document.getElementById("job-status-status").textContent)
        await sleep(0)

    monkeypatch.setattr(asyncio, "sleep", no_wait)

    asyncio.run(jobs.start())

    assert len(asked) == 3
    assert shown_rows(document) == 1
    # It said so while waiting, waited longer after the failure, and cleared
    # the message once a refresh worked.
    assert statuses == ["", dashboard.REFRESH_FAILED]
    assert waits == [10, 20]
    assert document.getElementById("job-status-status").textContent == ""


def test_a_failed_first_load_says_so_and_stops(
    monkeypatch: pytest.MonkeyPatch, proxies: list
) -> None:
    jobs, document, asked = job_status_for(monkeypatch, [(502, None)])

    asyncio.run(jobs.start())

    assert len(asked) == 1
    [row] = document.getElementById("job-status-rows").children
    assert row.children[0].textContent == dashboard.JOBS_FAILED
