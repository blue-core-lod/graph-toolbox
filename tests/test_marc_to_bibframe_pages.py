"""Tests for the MARC to BIBFRAME form and job pages (graph-toolbox #40).

The pages are rendered by the server and filled in by their browser code
(static/py/marc_to_bibframe.py and marc_job.py), whose logic is tested in
test_marc_to_bibframe_browser.py.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from bluecore_graph_toolbox import deps
from bluecore_graph_toolbox.marc_bibframe_operations import page
from bluecore_graph_toolbox.plugin import STATIC_DIR

FORM = "/marc-to-bibframe"
JOB_PAGE = "/marc-to-bibframe/jobs/toolbox__20261208T120000_abc"


@pytest.fixture
def form_html(signed_in_client: TestClient) -> str:
    response = signed_in_client.get(FORM)
    assert response.status_code == 200
    return response.text


@pytest.fixture
def job_html(signed_in_client: TestClient) -> str:
    response = signed_in_client.get(JOB_PAGE)
    assert response.status_code == 200
    return response.text


def config_block(text: str, block_id: str) -> dict:
    [raw] = re.findall(
        rf'<script type="application/json" id="{block_id}">(.*?)</script>', text
    )
    return json.loads(raw)


def input_tag(text: str, input_id: str) -> str:
    [tag] = re.findall(rf'<input\b[^>]*\bid="{input_id}"[^>]*>', text)
    return tag


@pytest.mark.parametrize("path", [FORM, JOB_PAGE])
def test_pages_require_sign_in(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("fixture", ["form_html", "job_html"])
def test_marc_to_bibframe_is_current_in_the_menu(
    request: pytest.FixtureRequest, fixture: str, root_path: str
) -> None:
    text = request.getfixturevalue(fixture)
    [current] = re.findall(r'<a[^>]*aria-current="page"[^>]*>', text)
    assert f'href="{root_path}/graph-toolbox/marc-to-bibframe"' in current


def test_form_lists_options_and_policies_in_design_order(form_html: str) -> None:
    labels = [
        html.unescape(re.sub(r"<[^>]+>", "", label)).strip()
        for label in re.findall(
            r'<label for="(?:opt|policy)-[^"]+"[^>]*>(.*?)</label>',
            form_html,
            re.DOTALL,
        )
    ]
    assert labels == [label for _, label in page.OPTIONS] + [
        label for _, label in page.POLICIES
    ]


def test_unavailable_choices_are_disabled_with_a_note(form_html: str) -> None:
    disabled = re.findall(r'<input\b[^>]*\bid="([^"]+)"[^>]*\bdisabled\b', form_html)
    assert disabled == ["opt-export_to_lsp", "policy-export_only"]
    for input_id in disabled:
        after = form_html.split(f'id="{input_id}"', 1)[1].split("</div>", 1)[0]
        assert page.UNAVAILABLE_NOTE in after, input_id


def test_defaults_are_checked(form_html: str) -> None:
    assert " checked" in input_tag(form_html, "opt-dry_run")
    assert " checked" in input_tag(form_html, "policy-skip_report")
    for input_id in ["opt-duplicate_report", "opt-export_to_lsp"]:
        assert " checked" not in input_tag(form_html, input_id), input_id
    checked_policies = re.findall(
        r'<input\b[^>]*name="duplicate_policy"[^>]*\bchecked\b', form_html
    )
    assert len(checked_policies) == 1


def test_file_input_accepts_marc_suffixes(form_html: str) -> None:
    accept = ",".join(sorted(deps.MARC_SUFFIXES))
    assert f'accept="{accept}"' in input_tag(form_html, "marc-file")


def test_form_has_a_confirmation_dialog(form_html: str) -> None:
    assert re.search(r'<dialog\b[^>]*id="confirm-dialog"', form_html)


def test_form_config(form_html: str, root_path: str) -> None:
    config = config_block(form_html, "marc-form-config")

    assert config == page.form_config("/graph-toolbox", "<b>cataloger</b>")
    assert config["user_id"] == "<b>cataloger</b>"
    assert config["api"] == f"{root_path}/graph-toolbox/marc-bibframe-operations"
    assert config["job_href"] == f"{root_path}/graph-toolbox/marc-to-bibframe/jobs/"
    assert config["defaults"] == page.DEFAULTS
    assert config["unavailable_options"] == ["export_to_lsp"]
    assert config["unavailable_policies"] == ["export_only"]
    assert config["policy_labels"] == dict(page.POLICIES)


def test_defaults_are_the_dags_safest() -> None:
    assert page.DEFAULTS == {
        "duplicate_policy": "skip_report",
        "duplicate_report": False,
        "export_to_lsp": False,
        "dry_run": True,
    }


def test_job_page_config(job_html: str, root_path: str) -> None:
    config = config_block(job_html, "marc-job-config")

    assert config == {
        "user_id": "<b>cataloger</b>",
        "api": f"{root_path}/graph-toolbox/marc-bibframe-operations",
        "job_id": "toolbox__20261208T120000_abc",
        "form_href": f"{root_path}/graph-toolbox/marc-to-bibframe",
        "policy_labels": dict(page.POLICIES),
    }


def test_job_page_links_to_the_dag_run_in_airflow(
    signed_in_client: TestClient, root_path: str
) -> None:
    text = signed_in_client.get(f"{FORM}/jobs/{quote('a&b', safe='')}").text

    [link] = re.findall(r'<a\b[^>]*id="job-run-link"[^>]*>', text)
    assert f'href="{root_path}/dags/marc_loader/runs/a%26b"' in link
    # Airflow's iframe sandbox blocks links that target another window.
    assert "target=" not in link


def test_job_page_carries_the_job_id_only_as_json(
    signed_in_client: TestClient,
) -> None:
    text = signed_in_client.get(f"{FORM}/jobs/{quote('<i>x&y', safe='')}").text

    assert "<i>x" not in text
    assert config_block(text, "marc-job-config")["job_id"] == "<i>x&y"


def pyscript_files(text: str) -> dict[str, str]:
    [raw] = re.findall(r"<script type=\"py\" config='([^']*)'>", text)
    return json.loads(html.unescape(raw))["files"]


@pytest.mark.parametrize(
    ("fixture", "modules"),
    [
        ("form_html", ["./marc_to_bibframe.py", "./saved.py"]),
        ("job_html", ["./marc_job.py", "./marc_report.py"]),
    ],
)
def test_pyscript_loads_the_pages_modules(
    request: pytest.FixtureRequest, fixture: str, modules: list[str], root_path: str
) -> None:
    files = pyscript_files(request.getfixturevalue(fixture))
    static = f"{root_path}/graph-toolbox/static"

    assert sorted(files.values()) == modules
    for url, name in files.items():
        path, version = url.split("?v=")
        assert path == f"{static}/py/{name[2:]}"
        digest = hashlib.sha256((STATIC_DIR / "py" / name[2:]).read_bytes())
        assert version == digest.hexdigest()[:12]
