# Implementation walkthrough

Read `app/main.py` in order: configuration and validation, response conversion, basic reads,
attendance transitions, aggregation builders, analytics routes, then explain. All production
logic is in this one file, as required. Test-only fixtures and independent expected-result
calculations are in `tests/`.

## Data and boundaries

`employees.emp_code` is the immutable business identifier. An attendance record's natural key
is `(emp_code, date)`. MongoDB `_id` is used internally for conditional writes; public entity
responses contain only contract fields. `employee_json` and `attendance_json` project those
fields, supply legacy defaults, and call `to_json` recursively for nested audit instants.
MongoDB retains BSON datetimes; the HTTP API uses integer epoch milliseconds.

`instant` uses integer division to truncate incoming milliseconds to whole seconds. UTC-aware
PyMongo reads avoid host-timezone assumptions. `attendance_date` converts to fixed-offset IST
and moves an early-morning overnight punch to the previous date. Shift anchors are explicitly
constructed on that attendance date. Calendar dates stay strings because they are not instants.

Strict bounded integer fields reject floats, booleans, strings, seconds-looking values and null.
Calendar validators reject impossible dates. Request models ignore extra fields, so a client
cannot overwrite derived fields or history. Optional correction fields distinguish omission
from explicit null: omission leaves a field alone; explicit null fails schema validation.
`invalid` produces a 422 detail array; missing resources/conflicts use string details.
Digit patterns explicitly use ASCII `[0-9]` to match the OpenAPI regex dialect and the time
parser. `page_offset` saturates offsets at MongoDB's signed 64-bit limit: pages beyond any
representable collection remain empty without rejecting a page number allowed by the contract.

## Calculations and transitions

`derived_fields` is the common validator/calculator used for punches and corrections:

1. Nonpresence statuses clear punches and reset derived fields.
2. Presence requires punch-in on the record's R1 attendance date.
3. Lateness compares seconds against 600 before flooring minutes. 09:40:01 is late by 10
   minutes for a 09:30 shift; 09:40:00.900 is truncated and is not late.
4. Closed sessions require duration greater than zero and at most 24 hours. Decimal half-up
   computes work hours. The rounded result determines half-day status at 4.50.
5. Overtime uses the correct shift-end date, floors minutes, and requires at least 30.

Punch-in inserts; the unique employee/date index arbitrates duplicate races. Punch-out selects
the most recent punch-in at or before the requested instant, including already-closed records.
It must not silently fall back to an older open record. Punch-out before all punches therefore
returns 404; equality is selected and rejected with 422. These interpretations follow the most
explicit endpoint selection rule.

`compare_and_set` matches the previously read status, punches, derived fields and history,
including whether legacy fields were missing. It updates only controlled fields, preserving
unrelated data. A competing write changes the matched state, causing 409. Matching history also
detects an intervening correction that changed a value and changed it back (the ABA problem).
Including the existing history in the predicate costs bandwidth as history grows; a revision
counter would be a reasonable schema evolution at larger scale.

Regularization computes a final state before writing, rejects invalid/no-op corrections,
and builds `from`/`to` pairs only for fields that changed. `$set` and `$push` occur in one
`find_one_and_update`. This gives record/audit atomicity even on a standalone MongoDB server;
separate history writes or a transaction are unnecessary for this two-part change. Actor is
untrusted free text, not an authenticated identity. Original punch events do not append history.

## Aggregations

All analytics use **stored** derived values, including incomplete sessions and seeded values
that differ from what punches would imply. Python constructs pipeline expressions and converts
bounded result documents to JSON; it does not calculate production analytics from fetched logs.

| Builder | Main stages and reason |
|---|---|
| `monthly_command` | Match employee, indexed lookup of monthly log totals, database calendar generation and weekday/join-date count, project percentage. Starting with employee preserves zero-log results. |
| `summary_command` | Match eligible employees, grouped log lookup, group by department, divide total hours by count of qualifying records, sort department. Every input employee contributes one headcount even when lookup is empty. |
| `leaderboard_command` | Match month, group lateness by code, join existing employees, optional department filter, `$rank`, rank cutoff, deterministic sort. Ranking sees the requested department only. |
| `trend_command` | Seed one known department employee, `$range`/`$map` all requested dates, indexed daily headcount/log lookups, calculate rates, `$setWindowFields` average over documents [-6,current], sort dates. |

