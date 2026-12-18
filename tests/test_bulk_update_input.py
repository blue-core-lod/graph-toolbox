"""Tests for the bulk-update input checks (graph-toolbox #54, PR 3a).

These are pure functions with no route yet. PR 3b tests
``POST /sparql/bulk-update``, which calls them, and only checks there that a
CSV error reaches the caller.
"""

from __future__ import annotations

import csv
import pathlib
import uuid

import pytest
from bluecore_airflow_common.integration import errors
from conftest import SETTINGS
from pydantic import ValidationError

from bluecore_graph_toolbox.sparql import bulk_update, limits
from bluecore_graph_toolbox.sparql.bulk_update import (
    BulkUpdateRequest,
    CsvRejected,
    dag_conf,
    is_resource_uri,
    read_uri_csv,
    run_id,
)

PUBLIC_URL = str(SETTINGS.public_url)
WORK = f"{PUBLIC_URL}/works/3fa85f64-5717-4562-b3fc-2c963f66afa6"
INSTANCE = f"{PUBLIC_URL}/instances/9b2e4c1a-0d7f-4e3b-8a6c-5f1d2e3a4b5c"
HUB = f"{PUBLIC_URL}/hubs/c0ffee00-1234-4abc-9def-0123456789ab"
SUBMISSION = uuid.UUID("6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5")


def uris(count: int) -> list[str]:
    """Distinct Work URIs, made from their index so they never repeat."""
    return [f"{PUBLIC_URL}/works/{uuid.UUID(int=n + 1)}" for n in range(count)]


@pytest.fixture
def write_csv(tmp_path: pathlib.Path):
    """Write text, or raw bytes, to a CSV and return its path."""

    def write(content: str | bytes) -> pathlib.Path:
        path = tmp_path / "uris.csv"
        if isinstance(content, str):
            path.write_text(content, encoding="utf-8", newline="")
        else:
            path.write_bytes(content)
        return path

    return write


def rejected(path: pathlib.Path) -> str:
    """The message a refused CSV sends to the caller."""
    with pytest.raises(CsvRejected) as caught:
        read_uri_csv(path, PUBLIC_URL)
    return caught.value.public_message()


# Files the DAG reads
@pytest.mark.parametrize("header", ["uri", "URI", "Uri", " uri "])
def test_the_header_matches_in_any_case(write_csv, header):
    assert read_uri_csv(write_csv(f"{header}\n{WORK}\n"), PUBLIC_URL) == [WORK]


def test_every_kind_is_read_in_file_order(write_csv):
    path = write_csv(f"uri\n{HUB}\n{WORK}\n{INSTANCE}\n")
    assert read_uri_csv(path, PUBLIC_URL) == [HUB, WORK, INSTANCE]


def test_other_columns_are_ignored(write_csv):
    path = write_csv(f"local id,URI,note\nb123,{WORK},retitle\n")
    assert read_uri_csv(path, PUBLIC_URL) == [WORK]


def test_a_byte_order_mark_is_not_part_of_the_header(write_csv):
    path = write_csv(f"uri\n{WORK}\n".encode("utf-8-sig"))
    assert read_uri_csv(path, PUBLIC_URL) == [WORK]


def test_crlf_line_endings(write_csv):
    assert read_uri_csv(write_csv(f"uri\r\n{WORK}\r\n{HUB}\r\n"), PUBLIC_URL) == [
        WORK,
        HUB,
    ]


def test_blank_rows_and_spaces_are_skipped(write_csv):
    path = write_csv(f"uri,note\n\n , blank\n  {WORK}  \n")
    assert read_uri_csv(path, PUBLIC_URL) == [WORK]


def test_exactly_the_maximum_is_accepted(write_csv):
    listed = uris(limits.MAX_BULK_UPDATE_URIS)
    assert read_uri_csv(write_csv("uri\n" + "\n".join(listed)), PUBLIC_URL) == listed


# Files that are refused
def test_one_more_than_the_maximum_is_refused(write_csv):
    listed = uris(limits.MAX_BULK_UPDATE_URIS + 1)
    message = rejected(write_csv("uri\n" + "\n".join(listed)))
    assert message == "The CSV lists more than 1,000 URIs"


@pytest.mark.parametrize("content", ["", "\n", "id,note\nb123,x\n", f"{WORK}\n"])
def test_the_first_row_must_name_a_uri_column(write_csv, content):
    # The last case is a list with no header: its first URI is read as the
    # header, which isn't "uri".
    assert rejected(write_csv(content)) == "The first row must name a uri column"


@pytest.mark.parametrize("content", ["uri\n", "uri\n\n,\n", "uri,note\n,empty\n"])
def test_a_file_with_no_uris_is_refused(write_csv, content):
    assert rejected(write_csv(content)) == "The CSV lists no URIs"


