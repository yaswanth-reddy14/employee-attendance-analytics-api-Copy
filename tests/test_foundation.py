from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import ConnectionFailure

from app import main


EMPLOYEE = {"emp_code": "EMP1234", "name": "Test", "email": "test@example.com",
            "department": "QA", "joined_on": "2026-07-01"}


def test_health_failure(monkeypatch):
    class Unavailable:
        def command(self, *args):
            raise ConnectionFailure("private connection details")
    monkeypatch.setattr(main, "db", Unavailable())
    client = TestClient(main.app)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"detail": "MongoDB unavailable"}


@pytest.mark.parametrize("field,value", [
    ("emp_code", "1234"), ("name", ""), ("name", "a" * 101), ("email", "bad@x"),
    ("department", ""), ("joined_on", "2026-02-30"), ("joined_on", "20260701"),
    ("shift_start", "24:00"), ("shift_end", "09:30")])
def test_employee_validation(field, value):
    client = TestClient(main.app)
    response = client.post("/employees", json={**EMPLOYEE, field: value})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


def test_health_create_and_list(api, seeded):
    assert api.get("/health").json() == {"status": "ok"}
    created = api.post("/employees", json={**EMPLOYEE, "created_at": 1}).json()
    assert isinstance(created["created_at"], int)
    assert created["shift_start"] == "09:30"
    assert "_id" not in created
    assert api.post("/employees", json=EMPLOYEE).status_code == 409
    page = api.get("/employees", params={"department": "Engineering", "page_size": 1, "page": 2}).json()
    assert page["total"] == 2
    assert page["items"][0]["emp_code"] == "EMP0002"
    assert api.get("/employees", params={"department": "engineering"}).json()["total"] == 0


def test_employee_race(api):
    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(lambda _: api.post("/employees", json=EMPLOYEE).status_code, range(8)))
    assert sorted(codes) == [201] + [409] * 7


def test_attendance_listing(api, seeded):
    page = api.get("/attendance", params={"date_from": "2026-07-06", "date_to": "2026-07-07"}).json()
    assert page["total"] == 6
    items = page["items"]
    assert [(r["date"], r["emp_code"]) for r in items] == [
        ("2026-07-07", "EMP0001"), ("2026-07-07", "EMP0004"), ("2026-07-07", "EMP0006"),
        ("2026-07-06", "EMP0001"), ("2026-07-06", "EMP0003"), ("2026-07-06", "EMP0005")]
    assert isinstance(items[0]["history"][0]["changes"]["punch_in"]["from"], int)
    legacy = api.get("/attendance", params={"emp_code": "EMP0002"}).json()["items"][0]
    assert legacy["history"] == [] and legacy["half_day"] is False
    assert "id" not in legacy and "_id" not in legacy
    assert api.get("/attendance", params={"status": "LEAVE"}).json()["total"] == 1


@pytest.mark.parametrize("url", ["/employees?page=0", "/employees?page_size=101",
    "/attendance?page=-1", "/attendance?page_size=0", "/attendance?status=OTHER",
    "/attendance?date_from=2026-08-01&date_to=2026-07-01", "/attendance?date_from=2026-02-30"])
def test_query_validation(api, url):
    response = api.get(url)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
