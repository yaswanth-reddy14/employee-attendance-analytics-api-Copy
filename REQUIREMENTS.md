# Requirement and verification checklist

Specification inspected before implementation: the complete problem statement, OpenAPI contract,
data model, starter Python, seed script, both sample JSON files, and documentation templates.
All application code stays in `app/main.py`. The supplied contract and sample files remain intact.

## Rules

| Rule | Implementation requirement | Verification |
|---|---|---|
| R1 | UTC BSON instants, epoch-ms HTTP, truncate seconds; IST date and overnight attribution | Boundary and overnight tests |
| R2 | Strictly over 600 seconds late; floor minutes since shift start | 600/601-second tests |
| R3 | Floor overtime, minimum 30 minutes; overnight end next day | 29/30-minute tests |
| R4 | Decimal half-up work hours, two places; null while open | Exact halfway test |
| R5 | Half day uses rounded hours <4.50 | Rounding boundary tests |
| R6 | PRESENT/WFH/ON_DUTY count, half day weights 0.5 | Controlled analytics fixture |
| R7 | Mon–Fri presence; working days start at joining; weekend lateness/overtime included | Calendar/joiner tests |
| R8 | Half-up two places, rates four | Decimal aggregation tests |
| R9 | Headcount includes eligible employees with no logs | Empty/future-joiner tests |
| R10 | Page >=1, size 1–100/default20; filtered totals | Filtering/pagination tests |

## Operations and response contract

| Operation | Success and fields | Errors / additional requirements |
|---|---|---|
| GET /health | 200 `{status: ok}` after Mongo ping | 503 unavailable |
| POST /employees | 201 employee fields, server epoch-ms created_at | 409 unique code; 422 code/name/email/department/date/shift constraints, unequal shifts |
| GET /employees | 200 items/total/page/page_size | Exact department; code ascending; 422 pagination |
| POST /attendance/punch-in | 201 full attendance record, empty history | 404 employee; 409 unique employee/date; 422 strict epoch and presence status |
| POST /attendance/punch-out | 200 closed attendance record | Latest punch_in <= instant; 404 missing; 409 closed/concurrent; 422 duration <=0 or >24h |
| GET /attendance | 200 items/total/page/page_size | Inclusive employee/date/status filters; date desc/code asc; 422 reversed range |
| PATCH /attendance/{emp_code}/{date} | 200 corrected record and appended history | 404 missing; 409 concurrent; 422 invalid/no-op correction, date moved, invalid duration |
| GET /analytics/employees/{emp_code}/monthly | emp_code/month/working_days/present_days/leave_days/late_count/total_late_minutes/total_overtime_minutes/attendance_pct | 404 employee; 422 month; pct null at zero denominator |
| GET /analytics/departments/summary | month/items: department/headcount/present_days/avg_work_hours/late_count/total_late_minutes/leave_count/on_duty_count | Department ascending, omit zero headcount; average over non-null present records; 422 month |
| GET /analytics/leaderboard/late | month/items: rank/emp_code/name/department/total_late_minutes/late_count | Positive totals, existing employees, competition rank before cutoff 1–50/default10; total desc/code asc; 422 parameters |
| GET /analytics/departments/{department}/trend | department/items: date/is_working_day/headcount/present_count/late_count/attendance_rate/moving_avg_7d | Every calendar date, inclusive <=92 days; 404 unknown department; 422 invalid range; DB gap filling and seven-row non-null mean |
| GET /admin/explain/{endpoint} | endpoint/collection/explain (raw executionStats) | Five specified names; same operation builders/filters/sort/pagination; 422 invalid/missing params; IXSCAN/no COLLSCAN |

All attendance responses include emp_code, date, status, punch_in, punch_out, work_hours,
late_minutes, overtime_minutes, half_day, history. Never return internal identifiers.
History includes at/by/reason/changes and recursive epoch-ms punch values. Legacy missing
history/half_day/minutes default to []/false/0. Validation detail is an array; resource/conflict
error detail is a string. Incoming epochs must be integers (not bool/string/float),
100000000000–4102444800000 inclusive. Optional non-null schema fields reject explicit null.
Regularization reason length 5–200 and actor 1–50; only status/punch times are writable.
Nonpresence clears punches; presence requires punch-in; derived values are recomputed;
actual changes only are audited in the same atomic document update.

## Plan and contract interpretations

Implement foundation, punches, corrections, analytics/explain, then documentation and full audit.
Run focused tests at each phase and a complete real-MongoDB suite at the end.
Use unique indexes for employee/code-day races and compare-and-set updates for edits.
Use stored derived values in every aggregation, never Python-side analytics.
Create indexes idempotently at startup; use bounded queries and environment configuration.

The user's generic outline mentions CRUD and five analytics endpoints; the authoritative
contract defines employee create/list, four analytics endpoints and five explain targets.
No unlisted update/delete or analytics endpoints will be invented. Explicit endpoint creation
validation overrides the general overnight description for equal shift times. Global instructions
say to ignore supplied derived fields despite the regularization schema prose saying they cannot
be sent. Punch-out before all existing punch-ins returns 404 under the explicit selection rule;
equality returns 422. No joining-date restriction on punching is specified, so none is invented.

## Final evidence

See `VALIDATION.md` for the completed acceptance audit and exact commands/results.