def test_a_repeated_uri_names_both_lines(write_csv):
    message = rejected(write_csv(f"uri\n{WORK}\n{HUB}\n{WORK}\n"))
    assert message == f"Line 4: {WORK} repeats line 2"


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/works/3fa85f64-5717-4562-b3fc-2c963f66afa6",
        f"{PUBLIC_URL}/agents/3fa85f64-5717-4562-b3fc-2c963f66afa6",
        f"{PUBLIC_URL}/works/3FA85F64-5717-4562-B3FC-2C963F66AFA6",
        f"{PUBLIC_URL}/works/3fa85f645717456 2b3fc2c963f66afa6",
        f"{PUBLIC_URL}/works/3fa85f64-5717-4562-b3fc-2c963f66afa6/extra",
        f"{PUBLIC_URL}/works/not-a-uuid",
        f"{PUBLIC_URL}/works",
        "3fa85f64-5717-4562-b3fc-2c963f66afa6",
    ],
    ids=["host", "kind", "upper", "space", "extra", "uuid", "no id", "bare"],
)
def test_a_uri_outside_this_blue_core_is_refused_with_its_line(write_csv, value):
    message = rejected(write_csv(f"uri\n{WORK}\n{value}\n"))
    assert message.startswith(f"Line 3: {value} isn't a Work, Instance or Hub URI")


def test_a_long_bad_value_is_cut_short(write_csv):
    value = "x" * 500
    message = rejected(write_csv(f"uri\n{value}\n"))
    assert f"{'x' * 100}…" in message
    assert "x" * 101 not in message


def test_the_line_counts_a_quoted_value_over_two_lines(write_csv):
    # line_num is where the row ends, which is where a person editing the
    # file would find the bad value.
    message = rejected(write_csv(f'uri,note\n{WORK},"two\nlines"\nnope,x\n'))
    assert message.startswith("Line 4: nope ")


def test_a_file_that_is_not_utf8_is_refused(write_csv):
    path = write_csv(f"uri\n{WORK}\n".encode() + b"\xff\xfe\n")
    assert rejected(path) == "The CSV isn't UTF-8 text"


def test_a_malformed_csv_is_refused(write_csv):
    # The csv module refuses a field longer than its limit, 128 KiB by default.
    message = rejected(write_csv(f"uri\n{'x' * (csv.field_size_limit() + 1)}\n"))
    assert message.startswith("The CSV can't be read: ")


def test_a_refused_csv_is_a_422_that_tells_the_caller_why(write_csv):
    with pytest.raises(CsvRejected) as caught:
        read_uri_csv(write_csv("uri\n"), PUBLIC_URL)
    error = caught.value
    assert isinstance(error, errors.InvalidInput)
    assert error.body("req-1") == {
        "error": {
            "code": "csv_rejected",
            "message": "The CSV lists no URIs",
            "upstream_status": None,
            "request_id": "req-1",
        }
    }


# URIs
@pytest.mark.parametrize("value", [WORK, INSTANCE, HUB])
def test_resource_uris(value):
    assert is_resource_uri(value, PUBLIC_URL)


def test_a_uri_on_a_host_that_starts_the_same_is_not_a_resource():
    value = WORK.replace(PUBLIC_URL, f"{PUBLIC_URL}.evil.test")
    assert not is_resource_uri(value, PUBLIC_URL)


# Run IDs
def test_the_run_id_is_the_same_for_the_same_submission():
    assert run_id("user-a", SUBMISSION) == run_id("user-a", SUBMISSION)


def test_the_run_id_differs_between_users_and_submissions():
    ids = {
        run_id("user-a", SUBMISSION),
        run_id("user-b", SUBMISSION),
        run_id("user-a", uuid.UUID("0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e")),
    }
    assert len(ids) == 3


def test_the_run_id_has_the_prefix_and_24_hex_digits():
    value = run_id("user-a", SUBMISSION)
    prefix, digest = value[: len(bulk_update.RUN_ID_PREFIX)], value[-24:]
    assert prefix == "toolbox__bulk_update__"
    assert len(value) == len(prefix) + 24
    int(digest, 16)


# The form and the conf
def test_a_request_is_a_dry_run_with_no_batch_size_by_default():
    request = BulkUpdateRequest(query="q", submission_id=SUBMISSION)
    assert request.dry_run is True
    assert request.batch_size is None


@pytest.mark.parametrize(
    "fields",
    [
        {"submission_id": "not-a-uuid"},
        # A version 1 UUID, which a browser's crypto.randomUUID() never makes.
        {"submission_id": "6f1c2d3e-4b5a-1c6d-8e7f-90a1b2c3d4e5"},
        {"batch_size": 0},
        {"batch_size": 1001},
    ],
)
def test_a_request_refuses_bad_fields(fields):
    with pytest.raises(ValidationError):
        BulkUpdateRequest.model_validate(
            {"query": "q", "submission_id": SUBMISSION, **fields}
        )


def test_the_conf_holds_the_dag_params_and_the_owner(tmp_path):
    request = BulkUpdateRequest(query="DELETE WHERE {}", submission_id=SUBMISSION)
    assert dag_conf("user-a", tmp_path / "u.csv", 3, request) == {
        "file": str(tmp_path / "u.csv"),
        "query": "DELETE WHERE {}",
        "dry_run": True,
        "user_uid": "user-a",
        "resource_count": 3,
    }


def test_the_conf_carries_an_apply_and_a_batch_size_when_asked(tmp_path):
    request = BulkUpdateRequest(
        query="q", submission_id=SUBMISSION, dry_run=False, batch_size=25
    )
    conf = dag_conf("user-a", tmp_path / "u.csv", 3, request)
    assert conf["dry_run"] is False
    assert conf["batch_size"] == 25


def test_check_query_comes_from_common():
    # Route calls it. Common 0.4.0 is the first release that has it.
    from bluecore_airflow_common.integration.sparql_update import (
        QueryRejected,
        check_query,
    )

    check_query("DELETE WHERE { ?resource ?p ?o }")
    with pytest.raises(QueryRejected):
        check_query("DROP ALL")
