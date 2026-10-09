from datetime import date, timedelta
from pathlib import Path
import time

from jsonschema import Draft7Validator, FormatChecker
import pytest
import yaml

from app import main
from test_analytics import person, log


CONTRACT = yaml.safe_load((Path(__file__).resolve().parents[1] / "openapi.yaml").read_text(encoding="utf-8"))


def json_schema(schema):
    """Resolve OpenAPI 3.0 nullable/ref syntax into JSON Schema for response checks."""
    if isinstance(schema, list):
        return [json_schema(x) for x in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        result = CONTRACT
        for piece in schema["$ref"].split("/")[1:]:
            result = result[piece]
        return json_schema(result)
    result = {key: json_schema(value) for key, value in schema.items() if key != "nullable"}
    if schema.get("nullable") and "type" in result:
        result["type"] = [result["type"], "null"]
    return result


def validate_response(path, method, response, expected_status=200):
    assert response.status_code == expected_status, response.text
    schema = CONTRACT["paths"][path][method]["responses"][str(response.status_code)]
    schema = json_schema(schema)["content"]["application/json"]["schema"]
    Draft7Validator(schema, format_checker=FormatChecker()).validate(response.json())


def test_routes_and_published_contract(api):
    expected = {(method.upper(), path) for path, methods in CONTRACT["paths"].items() for method in methods}
    actual = {(method, route.path) for route in main.app.routes for method in route.methods
              if route.path not in {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}}
    assert actual == expected
    assert api.get("/openapi.json").json() == CONTRACT


def test_all_response_shapes(api, seeded):
    gets = [("/health", "/health"), ("/employees", "/employees"), ("/attendance", "/attendance"),
        ("/analytics/employees/{emp_code}/monthly", "/analytics/employees/EMP0001/monthly?month=2026-07"),
        ("/analytics/departments/summary", "/analytics/departments/summary?month=2026-07"),
        ("/analytics/leaderboard/late", "/analytics/leaderboard/late?month=2026-07"),
        ("/analytics/departments/{department}/trend", "/analytics/departments/Sales/trend?from=2026-07-06&to=2026-07-08"),
        ("/admin/explain/{endpoint}", "/admin/explain/attendance_list")]
    for path, url in gets:
        response = api.get(url)
        assert response.status_code == 200, response.text
        validate_response(path, "get", response)
    validate_response("/employees", "post", api.post("/employees", json={
        "emp_code": "EMP9999", "name": "New", "email": "new@example.com", "department": "New", "joined_on": "2026-01-01"}), 201)
    validate_response("/attendance/punch-in", "post", api.post("/attendance/punch-in", json={"emp_code": "EMP9999", "punched_at": 1783310400000}), 201)
    validate_response("/attendance/punch-out", "post", api.post("/attendance/punch-out", json={"emp_code": "EMP9999", "punched_at": 1783342800000}))
    validate_response("/attendance/{emp_code}/{date}", "patch", api.patch("/attendance/EMP0001/2026-07-06", json={
        "status": "WFH", "reason": "worked at home", "regularized_by": "hr"}))
    for path, url in [("/employees", "/employees?page=0"), ("/attendance", "/attendance?date_from=bad")]:
        validate_response(path, "get", api.get(url), 422)


EXPLAINS = [
    ("attendance_list", {"date_from": "2026-07-01", "date_to": "2026-07-31", "status": "PRESENT", "page": 2, "page_size": 7}),
    ("employee_monthly", {"emp_code": "EMP0001", "month": "2026-07"}),
    ("department_summary", {"month": "2026-07"}),
    ("late_leaderboard", {"month": "2026-07", "limit": 2}),
    ("department_trend", {"department": "QA", "from": "2026-07-01", "to": "2026-07-31"})]


def walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def execution_stats(raw):
    stats = [part["executionStats"] for part in walk(raw) if "executionStats" in part]
    assert stats, "A queryPlanner-only response does not prove execution"
    assert all(s["executionSuccess"] is True for s in stats)
    assert any(s["totalKeysExamined"] > 0 for s in stats)
    for stat in stats:
        assert stat["totalDocsExamined"] >= 0
        if stat["totalDocsExamined"] == 0 and stat["nReturned"] > 0:
            # A covered root scan can return index keys without fetching documents.
            assert not any(part.get("stage") == "FETCH" for part in walk(stat["executionStages"]))
    return stats


@pytest.mark.parametrize("endpoint,params", EXPLAINS)
def test_explain_shared_commands(api, database, endpoint, params):
    database.employees.insert_one(person("EMP0001"))
    database.attendance_logs.insert_one(log("EMP0001", "2026-07-06", late=10))
    response = api.get("/admin/explain/" + endpoint, params=params)
    assert response.status_code == 200, response.text
    raw = response.json()["explain"]
    execution_stats(raw)
    if endpoint == "attendance_list":
        expected = main.attendance_command(**params)
    elif endpoint == "employee_monthly":
        expected = main.monthly_command(**params)
    elif endpoint == "department_summary":
        expected = main.summary_command(**params)
    elif endpoint == "late_leaderboard":
        expected = main.leaderboard_command(**params)
    else:
        expected = main.trend_command(params["department"], params["from"], params["to"])
    assert all(raw["command"][key] == main.to_json(value) for key, value in expected.items())
    stages = [part.get("stage") for part in walk(raw)]
    assert "IXSCAN" in stages and "COLLSCAN" not in stages
    assert all(part.get("collectionScans", 0) == 0 for part in walk(raw))


@pytest.mark.parametrize("url", ["/admin/explain/unknown", "/admin/explain/employee_monthly?month=2026-07",
    "/admin/explain/department_summary", "/admin/explain/late_leaderboard?month=2026-07&limit=51",
    "/admin/explain/department_trend?department=QA&from=2026-07-01",
    "/admin/explain/attendance_list?date_from=2026-07-02&date_to=2026-07-01"])
def test_explain_validation(api, url):
    response = api.get(url)
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)


