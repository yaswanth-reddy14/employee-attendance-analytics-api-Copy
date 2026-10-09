"""Independent Python oracle is test-only; production analytics execute in MongoDB."""
import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import random

import pytest

from app import main


def rounded(value, places=2):
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def person(code, department="QA", joined="2026-07-01"):
    return {"emp_code": code, "name": code + " Name", "email": code + "@example.com",
            "department": department, "joined_on": joined, "shift_start": "09:30", "shift_end": "18:30",
            "created_at": datetime(2026, 1, 1, tzinfo=main.UTC)}


def log(code, day, status="PRESENT", half=False, late=0, hours=8, overtime=0):
    # Deliberately inconsistent punches: analytics must honor stored derived fields.
    return {"emp_code": code, "date": day, "status": status, "half_day": half,
            "late_minutes": late, "work_hours": hours, "overtime_minutes": overtime,
            "punch_in": None, "punch_out": None}


def presence(record):
    return (0.5 if record.get("half_day", False) else 1) if record["status"] in {"PRESENT", "WFH", "ON_DUTY"} else 0


def test_sample_monthly_and_summary(api, seeded):
    summary = api.get("/analytics/employees/EMP0001/monthly?month=2026-07").json()
    assert summary == {"emp_code": "EMP0001", "month": "2026-07", "working_days": 23,
        "present_days": 2, "leave_days": 0, "late_count": 0, "total_late_minutes": 0,
        "total_overtime_minutes": 0, "attendance_pct": 8.7}
    assert api.get("/analytics/employees/EMP0002/monthly?month=2026-07").json()["working_days"] == 15
    result = api.get("/analytics/departments/summary?month=2026-07").json()
    assert result["items"] == [
        {"department": "Engineering", "headcount": 2, "present_days": 3, "avg_work_hours": 9.04,
         "late_count": 0, "total_late_minutes": 0, "leave_count": 0, "on_duty_count": 0},
        {"department": "Sales", "headcount": 2, "present_days": 1.5, "avg_work_hours": 6.29,
         "late_count": 1, "total_late_minutes": 35, "leave_count": 1, "on_duty_count": 0},
        {"department": "Support", "headcount": 2, "present_days": 2, "avg_work_hours": 8.75,
         "late_count": 0, "total_late_minutes": 0, "leave_count": 0, "on_duty_count": 0}]
    assert api.get("/analytics/departments/summary?month=2026-07&department=Sales").json()["items"] == result["items"][1:2]


def test_zero_logs_future_joiner_and_empty(api, database):
    database.employees.insert_many([person("EMP0001"), person("EMP0002", joined="2026-08-01"),
                                    person("EMP0003", "Future", "2026-08-01")])
    for code, days, pct in [("EMP0001", 23, 0), ("EMP0002", 0, None)]:
        result = api.get(f"/analytics/employees/{code}/monthly?month=2026-07").json()
        assert result["working_days"] == days and result["attendance_pct"] == pct
        assert result["present_days"] == result["late_count"] == result["leave_days"] == 0
    result = api.get("/analytics/departments/summary?month=2026-07").json()["items"]
    assert len(result) == 1 and result[0]["headcount"] == 1
    assert result[0]["avg_work_hours"] is None
    assert api.get("/analytics/leaderboard/late?month=2026-07").json()["items"] == []
    assert api.get("/analytics/departments/summary?month=2025-01").json()["items"] == []
    trend = api.get("/analytics/departments/Future/trend?from=2026-07-01&to=2026-07-05").json()["items"]
    assert len(trend) == 5 and all(r["attendance_rate"] is None and r["moving_avg_7d"] is None for r in trend)


def test_leaderboard_competition_ties(api, database):
    database.employees.insert_many([person(f"EMP000{i}", "Other" if i == 4 else "QA") for i in range(1, 6)])
    database.attendance_logs.insert_many([log(f"EMP000{i}", "2026-07-06", late=late)
        for i, late in enumerate([100, 50, 50, 25, 0], 1)] + [log("orphan", "2026-07-06", late=1000)])
    result = api.get("/analytics/leaderboard/late?month=2026-07&limit=2").json()["items"]
    assert [(r["emp_code"], r["rank"]) for r in result] == [("EMP0001", 1), ("EMP0002", 2), ("EMP0003", 2)]
    all_rows = api.get("/analytics/leaderboard/late?month=2026-07").json()["items"]
    assert [r["rank"] for r in all_rows] == [1, 2, 2, 4]
    other = api.get("/analytics/leaderboard/late?month=2026-07&department=Other&limit=1").json()["items"]
    assert other[0]["emp_code"] == "EMP0004" and other[0]["rank"] == 1


def test_trend_gaps_weekends_joiners_and_window(api, database):
    database.employees.insert_many([person("EMP0001"), person("EMP0002", joined="2026-07-06")])
    database.attendance_logs.insert_many([
        log("EMP0001", "2026-07-01"), log("EMP0001", "2026-07-04", late=10),
        log("EMP0001", "2026-07-06", half=True), log("EMP0002", "2026-07-06"),
        log("EMP0002", "2026-07-08", "ON_DUTY"), log("orphan", "2026-07-07")])
    rows = api.get("/analytics/departments/QA/trend?from=2026-07-01&to=2026-07-09").json()["items"]
    assert len(rows) == 9
    assert [r["attendance_rate"] for r in rows] == [1, 0, 0, None, None, .75, 0, .5, 0]
    assert [r["moving_avg_7d"] for r in rows] == [1, .5, .3333, .3333, .3333, .4375, .35, .25, .25]
    assert rows[3]["present_count"] == 1 and rows[3]["late_count"] == 1
    assert [r["headcount"] for r in rows] == [1] * 5 + [2] * 4
    subset = api.get("/analytics/departments/QA/trend?from=2026-07-04&to=2026-07-06").json()["items"]
    assert [r["moving_avg_7d"] for r in subset] == [None, None, .75]


