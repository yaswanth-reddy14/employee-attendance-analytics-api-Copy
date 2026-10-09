from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import main


def ms(value):
    return main.to_json(datetime.fromisoformat(value).replace(tzinfo=main.IST))


DAY = {"shift_start": "09:30", "shift_end": "18:30"}
NIGHT = {"shift_start": "22:00", "shift_end": "06:00"}


@pytest.mark.parametrize("time,late", [("09:40:00.900", 0), ("09:40:01", 10), ("10:15:59", 45), ("09:00:00", 0)])
def test_late_boundary(time, late):
    ts = main.instant(ms("2026-07-06T" + time))
    assert main.compute_late_minutes(ts, "09:30", "2026-07-06") == late
    assert ts.microsecond == 0


@pytest.mark.parametrize("time,expected", [("05:59:59", "2026-07-06"), ("06:00:00", "2026-07-07"), ("21:55:00", "2026-07-07")])
def test_overnight_date(time, expected):
    assert main.attendance_date(main.instant(ms("2026-07-07T" + time)), NIGHT) == expected


@pytest.mark.parametrize("seconds,hours,half", [(18, .01, True), (16181, 4.49, True), (16182, 4.50, False), (16200, 4.5, False)])
def test_hours_rounding(seconds, hours, half):
    start = main.instant(ms("2026-07-06T09:30:00"))
    fields = main.derived_fields({"date": "2026-07-06", "status": "PRESENT",
                                  "punch_in": start, "punch_out": start + timedelta(seconds=seconds)}, DAY)
    assert fields["work_hours"] == hours
    assert fields["half_day"] == half


@pytest.mark.parametrize("time,minutes", [("18:59:59", 0), ("19:00:00", 30), ("19:10:59", 40)])
def test_overtime_boundary(time, minutes):
    assert main.compute_overtime(main.instant(ms("2026-07-06T" + time)), DAY, "2026-07-06") == minutes


@pytest.mark.parametrize("value", [1783312500, 1783312500000.0, "1783312500000", True, None, 4102444800001])
@pytest.mark.parametrize("endpoint", ["punch-in", "punch-out"])
def test_strict_epoch(value, endpoint):
    response = TestClient(main.app).post("/attendance/" + endpoint, json={"emp_code": "EMP0001", "punched_at": value})
    assert response.status_code == 422


def test_punches(api, seeded):
    body = {"emp_code": "EMP0001", "punched_at": ms("2026-07-09T09:40:00.900"), "work_hours": 99}
    response = api.post("/attendance/punch-in", json=body)
    assert response.status_code == 201
    record = response.json()
    assert record["punch_in"] % 1000 == 0
    assert record["late_minutes"] == 0 and record["work_hours"] is None
    assert record["history"] == []
    assert api.post("/attendance/punch-in", json=body).status_code == 409
    out = {"emp_code": "EMP0001", "punched_at": ms("2026-07-09T19:00:00")}
    response = api.post("/attendance/punch-out", json=out)
    assert response.status_code == 200
    assert response.json()["overtime_minutes"] == 30
    assert response.json()["work_hours"] == 9.33
    assert response.json()["history"] == []
    assert api.post("/attendance/punch-out", json=out).status_code == 409


def test_overnight_punch_out(api, seeded):
    assert api.post("/attendance/punch-in", json={"emp_code": "EMP0005", "punched_at": ms("2026-07-10T01:00:00")}).json()["date"] == "2026-07-09"
    record = api.post("/attendance/punch-out", json={"emp_code": "EMP0005", "punched_at": ms("2026-07-10T06:40:00")}).json()
    assert record["overtime_minutes"] == 40
    assert record["late_minutes"] == 180
    assert record["work_hours"] == 5.67


def test_punch_errors(api, seeded):
    for endpoint in ("punch-in", "punch-out"):
        assert api.post("/attendance/" + endpoint, json={"emp_code": "unknown"}).status_code == 404
    assert api.post("/attendance/punch-in", json={"emp_code": "EMP0001", "status": "LEAVE"}).status_code == 422
    assert api.post("/attendance/punch-out", json={"emp_code": "EMP0006", "punched_at": ms("2026-07-07T09:34:59")}).status_code == 404
    for instant in ("2026-07-07T09:35:00", "2026-07-08T09:35:01"):
        assert api.post("/attendance/punch-out", json={"emp_code": "EMP0006", "punched_at": ms(instant)}).status_code == 422
    assert api.post("/attendance/punch-out", json={"emp_code": "EMP0006", "punched_at": ms("2026-07-08T09:35:00")}).status_code == 200


