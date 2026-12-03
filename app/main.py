"""Employee Attendance & Analytics API. Run: uvicorn app.main:app --port 8000."""
import calendar
import os
import re
from contextlib import asynccontextmanager
from datetime import date as Date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from secrets import compare_digest
from typing import Annotated, Literal

import yaml
from bson import Decimal128, ObjectId, Timestamp, json_util
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, Field, model_validator
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import ConnectionFailure, DuplicateKeyError, PyMongoError

load_dotenv(override=False)
UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
PRESENCE = ["PRESENT", "WFH", "ON_DUTY"]
Status = Literal["PRESENT", "ABSENT", "LEAVE", "WFH", "ON_DUTY"]
PresenceStatus = Literal["PRESENT", "WFH", "ON_DUTY"]
EpochMillis = Annotated[int, Field(strict=True, ge=100000000000, le=4102444800000)]
# OpenAPI's ECMA-262 digit class is ASCII; Pydantic's regex engine uses Unicode \d.
Shift = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100)]
Limit = Annotated[int, Query(ge=1, le=50)]


def valid_date(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Expected YYYY-MM-DD")
    Date.fromisoformat(value)
    return value


def valid_month(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
        raise ValueError("Expected YYYY-MM")
    Date.fromisoformat(value + "-01")
    return value


CalendarDate = Annotated[str, AfterValidator(valid_date)]
Month = Annotated[str, AfterValidator(valid_month)]

client = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"),
                     tz_aware=True, serverSelectionTimeoutMS=3000, connectTimeoutMS=3000)
db = client[os.getenv("MONGO_DB", "attendance_db")]


def create_indexes():
    db.employees.create_index([("emp_code", 1)], unique=True, name="employee_code")
    db.employees.create_index([("department", 1), ("emp_code", 1)], name="employee_department")
    db.employees.create_index([("joined_on", 1), ("department", 1)], name="employee_joined")
    db.employees.create_index([("department", 1), ("joined_on", 1)], name="department_joined")
    db.attendance_logs.create_index([("emp_code", 1), ("date", -1)], unique=True,
                                    name="employee_date")
    db.attendance_logs.create_index([("date", -1), ("emp_code", 1)], name="date_employee")
    db.attendance_logs.create_index([("status", 1), ("date", -1), ("emp_code", 1)],
                                    name="status_date_employee")
    db.attendance_logs.create_index([("emp_code", 1), ("punch_in", -1)], name="employee_punch")


@asynccontextmanager
async def lifespan(_app):
    if os.getenv("RENDER") == "true":
        for name in ("MONGO_URI", "MONGO_DB", "ATTENDANCE_API_KEY"):
            if not os.getenv(name):
                raise RuntimeError(f"Set {name} in the Render service environment.")
    # Fail startup on invalid/duplicate seeded data rather than run without guarantees.
    create_indexes()
    yield


app = FastAPI(title="Employee Attendance & Analytics API", version="2.0.0", lifespan=lifespan)


@app.middleware("http")
async def authenticate_when_configured(request: Request, call_next):
    key = os.getenv("ATTENDANCE_API_KEY")
    public_paths = {"/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
    if key and request.url.path not in public_paths:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not compare_digest(token.encode(), key.encode()):
            return JSONResponse(
                {"detail": "A valid API key is required."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
    return await call_next(request)


def contract_openapi():
    """Serve the supplied authoritative contract in /docs and /openapi.json."""
    if app.openapi_schema is None:
        with (Path(__file__).resolve().parents[1] / "openapi.yaml").open(encoding="utf-8") as source:
            app.openapi_schema = yaml.safe_load(source)
    return app.openapi_schema


app.openapi = contract_openapi


@app.exception_handler(ConnectionFailure)
async def database_unavailable(_request, _exc):
    return JSONResponse(status_code=503, content={"detail": "MongoDB unavailable"})


def invalid(message: str, field: str = "body"):
    raise HTTPException(422, [{"type": "value_error", "loc": [field], "msg": message}])


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def instant(ms: int) -> datetime:
    return EPOCH + timedelta(seconds=ms // 1000)


def to_json(value):
    """Convert nested BSON values, including before/after audit instants."""
    if isinstance(value, datetime):
        value = value.replace(tzinfo=UTC) if value.tzinfo is None else value
        return (value - EPOCH) // timedelta(milliseconds=1)
    if isinstance(value, Decimal128):
        return float(value.to_decimal())
    if isinstance(value, ObjectId):
        return str(value)  # Only raw explain; entity projections exclude _id.
    if isinstance(value, (Timestamp, bytes)):
        # Replica-set command metadata uses logical clocks and binary signatures,
        # not attendance instants. Preserve them losslessly as Extended JSON.
        return json_util.default(value)
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_json(v) for v in value]
    return value


EMPLOYEE_FIELDS = ("emp_code", "name", "email", "department", "shift_start", "shift_end",
                   "joined_on", "created_at")
DEFAULTS = {"punch_in": None, "punch_out": None, "work_hours": None,
            "late_minutes": 0, "overtime_minutes": 0, "half_day": False, "history": []}


def employee_json(doc):
    return to_json({k: doc[k] for k in EMPLOYEE_FIELDS})


def attendance_json(doc):
    return to_json({**{k: doc[k] for k in ("emp_code", "date", "status")},
                    **{k: doc.get(k, v) for k, v in DEFAULTS.items()}})


def employee_or_404(emp_code):
    employee = db.employees.find_one({"emp_code": emp_code})
    if employee is None:
        raise HTTPException(404, "Employee not found")
    return employee


class EmployeeIn(BaseModel):
    emp_code: str = Field(pattern=r"^EMP[0-9]{4,6}$")
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    department: str = Field(min_length=1, max_length=50)
    shift_start: Shift = "09:30"
    shift_end: Shift = "18:30"
    joined_on: CalendarDate

    @model_validator(mode="after")
    def different_shifts(self):
        if self.shift_start == self.shift_end:
            raise ValueError("shift_start must differ from shift_end")
        return self


class PunchOutIn(BaseModel):
    emp_code: str
    # Omission defaults to now; explicit null is not an EpochMillis.
    punched_at: EpochMillis = Field(default_factory=lambda: to_json(now()))


class PunchInIn(PunchOutIn):
    status: PresenceStatus = "PRESENT"


class RegularizeIn(BaseModel):
    status: Status = None
    punch_in: EpochMillis = None
    punch_out: EpochMillis = None
    reason: str = Field(min_length=5, max_length=200)
    regularized_by: str = Field(min_length=1, max_length=50)


@app.get("/health")
def health():
    try:
        db.command("ping")
    except PyMongoError:
        raise HTTPException(503, "MongoDB unavailable") from None
    return {"status": "ok"}


@app.post("/employees", status_code=201)
def create_employee(body: EmployeeIn):
    doc = {**body.model_dump(), "created_at": now()}
    try:
        db.employees.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(409, "emp_code already exists") from None
    return employee_json(doc)


def page_offset(page: int, page_size: int) -> int:
    # The contract puts no upper bound on page. MongoDB's skip/count are signed
    # 64-bit: any larger offset is necessarily past the end of a collection.
    return min((page - 1) * page_size, 2**63 - 1)


@app.get("/employees")
def list_employees(department: str | None = None, page: Page = 1, page_size: PageSize = 20):
    query = {} if department is None else {"department": department}
    hint = "employee_code" if department is None else "employee_department"
    items = db.employees.find(query).sort("emp_code", 1).skip(page_offset(page, page_size)).limit(page_size).hint(hint)
    return {"items": [employee_json(d) for d in items], "total": db.employees.count_documents(query, hint=hint),
            "page": page, "page_size": page_size}


def attendance_command(emp_code=None, date_from=None, date_to=None, status=None,
                       page=1, page_size=20):
    if date_from is not None and date_to is not None and date_from > date_to:
        invalid("date_from must be <= date_to", "query")
    query = {}
    if emp_code is not None:
        query["emp_code"] = emp_code
    if status is not None:
        query["status"] = status
    if date_from is not None or date_to is not None:
        query["date"] = {}
        if date_from is not None:
            query["date"]["$gte"] = date_from
        if date_to is not None:
            query["date"]["$lte"] = date_to
    hint = "employee_date" if emp_code is not None else (
        "status_date_employee" if status is not None else "date_employee")
    return {"find": "attendance_logs", "filter": query, "projection": {"_id": 0},
            "sort": {"date": -1, "emp_code": 1}, "skip": page_offset(page, page_size),
            "limit": page_size, "hint": hint}


@app.get("/attendance")
def list_attendance(emp_code: str | None = None, date_from: CalendarDate | None = None,
                    date_to: CalendarDate | None = None, status: Status | None = None,
                    page: Page = 1, page_size: PageSize = 20):
    command = attendance_command(emp_code, date_from, date_to, status, page, page_size)
    docs = db.attendance_logs.find(command["filter"], command["projection"]).sort(
        list(command["sort"].items())).skip(command["skip"]).limit(command["limit"]).hint(command["hint"])
    return {"items": [attendance_json(d) for d in docs],
            "total": db.attendance_logs.count_documents(command["filter"], hint=command["hint"]),
            "page": page, "page_size": page_size}


# Attendance transitions and shared R1–R5 calculations.
def attendance_date(punch_in: datetime, employee: dict) -> str:
    local = punch_in.astimezone(IST).replace(microsecond=0)
    day = local.date()
    if employee["shift_end"] <= employee["shift_start"] and local.strftime("%H:%M:%S") < employee["shift_end"] + ":00":
        day -= timedelta(days=1)
    return day.isoformat()


def shift_instant(day: str, shift: str) -> datetime:
    return datetime.fromisoformat(day + "T" + shift).replace(tzinfo=IST)


def compute_late_minutes(punch_in: datetime, shift_start: str, day: str) -> int:
    seconds = int((punch_in - shift_instant(day, shift_start)).total_seconds())
    return seconds // 60 if seconds > 600 else 0


def compute_work_hours(punch_in: datetime, punch_out: datetime) -> float:
    seconds = int((punch_out - punch_in).total_seconds())
    return float((Decimal(seconds) / Decimal(3600)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute_overtime(punch_out: datetime, employee: dict, day: str) -> int:
    end = shift_instant(day, employee["shift_end"])
    if employee["shift_end"] <= employee["shift_start"]:
        end += timedelta(days=1)
    minutes = int((punch_out - end).total_seconds() // 60)
    return minutes if minutes >= 30 else 0


def derived_fields(record: dict, employee: dict) -> dict:
    """Validate final state, truncate punches, and compute the four stored values."""
    result = {k: record.get(k) for k in ("status", "punch_in", "punch_out")}
    result.update(work_hours=None, late_minutes=0, overtime_minutes=0, half_day=False)
    if result["status"] not in PRESENCE:
        result.update(punch_in=None, punch_out=None)
        return result
    if result["punch_in"] is None:
        invalid("A presence status requires punch_in")
    result["punch_in"] = result["punch_in"].replace(microsecond=0)
    if attendance_date(result["punch_in"], employee) != record["date"]:
        invalid("punch_in must remain on the attendance date")
    result["late_minutes"] = compute_late_minutes(result["punch_in"], employee["shift_start"], record["date"])
    if result["punch_out"] is not None:
        result["punch_out"] = result["punch_out"].replace(microsecond=0)
        seconds = (result["punch_out"] - result["punch_in"]).total_seconds()
        if not 0 < seconds <= 86400:
            invalid("punch_out must be after punch_in and within 24 hours")
        result["work_hours"] = compute_work_hours(result["punch_in"], result["punch_out"])
        result["overtime_minutes"] = compute_overtime(result["punch_out"], employee, record["date"])
        result["half_day"] = result["work_hours"] < 4.50
    return result


def compare_and_set(record: dict, values: dict, history_entry=None):
    # Match the exact previously observed state, including missing legacy fields.
    # Including history prevents an ABA change from losing an intervening audit entry.
    query = {"_id": record["_id"]}
    for key in ("status", *DEFAULTS):
        query[key] = {"$eq": record[key]} if key in record else {"$exists": False}
    update = {"$set": values}
    if history_entry is not None:
        update["$push"] = {"history": history_entry}
    updated = db.attendance_logs.find_one_and_update(query, update, return_document=ReturnDocument.AFTER)
    if updated is None:
        raise HTTPException(409, "Attendance changed concurrently; reload and retry")
    return attendance_json(updated)


@app.post("/attendance/punch-in", status_code=201)
def punch_in(body: PunchInIn):
    employee = employee_or_404(body.emp_code)
    ts = instant(body.punched_at)
    doc = {"emp_code": body.emp_code, "date": attendance_date(ts, employee),
           "status": body.status, "punch_in": ts, "punch_out": None, "history": []}
    doc.update(derived_fields(doc, employee))
    try:
        db.attendance_logs.insert_one(doc)
    except DuplicateKeyError:
        raise HTTPException(409, "Already recorded for this attendance date") from None
    return attendance_json(doc)


@app.post("/attendance/punch-out")
def punch_out(body: PunchOutIn):
    employee = employee_or_404(body.emp_code)
    ts = instant(body.punched_at)
    record = db.attendance_logs.find_one(
        {"emp_code": body.emp_code, "punch_in": {"$type": "date", "$lte": ts}},
        sort=[("punch_in", -1)], hint="employee_punch")
    if record is None:
        raise HTTPException(404, "No punch-in found")
    if record.get("punch_out") is not None:
        raise HTTPException(409, "Already punched out")
    return compare_and_set(record, derived_fields({**record, "punch_out": ts}, employee))


@app.patch("/attendance/{emp_code}/{date}")
def regularize(emp_code: str, date: CalendarDate, body: RegularizeIn):
    employee = employee_or_404(emp_code)
    record = db.attendance_logs.find_one({"emp_code": emp_code, "date": date})
    if record is None:
        raise HTTPException(404, "Attendance not found")
    updates = body.model_dump(exclude_unset=True, exclude={"reason", "regularized_by"})
    status = updates.get("status", record["status"])
    if status not in PRESENCE and ("punch_in" in updates or "punch_out" in updates):
        invalid("ABSENT/LEAVE cannot include punch times")
    for key in ("punch_in", "punch_out"):
        if key in updates:
            updates[key] = instant(updates[key])
    values = derived_fields({**record, **updates}, employee)
    changes = {key: {"from": record.get(key, DEFAULTS.get(key)), "to": value}
               for key, value in values.items() if record.get(key, DEFAULTS.get(key)) != value}
    if not changes:
        invalid("Correction changes nothing")
    entry = {"at": now(), "by": body.regularized_by, "reason": body.reason, "changes": changes}
    return compare_and_set(record, values, entry)


# Aggregation builders are shared by the real endpoints and executionStats explain.
def month_bounds(month):
    year, number = map(int, month.split("-"))
    days = calendar.monthrange(year, number)[1]
    return month + "-01", f"{month}-{days:02}", days


def mongo_round(value, places=2):
    """Half-up for nonnegative reported metrics; MongoDB $round uses half-even."""
    scale = 10 ** places
    return {"$cond": [{"$eq": [value, None]}, None, {"$divide": [
        {"$floor": {"$add": [{"$multiply": [{"$toDecimal": value}, scale]}, Decimal128("0.5")]}}, scale]}]}


def weekday(value):
    return {"$lte": [{"$isoDayOfWeek": {"$dateFromString": {"dateString": value}}}, 5]}


def presence_value(weekdays_only=False):
    condition = {"$in": ["$status", PRESENCE]}
    if weekdays_only:
        condition = {"$and": [condition, weekday("$date")]}
    return {"$cond": [condition, {"$cond": [{"$ifNull": ["$half_day", False]}, 0.5, 1]}, 0]}


def log_totals():
    has_hours = {"$and": [{"$in": ["$status", PRESENCE]},
                           {"$ne": [{"$ifNull": ["$work_hours", None]}, None]}]}
    late = {"$gt": [{"$ifNull": ["$late_minutes", 0]}, 0]}
    return {"$group": {
        "_id": None,
        "present_days": {"$sum": presence_value(True)},
        "leave_days": {"$sum": {"$cond": [{"$eq": ["$status", "LEAVE"]}, 1, 0]}},
        "on_duty_count": {"$sum": {"$cond": [{"$eq": ["$status", "ON_DUTY"]}, 1, 0]}},
        "late_count": {"$sum": {"$cond": [late, 1, 0]}},
        "total_late_minutes": {"$sum": {"$cond": [late, "$late_minutes", 0]}},
        "total_overtime_minutes": {"$sum": {"$ifNull": ["$overtime_minutes", 0]}},
        "hours_sum": {"$sum": {"$cond": [has_hours, {"$toDecimal": "$work_hours"}, 0]}},
        "hours_count": {"$sum": {"$cond": [has_hours, 1, 0]}},
    }}


def monthly_logs_lookup(start, end):
    return {"$lookup": {"from": "attendance_logs", "let": {"code": "$emp_code"},
        "pipeline": [{"$match": {"date": {"$gte": start, "$lte": end},
                                   "$expr": {"$eq": ["$emp_code", "$$code"]}}}, log_totals()], "as": "totals"}}


def total(field):
    return {"$ifNull": [{"$arrayElemAt": ["$totals." + field, 0]}, 0]}


def aggregate_command(collection, pipeline, hint):
    return {"aggregate": collection, "pipeline": pipeline, "cursor": {}, "hint": hint, "allowDiskUse": True}


def monthly_command(emp_code, month):
    start, end, days = month_bounds(month)
    # At most 31 dates; calendar generation and working-day counting stay in MongoDB.
    calendar_dates = {"$map": {"input": {"$range": [0, days]}, "as": "offset", "in": {
        "$dateToString": {"format": "%Y-%m-%d", "date": {"$dateAdd": {
            "startDate": {"$dateFromString": {"dateString": start}}, "unit": "day", "amount": "$$offset"}}}}}}
    fields = ("present_days", "leave_days", "late_count", "total_late_minutes", "total_overtime_minutes")
    pipeline = [
        {"$match": {"emp_code": emp_code}}, monthly_logs_lookup(start, end),
        {"$set": {"working_days": {"$size": {"$filter": {"input": calendar_dates, "as": "day",
            "cond": {"$and": [{"$gte": ["$$day", "$joined_on"]}, weekday("$$day")]}}}},
            **{field: total(field) for field in fields}}},
        {"$project": {"_id": 0, "emp_code": 1, "month": {"$literal": month}, "working_days": 1,
            **{field: 1 for field in fields}, "attendance_pct": {"$cond": [
                {"$gt": ["$working_days", 0]}, mongo_round({"$divide": [
                    {"$multiply": [{"$toDecimal": "$present_days"}, 100]}, "$working_days"]}), None]}}},
    ]
    return aggregate_command("employees", pipeline, "employee_code")


def summary_command(month, department=None):
    start, end, _ = month_bounds(month)
    query = {"joined_on": {"$lte": end}}
    if department is not None:
        query["department"] = department
    fields = ("present_days", "late_count", "total_late_minutes", "on_duty_count", "hours_sum", "hours_count")
    pipeline = [
        {"$match": query}, monthly_logs_lookup(start, end),
        {"$group": {"_id": "$department", "headcount": {"$sum": 1},
                    **{field: {"$sum": total(field)} for field in fields},
                    "leave_count": {"$sum": total("leave_days")}}},
        {"$project": {"_id": 0, "department": "$_id", "headcount": 1, "present_days": 1,
            "late_count": 1, "total_late_minutes": 1, "leave_count": 1, "on_duty_count": 1,
            "avg_work_hours": {"$cond": [{"$gt": ["$hours_count", 0]},
                mongo_round({"$divide": ["$hours_sum", "$hours_count"]}), None]}}},
        {"$sort": {"department": 1}},
    ]
    return aggregate_command("employees", pipeline, "department_joined" if department is not None else "employee_joined")


def leaderboard_command(month, limit=10, department=None):
    start, end, _ = month_bounds(month)
    employee_filter = {} if department is None else {"employee.department": department}
    pipeline = [
        {"$match": {"date": {"$gte": start, "$lte": end}}},
        {"$group": {"_id": "$emp_code", "total_late_minutes": {"$sum": {"$ifNull": ["$late_minutes", 0]}},
                    "late_count": {"$sum": {"$cond": [{"$gt": [{"$ifNull": ["$late_minutes", 0]}, 0]}, 1, 0]}}}},
        {"$match": {"total_late_minutes": {"$gt": 0}}},
        {"$lookup": {"from": "employees", "localField": "_id", "foreignField": "emp_code", "as": "employee"}},
        {"$unwind": "$employee"}, {"$match": employee_filter},
        {"$setWindowFields": {"sortBy": {"total_late_minutes": -1}, "output": {"rank": {"$rank": {}}}}},
        {"$match": {"rank": {"$lte": limit}}},
        {"$project": {"_id": 0, "emp_code": "$_id", "name": "$employee.name", "department": "$employee.department",
                       "rank": 1, "total_late_minutes": 1, "late_count": 1}},
        {"$sort": {"total_late_minutes": -1, "emp_code": 1}},
    ]
    return aggregate_command("attendance_logs", pipeline, "date_employee")


def trend_command(department, start, end):
    days = (Date.fromisoformat(end) - Date.fromisoformat(start)).days + 1
    if not 1 <= days <= 92:
        invalid("Trend range must be between 1 and 92 inclusive calendar days", "query")
    pipeline = [
        {"$match": {"department": department}}, {"$limit": 1},
        # Seed from one employee, so even a department with NO logs has a full series.
        # $range/$map provides bounded gap filling, including both requested endpoints.
        {"$project": {"_id": 0, "days": {"$map": {"input": {"$range": [0, days]}, "as": "n", "in": {
            "$dateToString": {"format": "%Y-%m-%d", "date": {"$dateAdd": {
                "startDate": {"$dateFromString": {"dateString": start}}, "unit": "day", "amount": "$$n"}}}}}}}},
        {"$unwind": "$days"}, {"$project": {"date": "$days"}},
        {"$lookup": {"from": "employees", "let": {"day": "$date"}, "pipeline": [
            {"$match": {"department": department, "$expr": {"$lte": ["$joined_on", "$$day"]}}},
            {"$count": "count"}], "as": "people"}},
        {"$lookup": {"from": "attendance_logs", "let": {"day": "$date"}, "pipeline": [
            {"$match": {"$expr": {"$eq": ["$date", "$$day"]}}},
            {"$lookup": {"from": "employees", "localField": "emp_code", "foreignField": "emp_code",
                          "pipeline": [{"$match": {"department": department}}], "as": "employee"}},
            {"$match": {"employee.0": {"$exists": True}}},
            {"$group": {"_id": None, "present_count": {"$sum": presence_value()},
                        "late_count": {"$sum": {"$cond": [{"$gt": [{"$ifNull": ["$late_minutes", 0]}, 0]}, 1, 0]}}}},
        ], "as": "logs"}},
        {"$set": {"is_working_day": weekday("$date"),
            "headcount": {"$ifNull": [{"$arrayElemAt": ["$people.count", 0]}, 0]},
            "present_count": {"$ifNull": [{"$arrayElemAt": ["$logs.present_count", 0]}, 0]},
            "late_count": {"$ifNull": [{"$arrayElemAt": ["$logs.late_count", 0]}, 0]}}},
        {"$set": {"attendance_rate": {"$cond": [
            {"$and": ["$is_working_day", {"$gt": ["$headcount", 0]}]},
            mongo_round({"$divide": [{"$toDecimal": "$present_count"}, "$headcount"]}, 4), None]}}},
        {"$setWindowFields": {"sortBy": {"date": 1}, "output": {"moving_avg_7d": {
            "$avg": "$attendance_rate", "window": {"documents": [-6, "current"]}}}}},
        {"$project": {"_id": 0, "date": 1, "is_working_day": 1, "headcount": 1, "present_count": 1,
                       "late_count": 1, "attendance_rate": 1, "moving_avg_7d": mongo_round("$moving_avg_7d", 4)}},
        {"$sort": {"date": 1}},
    ]
    return aggregate_command("employees", pipeline, "department_joined")


def run_aggregate(command):
    return to_json(list(db[command["aggregate"]].aggregate(
        command["pipeline"], hint=command["hint"], allowDiskUse=command["allowDiskUse"])))


@app.get("/analytics/employees/{emp_code}/monthly")
def employee_monthly(emp_code: str, month: Month):
    result = run_aggregate(monthly_command(emp_code, month))
    if not result:
        raise HTTPException(404, "Employee not found")
    return result[0]


@app.get("/analytics/departments/summary")
def department_summary(month: Month, department: str | None = None):
    return {"month": month, "items": run_aggregate(summary_command(month, department))}


@app.get("/analytics/leaderboard/late")
def late_leaderboard(month: Month, limit: Limit = 10, department: str | None = None):
    return {"month": month, "items": run_aggregate(leaderboard_command(month, limit, department))}


@app.get("/analytics/departments/{department}/trend")
def department_trend(department: str, date_from: Annotated[CalendarDate, Query(alias="from")],
                     date_to: Annotated[CalendarDate, Query(alias="to")]):
    result = run_aggregate(trend_command(department, date_from, date_to))
    if not result:
        raise HTTPException(404, "Department not found")
    return {"department": department, "items": result}


ExplainEndpoint = Literal["attendance_list", "employee_monthly", "department_summary", "late_leaderboard", "department_trend"]


@app.get("/admin/explain/{endpoint}")
def explain_endpoint(endpoint: ExplainEndpoint, emp_code: str | None = None, month: Month | None = None,
                     department: str | None = None, limit: Limit = 10,
                     date_from: CalendarDate | None = None, date_to: CalendarDate | None = None,
                     status: Status | None = None,
                     from_: Annotated[CalendarDate | None, Query(alias="from")] = None,
                     to: Annotated[CalendarDate | None, Query(alias="to")] = None,
                     page: Page = 1, page_size: PageSize = 20):
    required = {"attendance_list": {}, "employee_monthly": {"emp_code": emp_code, "month": month},
                "department_summary": {"month": month}, "late_leaderboard": {"month": month},
                "department_trend": {"department": department, "from": from_, "to": to}}[endpoint]
    for name, value in required.items():
        if value is None:
            invalid("Missing required parameter: " + name, "query")
    if endpoint == "attendance_list":
        command = attendance_command(emp_code, date_from, date_to, status, page, page_size)
    elif endpoint == "employee_monthly":
        command = monthly_command(emp_code, month)
    elif endpoint == "department_summary":
        command = summary_command(month, department)
    elif endpoint == "late_leaderboard":
        command = leaderboard_command(month, limit, department)
    else:
        command = trend_command(department, from_, to)
    result = db.command({"explain": command, "verbosity": "executionStats"})
    return {"endpoint": endpoint, "collection": command.get("aggregate", command.get("find")), "explain": to_json(result)}