Trend generation is bounded to 92 rows. It handles an entirely empty attendance collection,
leading/trailing gaps and days before anyone joined. `$densify` was considered, but a series
seeded from an existing department makes the no-log case straightforward without needing a
synthetic attendance record. Weekends retain presence and lateness but have null rates.
The moving average ignores nulls and uses only rows generated inside the requested range.
It averages the four-decimal reported rates, then rounds that mean to four places.

`mongo_round` converts to Decimal128 and uses floor(value*scale+0.5)/scale for nonnegative
metrics. MongoDB `$round` is half-even, so it would violate R8. Decimal sums avoid binary float
halfway errors in record averages. Conversion to HTTP floats happens only after calculations.

## Indexes and explain

| Index | Purpose |
|---|---|
| employees `employee_code` (unique emp_code) | Identity, monthly lookup, attendance-to-employee joins |
| employees `employee_department` (department, emp_code) | Department-filtered employee lists in code order |
| employees `employee_joined` (joined_on, department) | Eligible monthly headcount across departments |
| employees `department_joined` (department, joined_on) | Department eligibility and daily headcount |
| attendance `employee_date` (unique emp_code, date desc) | One daily record, employee lists and monthly log lookups |
| attendance `date_employee` (date desc, emp_code) | Global ordered lists, month scans, daily trend lookups |
| attendance `status_date_employee` (status, date desc, emp_code) | Status-filtered ordered lists |
| attendance `employee_punch` (emp_code, punch_in desc) | Latest punch selection across midnight |

`attendance_command` specifies the actual find filters/projection/sort/skip/limit/hint.
The aggregation builders similarly return one command description shared by reads and explain.
`explain_endpoint` wraps that command with executionStats. It does not substitute a cheaper
query, remove pagination, or invent a plan. Top-level hints make the required index choice
explicit; lookups use indexes selected by MongoDB. Tests inspect both scan stages and lookup
collection-scan counters on populated data. Hints should be revisited if workload distribution
or indexes change; they are not a guarantee that all future datasets will have equal latency.
Explain metadata can contain BSON logical timestamps and binary signatures on replica sets.
`to_json` preserves these as MongoDB Extended JSON, while attendance instants remain epoch
milliseconds. Metadata serialization is regression-tested with injected BSON metadata over a
real standalone explain result; a replica-set/Atlas deployment has not been tested.

## Likely questions

- **Why not check for a duplicate first?** Two readers can both see no record. Only the unique
  index arbitrates concurrent inserts; the losing insert maps its duplicate-key error to 409.
- **Why not update by `_id` alone?** A read/calculation/write sequence could overwrite a newer
  correction. The conditional predicate verifies the state used in the calculation is current.
- **Why no transaction?** The attendance values and their history are in the same document,
  so one MongoDB update provides the required atomicity without replica-set requirements.
- **What happens to ties at limit 2?** Totals 100,50,50,25 rank 1,2,2,4; the first three rows
  are returned. Adding emp_code to the rank ordering would incorrectly break the tie.
- **Why start the summary from employees?** Starting from logs loses employees with no logs
  and therefore understates headcount. Summing per-employee averages would also weight records incorrectly.
- **Why does a weekend log matter?** It does not add monthly present_days but still adds late
  and overtime totals. In trends it contributes presence and lateness, but its rate is null.
- **How was it tested?** Real MongoDB, sample fixtures, independent randomized Python oracles,
  exact decimal boundary cases, concurrent HTTP requests, response-schema checks, and 100k explains.
- **What is not guaranteed?** Authentication, cross-document read snapshots, bounded history
  growth, and exactly-once retries after uncertain network failures are outside this contract.
- **What would change at 100x volume?** Measure first, then consider daily materialized summaries,
  narrower indexes based on observed filters, and version-based conditional writes. A summary
  cache would need a rebuild and correction strategy; it is not a free consistency improvement.

Technical references consulted: [MongoDB window stages](https://www.mongodb.com/docs/v7.0/reference/operator/aggregation/setwindowfields/)
and [MongoDB rank](https://www.mongodb.com/docs/v5.3/reference/operator/aggregation/rank/).
