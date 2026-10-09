from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

from fastapi.testclient import TestClient
import pytest
from pymongo.errors import ConnectionFailure

from app import main
from test_analytics import person, log
from test_attendance import ms, REASON


def test_default_clock_and_ist_midnight(api, seeded, monkeypatch):
    clock = datetime(2026, 7, 9, 18, 30, tzinfo=main.UTC)
    monkeypatch.setattr(main, "now", lambda: clock)
    result = api.post("/attendance/punch-in", json={"emp_code": "EMP0001", "status": "ON_DUTY"})
    assert result.status_code == 201
    assert result.json()["date"] == "2026-07-10"
    assert result.json()["punch_in"] == main.to_json(clock)


def test_latest_record_even_when_already_closed(api, seeded):
    api.post("/attendance/punch-in", json={"emp_code": "EMP0006", "punched_at": ms("2026-07-08T09:30:00")})
    body = {"emp_code": "EMP0006", "punched_at": ms("2026-07-08T18:30:00")}
    assert api.post("/attendance/punch-out", json=body).status_code == 200
    assert api.post("/attendance/punch-out", json=body).status_code == 409
    assert seeded.attendance_logs.find_one({"emp_code": "EMP0006", "date": "2026-07-07"})["punch_out"] is None


def test_simultaneous_out_and_correction(api, seeded, monkeypatch):
    barrier = Barrier(2)
    original = main.compare_and_set
    def synchronized(*args, **kwargs):
        barrier.wait(timeout=5)
        return original(*args, **kwargs)
    monkeypatch.setattr(main, "compare_and_set", synchronized)
    with ThreadPoolExecutor(max_workers=2) as pool:
        out = pool.submit(api.post, "/attendance/punch-out", json={
            "emp_code": "EMP0006", "punched_at": ms("2026-07-07T18:30:00")})
        edit = pool.submit(api.patch, "/attendance/EMP0006/2026-07-07", json={**REASON, "status": "WFH"})
        responses = [out.result(), edit.result()]
    assert sorted(r.status_code for r in responses) == [200, 409]
    stored = seeded.attendance_logs.find_one({"emp_code": "EMP0006", "date": "2026-07-07"})
    assert len(stored["history"]) == (edit.result().status_code == 200)
    assert (stored["punch_out"] is not None) == (out.result().status_code == 200)


def test_update_failure_keeps_record_and_history(api, seeded, monkeypatch):
    collection_type = type(seeded.attendance_logs)
    previous = seeded.attendance_logs.find_one({"emp_code": "EMP0001", "date": "2026-07-06"})
    def fail(*args, **kwargs):
        raise ConnectionFailure("injected before update")
    monkeypatch.setattr(collection_type, "find_one_and_update", fail)
    response = api.patch("/attendance/EMP0001/2026-07-06", json={**REASON, "status": "WFH"})
    assert response.status_code == 503
    assert seeded.attendance_logs.find_one({"_id": previous["_id"]}) == previous


def test_weekends_stored_values_and_record_average(api, database):
    database.employees.insert_many([person("EMP0001"), person("EMP0002"), person("EMP0003")])
    database.attendance_logs.insert_many([
        log("EMP0001", "2026-07-04", "WFH", True, 15, 2.00, 30),
        log("EMP0001", "2026-07-06", "PRESENT", False, 0, 8.00),
        log("EMP0001", "2026-07-07", "ON_DUTY", False, 0, None),
        log("EMP0002", "2026-07-06", "PRESENT", False, 0, 5.03),
        log("EMP0002", "2026-07-07", "LEAVE", False, 0, None)])
    monthly = api.get("/analytics/employees/EMP0001/monthly?month=2026-07").json()
    assert monthly["present_days"] == 2
    assert monthly["late_count"] == 1 and monthly["total_late_minutes"] == 15
    assert monthly["total_overtime_minutes"] == 30
    summary = api.get("/analytics/departments/summary?month=2026-07").json()["items"][0]
    assert summary["headcount"] == 3 and summary["present_days"] == 3
    assert summary["avg_work_hours"] == 5.01  # (2+8+5.03)/3, not mean employee averages
    assert summary["leave_count"] == 1 and summary["on_duty_count"] == 1


def test_calendar_leap_year_and_max_trend(api, database):
    database.employees.insert_one(person("EMP0001", joined="2024-02-01"))
    monthly = api.get("/analytics/employees/EMP0001/monthly?month=2024-02").json()
    assert monthly["working_days"] == 21
    rows = api.get("/analytics/departments/QA/trend?from=2026-01-01&to=2026-04-02").json()["items"]
    assert len(rows) == 92 and rows[-1]["date"] == "2026-04-02"


def test_epoch_range_endpoints_and_nested_bson_conversion():
    for value in (100000000000, 4102444800000):
        body = main.PunchOutIn(emp_code="EMP0001", punched_at=value)
        assert body.punched_at == value
    nested = {"history": [{"at": datetime(2026, 1, 1), "changes": {"punch_out": {
        "from": None, "to": datetime(2026, 1, 2, tzinfo=main.UTC)}}}]}
    converted = main.to_json(nested)
    assert converted["history"][0]["at"] == 1767225600000
    assert converted["history"][0]["changes"]["punch_out"]["to"] == 1767312000000


def test_readiness_when_database_fails_after_startup(api, database, monkeypatch):
    assert api.get("/health").status_code == 200
    def fail(*args, **kwargs):
        raise ConnectionFailure("injected outage")
    with monkeypatch.context() as patch:
        patch.setattr(type(database), "command", fail)
        assert api.get("/health").status_code == 503