@pytest.mark.slow
def test_100k_indexes_and_explains(api, database):
    database.employees.drop_indexes()
    database.attendance_logs.drop_indexes()
    database.employees.insert_many([person(f"EMP{i:04}", joined="2026-01-01") for i in range(500)])
    for batch in range(10):
        records = []
        for i in range(batch * 50, (batch + 1) * 50):
            for d in range(200):
                records.append(log(f"EMP{i:04}", (date(2026, 1, 1) + timedelta(days=d)).isoformat(), late=i % 31))
        database.attendance_logs.insert_many(records)
    started = time.perf_counter()
    main.create_indexes()
    index_time = time.perf_counter() - started
    assert index_time < 20
    main.create_indexes()  # Idempotency on populated data.
    assert database.attendance_logs.count_documents({}) == 100_000
    print(f"\n100k: startup index creation {index_time:.2f}s")
    checks = EXPLAINS + [
        ("attendance_list", {}), ("attendance_list", {"emp_code": "EMP0001", "page_size": 5}),
        ("department_summary", {"month": "2026-07", "department": "QA"}),
        ("late_leaderboard", {"month": "2026-07", "department": "QA", "limit": 2})]
    for endpoint, params in checks:
        started = time.perf_counter()
        response = api.get("/admin/explain/" + endpoint, params=params)
        elapsed = time.perf_counter() - started
        assert response.status_code == 200, response.text
        raw = response.json()["explain"]
        stats = execution_stats(raw)
        parts = list(walk(raw))
        stages = {part.get("stage") for part in parts}
        assert "IXSCAN" in stages and "COLLSCAN" not in stages, raw
        assert all(part.get("collectionScans", 0) == 0 for part in parts), raw
        examined = sum(s["totalDocsExamined"] for s in stats)
        print(f"100k: {endpoint} {params} {elapsed:.2f}s; IXSCAN, no COLLSCAN; root docs examined={examined}")
