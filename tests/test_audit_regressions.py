"""Counterexamples found by the independent contract audit."""
from fastapi.testclient import TestClient
from datetime import datetime, timedelta
import json
from bson import Binary, Timestamp, json_util
import pytest

from app import main
from test_foundation import EMPLOYEE


def test_exact_binary_halfway_requires_half_up():
    start = datetime(2026, 7, 6, 4, 0, tzinfo=main.UTC)
    assert main.compute_work_hours(start, start + timedelta(seconds=450)) == 0.13


@pytest.mark.parametrize("field,value", [
    ("shift_start", "0\u0669:30"), ("shift_end", "18:3\u0660"),
    ("emp_code", "EMP\u0661\u0662\u0663\u0664"),
])
def test_contract_patterns_reject_non_ascii_digits(api, field, value):
    response = api.post("/employees", json={**EMPLOYEE, field: value})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


@pytest.mark.parametrize("path", ["/employees", "/attendance"])
@pytest.mark.parametrize("page", [2**63, 10**30])
def test_unbounded_contract_page_returns_empty_page(api, seeded, path, page):
    # Page has a minimum but no maximum in the contract. It must not overflow BSON.
    client = TestClient(main.app, raise_server_exceptions=False)
    response = client.get(path, params={"page": page})
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "total": 6 if path == "/employees" else 9,
                               "page": page, "page_size": 20}


def test_large_page_explain_still_executes_the_list_command(api, seeded):
    client = TestClient(main.app, raise_server_exceptions=False)
    response = client.get("/admin/explain/attendance_list", params={"page": 10**30})
    assert response.status_code == 200, response.text
    raw = response.json()["explain"]
    assert raw["command"]["skip"] == main.attendance_command(page=10**30)["skip"]
    assert raw["executionStats"]["nReturned"] == 0


@pytest.mark.parametrize("metadata", [
    {"operationTime": Timestamp(1780000000, 7)},
    {"$clusterTime": {"clusterTime": Timestamp(1780000000, 8),
                       "signature": {"hash": Binary(b"\xff\x80", 0), "keyId": 123}}},
])
def test_explain_preserves_replica_command_metadata(api, seeded, monkeypatch, metadata):
    # Use a real executionStats response plus BSON metadata returned by replica sets.
    # This verifies serialization, not replica-set deployment or network behavior.
    original = type(seeded).command
    def with_metadata(self, command, *args, **kwargs):
        result = original(self, command, *args, **kwargs)
        if isinstance(command, dict) and "explain" in command:
            result.update(metadata)
        return result
    with monkeypatch.context() as patch:
        patch.setattr(type(seeded), "command", with_metadata)
        client = TestClient(main.app, raise_server_exceptions=False)
        response = client.get("/admin/explain/attendance_list")
    assert response.status_code == 200, response.text
    expected = json.loads(json_util.dumps(metadata))
    for key, value in expected.items():
        assert response.json()["explain"][key] == value