def test_half_up_aggregation(api, database):
    database.employees.insert_many([person(f"EMP{i:04}") for i in range(32)])
    database.attendance_logs.insert_many([log("EMP0000", "2026-07-06", hours=8.01),
                                         log("EMP0000", "2026-07-07", hours=8.02)])
    summary = api.get("/analytics/departments/summary?month=2026-07").json()["items"][0]
    assert summary["avg_work_hours"] == 8.02  # 8.015 half-up
    trend = api.get("/analytics/departments/QA/trend?from=2026-07-06&to=2026-07-06").json()["items"][0]
    assert trend["attendance_rate"] == .0313  # 1/32 = .03125
    assert trend["moving_avg_7d"] == .0313


@pytest.mark.parametrize("url,status", [
    ("/analytics/employees/unknown/monthly?month=2026-07", 404),
    ("/analytics/employees/EMP0001/monthly", 422),
    ("/analytics/departments/summary?month=2026-13", 422),
    ("/analytics/departments/summary?month=0000-01", 422),
    ("/analytics/leaderboard/late?month=2026-07&limit=0", 422),
    ("/analytics/leaderboard/late?month=2026-07&limit=51", 422),
    ("/analytics/departments/QA/trend?from=2026-07-02&to=2026-07-01", 422),
    ("/analytics/departments/QA/trend?from=2026-01-01&to=2026-04-03", 422),
    ("/analytics/departments/unknown/trend?from=2026-07-01&to=2026-07-01", 404)])
def test_analytics_errors(api, url, status):
    response = api.get(url)
    assert response.status_code == status
    assert isinstance(response.json()["detail"], list if status == 422 else str)


def test_independent_randomized_oracle(api, database):
    rng = random.Random(412)
    employees = [person(f"EMP{i:04}", "QA" if i % 2 else "Ops", f"2026-07-{1+i:02}") for i in range(12)]
    employees.append(person("EMP9999", "QA", "2026-08-01"))
    records = []
    for emp in employees[:-2]:
        for day in range(1, 32):
            if rng.random() < .5 or day < int(emp["joined_on"][-2:]):
                continue
            records.append(log(emp["emp_code"], f"2026-07-{day:02}",
                rng.choice(["PRESENT", "WFH", "ON_DUTY", "ABSENT", "LEAVE"]),
                rng.choice([True, False]), rng.choice([0, 0, 10, 21, 60]),
                rng.choice([None, 3.51, 4.5, 8.01, 8.02, 9.11]), rng.choice([0, 30, 41])))
    database.employees.insert_many(employees)
    database.attendance_logs.insert_many(records)
    for emp in employees:
        logs = [r for r in records if r["emp_code"] == emp["emp_code"]]
        days = sum(date(2026, 7, d).weekday() < 5 and f"2026-07-{d:02}" >= emp["joined_on"] for d in range(1, 32))
        present = sum(presence(r) for r in logs if date.fromisoformat(r["date"]).weekday() < 5)
        expected = {"emp_code": emp["emp_code"], "month": "2026-07", "working_days": days,
            "present_days": present, "leave_days": sum(r["status"] == "LEAVE" for r in logs),
            "late_count": sum(r["late_minutes"] > 0 for r in logs), "total_late_minutes": sum(r["late_minutes"] for r in logs),
            "total_overtime_minutes": sum(r["overtime_minutes"] for r in logs),
            "attendance_pct": rounded(Decimal(str(present)) * 100 / days) if days else None}
        assert api.get(f'/analytics/employees/{emp["emp_code"]}/monthly?month=2026-07').json() == expected
    summaries = api.get("/analytics/departments/summary?month=2026-07").json()["items"]
    for result in summaries:
        people = [e for e in employees if e["department"] == result["department"] and e["joined_on"] <= "2026-07-31"]
        codes = {e["emp_code"] for e in people}
        logs = [r for r in records if r["emp_code"] in codes]
        hours = [Decimal(str(r["work_hours"])) for r in logs if presence(r) and r["work_hours"] is not None]
        assert result == {"department": result["department"], "headcount": len(people),
            "present_days": sum(presence(r) for r in logs if date.fromisoformat(r["date"]).weekday() < 5),
            "avg_work_hours": rounded(sum(hours) / len(hours)) if hours else None,
            "late_count": sum(r["late_minutes"] > 0 for r in logs), "total_late_minutes": sum(r["late_minutes"] for r in logs),
            "leave_count": sum(r["status"] == "LEAVE" for r in logs), "on_duty_count": sum(r["status"] == "ON_DUTY" for r in logs)}
        rows = api.get(f'/analytics/departments/{result["department"]}/trend?from=2026-07-01&to=2026-07-31').json()["items"]
        rates = []
        for day, row in enumerate(rows, 1):
            d = f"2026-07-{day:02}"
            headcount = sum(e["joined_on"] <= d for e in people)
            present = sum(presence(r) for r in logs if r["date"] == d)
            working = date(2026, 7, day).weekday() < 5
            rate = rounded(Decimal(str(present)) / headcount, 4) if working and headcount else None
            rates.append(rate)
            window = [Decimal(str(r)) for r in rates[-7:] if r is not None]
            assert row == {"date": d, "is_working_day": working, "headcount": headcount,
                "present_count": present, "late_count": sum(r["late_minutes"] > 0 for r in logs if r["date"] == d),
                "attendance_rate": rate, "moving_avg_7d": rounded(sum(window) / len(window), 4) if window else None}