def test_punch_races(api, seeded):
    for endpoint, time, success in [("punch-in", "09:30:00", 201), ("punch-out", "18:30:00", 200)]:
        body = {"emp_code": "EMP0001", "punched_at": ms("2026-07-09T" + time)}
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: api.post("/attendance/" + endpoint, json=body).status_code, range(8)))
        assert sorted(results) == [success] + [409] * 7


REASON = {"reason": "clock correction", "regularized_by": "hr.admin"}


def test_regularization_audit(api, seeded):
    url = "/attendance/EMP0003/2026-07-06"
    response = api.patch(url, json={**REASON, "punch_in": ms("2026-07-06T09:28:00"), "late_minutes": 999})
    assert response.status_code == 200
    record = response.json()
    assert record["late_minutes"] == 0 and record["work_hours"] == 9.7
    changes = record["history"][0]["changes"]
    assert set(changes) == {"punch_in", "late_minutes", "work_hours"}
    assert changes["late_minutes"] == {"from": 35, "to": 0}
    assert isinstance(changes["punch_in"]["from"], int)
    absent = api.patch(url, json={**REASON, "status": "LEAVE"}).json()
    assert len(absent["history"]) == 2
    assert absent["punch_in"] is None and absent["punch_out"] is None
    assert absent["work_hours"] is None and absent["overtime_minutes"] == 0
    restored = api.patch(url, json={**REASON, "status": "WFH", "punch_in": ms("2026-07-06T09:30:00")}).json()
    assert len(restored["history"]) == 3 and restored["status"] == "WFH"
    assert restored["work_hours"] is None


@pytest.mark.parametrize("change", [{}, {"reason": "bad"}, {"regularized_by": ""},
    {"punch_in": None}, {"status": None}, {"status": "LEAVE", "punch_out": 1783312500000},
    {"punch_in": ms("2026-07-07T09:30:00")}, {"punch_out": ms("2026-07-06T09:00:00")},
    {"punch_out": ms("2026-07-07T20:00:00")}, {"work_hours": 100}])
def test_regularization_invalid(api, seeded, change):
    response = api.patch("/attendance/EMP0003/2026-07-06", json={**REASON, **change})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert seeded.attendance_logs.find_one({"emp_code": "EMP0003", "date": "2026-07-06"})["history"] == []


def test_regularization_missing_legacy_and_stale(api, seeded):
    assert api.patch("/attendance/unknown/2026-07-06", json=REASON).status_code == 404
    assert api.patch("/attendance/EMP0001/2026-07-01", json=REASON).status_code == 404
    stale = seeded.attendance_logs.find_one({"emp_code": "EMP0002"})
    response = api.patch("/attendance/EMP0002/2026-07-14", json={**REASON, "status": "ON_DUTY"})
    assert response.status_code == 200 and len(response.json()["history"]) == 1
    with pytest.raises(main.HTTPException) as error:
        main.compare_and_set(stale, {"status": "LEAVE"})
    assert error.value.status_code == 409


def test_regularization_race(api, seeded):
    def edit(i):
        return api.patch("/attendance/EMP0001/2026-07-06", json={**REASON,
            "punch_in": ms(f"2026-07-06T09:{10+i:02}:00"), "reason": f"correction {i}"})
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(edit, range(8)))
    assert all(r.status_code in (200, 409) for r in responses)
    successes = sum(r.status_code == 200 for r in responses)
    stored = seeded.attendance_logs.find_one({"emp_code": "EMP0001", "date": "2026-07-06"})
    assert successes >= 1 and len(stored["history"]) == successes
    for previous, following in zip(stored["history"], stored["history"][1:]):
        assert previous["changes"]["punch_in"]["to"] == following["changes"]["punch_in"]["from"]
