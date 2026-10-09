# Starter code review

Reviewed the supplied `app/main.py` before replacing or modifying it. Locations below refer
 to the original function names, so the findings remain readable after edits.

| # | Where | Defect and consequence | Reproduction / evidence | Fix |
|---|---|---|---|---|
| 1 | Module initialization | No startup indexes; uniqueness is not guaranteed and reads scan collections. | Parallel duplicates; 100k explain plans. | Idempotent named indexes in lifespan; scale test checks plans. |
| 2 | MongoClient | Default naive BSON datetimes can be mixed with aware shift times. | Subtract a returned UTC-naive punch from an IST-aware shift. | `tz_aware=True`, explicit UTC/IST boundaries. |
| 3 | health | Returns ready without contacting MongoDB. | Stop MongoDB and call health. | Ping; generic 503 on driver error. |
| 4 | compute_late_minutes | Truncates elapsed minutes before checking grace. | 09:40:01 becomes 10 minutes and incorrectly returns 0. | Compare elapsed seconds >600, then floor minutes. |
| 5 | compute_late_minutes | Shift anchor inherits the punch's timezone/calendar date. | UTC punch or 01:00 overnight punch. | Anchor shift to the R1 attendance date in IST. |
| 6 | compute_work_hours | Binary float / Python round is not decimal half-up. | 450 seconds = 0.125 hours: Python round gives 0.12, but R4 requires 0.13. | Decimal arithmetic and ROUND_HALF_UP. |
| 7 | compute_work_hours | No duration validation. | Equal, reversed, or >24h punches. | Shared final-state validation before writes. |
| 8 | compute_overtime | Counts every positive minute, ignoring the 30-minute minimum. | 18:35 out for an 18:30 shift must give 0. | Floor minutes; return 0 below 30. |
| 9 | compute_overtime | Overnight shift end anchored to the wrong day. | 22:00–06:00 out at next-day 06:40. | Move shift end forward one calendar day. |
| 10 | EmployeeIn | Missing code, email, length, calendar and shift validation. | Bad email, empty name, February 30, 24:00, equal shifts. | Explicit field validators and unequal-shift check. |
| 11 | PunchInIn | Allows arbitrary statuses and coerces seconds, strings and floats. | LEAVE punch-in; float or seconds-looking epoch. | Literal presence statuses and strict bounded integers. |
| 12 | create_employee | Check-then-insert race. | Eight simultaneous identical creates. | Unique code index and DuplicateKeyError ->409. |
| 13 | create_employee | `datetime.now()` is naive/local; response contains ISO datetime, not epoch milliseconds. | Creation response schema check. | Server UTC clock and explicit response serialization. |
| 14 | list_employees | `skip = page * page_size` skips the first page. | Page 1 unexpectedly starts at employee 21. | `(page-1)*page_size`. |
| 15 | list_employees | Total ignores department filter. | Engineering total includes Sales. | Count the same filtered query. |
| 16 | list_employees | Missing deterministic sort. | Insertion order changes pagination. | Sort by emp_code ascending in MongoDB. |
| 17 | List endpoints | No pagination bounds. | page=0, negative size, size=101. | Shared bounded query types. |
| 18 | punch_in | Unknown employee dereferenced without a check. | Missing employee causes a 500. | Explicit 404 lookup. |
| 19 | punch_in | `fromtimestamp` uses host timezone; now is naive; IST date is not reliable. | 18:30 UTC should be next-day IST midnight. | Epoch-to-UTC conversion and explicit IST attribution. |
| 20 | punch_in | No whole-second truncation. | 09:40:00.900 must be stored as 09:40:00. | Integer millisecond division before conversion. |
| 21 | punch_in | Overnight date attribution is absent. | 01:00 IST belongs to prior 22:00 shift date. | R1 shared attendance_date helper. |
| 22 | punch_in | Duplicate pre-read is not concurrency protection. | Eight simultaneous punches create duplicates. | Unique employee/date index; exactly one 201. |
| 23 | Attendance responses | Adds an uncontracted `id`; punch datetimes become ISO strings. | Validate response fields and timestamp types. | Explicit field projection and recursive epoch conversion. |
| 24 | list_attendance | Fetches every matched document, sorts and paginates in Python. | 100k records; memory/latency grow with collection size. | Indexed DB sort, skip, limit and filtered count. |
| 25 | list_attendance | Sort lacks emp_code tiebreaker. | Several employees on the same date. | date descending, emp_code ascending. |
| 26 | list_attendance | No date/status validation or reversed-range rejection. | Impossible date, unknown status, from > to. | Shared calendar/status validators and 422 detail array. |
| 27 | list_attendance | Legacy missing defaults and nested audit dates are not normalized. | EMP0002 lacks history/half_day; corrected sample contains nested BSON dates. | Default []/false/0 and recursive serialization. |
| 28 | TODO operations | Punch-out, PATCH, four analytics and explain are missing. | Required routes return 404. | Implement all seven operations; response contract and integration tests. |

Not defects: customer-supplied employee codes, string calendar dates/shift times, separate
employee and attendance collections, synchronous PyMongo in synchronous FastAPI handlers,
and initially null work_hours/punch_out are appropriate for this contract. Keeping history
embedded supports atomic corrections without replica-set transactions. `load_dotenv()`
already gives real environment variables precedence; explicit `override=False` documents it.
Ignoring unknown/derived input fields follows the global contract rather than rejecting them.
No email uniqueness, authentication, employee deletion, holiday calendar, or pre-joining punch
restriction is specified; none was added. The supplied seed script intentionally replaces
sample collections and is left unchanged, with a dedicated-database warning in the README.
