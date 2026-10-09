# Independent pre-submission audit

## Submission-preparation update - 9 October 2026

This update supersedes the historical readiness status below. Application code, tests,
contract, requirements and sample data were not changed during submission preparation.
Only README instructions, this audit's status, and ignore rules were updated.

- Created `.venv` with the available Python **3.14.8**. Installed both requirements files
  using its interpreter; installation succeeded. `pip check` reports no broken requirements;
  `compileall -q app tests sample_seed.py` succeeded.
- With explicit user approval, started the existing isolated MongoDB process on
  `127.0.0.1:27029`. Live `server_info` reported **7.0.41**; `serverStatus` identified
  the process started for this run. Python >=3.11 and MongoDB >=6.0 requirements are met.
- Full suite: **112 passed, 0 failed, 0 skipped, 1 warning in 42.57 seconds**.
  Starlette's httpx TestClient deprecation remains nonfatal. Installation also warned
  that current PyMongo no longer supplies the `srv` extra; dnspython installed normally.
- Contract route/schema checks, R1-R10 boundary cases, concurrency, corrections and all
  four analytics passed. The 100k fixture confirmed all five explain targets and four
  variants use IXSCAN, no COLLSCAN, successful executionStats and no reported lookup
  collection scans. Index creation was idempotent, taking 3.27s on populated data.
  Main target times: attendance 0.02s, monthly 0.07s, summary 1.14s, leaderboard 0.35s,
  trend 7.06s. Root documents examined: 7 / 1 / 500 / 9500 / 0 respectively; trend's
  covered root scan does not imply its later lookups do no work. Separate sample-data
  Uvicorn readiness was 4.31s. These measurements are not latency guarantees.
- The test process used `TEST_KEEP_DATABASES=1`; all audit databases were retained.
  Only the MongoDB process started for this run was requested to shut down afterward.
  No database or external temporary directory was deleted.
- Required files are all present. Reviewed all tests, both sample JSON files, source,
  contract, review/decision documents and audit/interview evidence. Initialized local Git
  because `.git` was absent. Nothing is staged or committed; no remote was created.
  The 27 proposed files contain no credential-pattern hits or artifacts over 1 MB.
  The supplied DOCX's XML was included in the credential-pattern scan. Such a scan
  cannot prove absence of every possible secret. Sample `example.com` addresses are fixtures.
- Ignore rules exclude local secrets/keys, virtual environments, caches, coverage,
  temporary logs, database dumps, Dockerfiles and `desktop.ini`. A raw folder ZIP does
  not honor these rules; package only the reviewed file list.
- No known submission-preparation blocker remains. User review/staging/commit is pending
  by design; no staged diff exists yet. Review the entire staged diff before committing.
  Public-clone and hidden-evaluator runs are unverified and were not performed. Exact
  minimum-version testing is optional. Dependency ranges remain unpinned, so a future
  install can resolve different versions; this run establishes a successful clean install.

Commands executed after creating `.venv` and starting the approved database:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m compileall -q app tests sample_seed.py
$env:TEST_MONGO_URI = 'mongodb://127.0.0.1:27029'
$env:TEST_KEEP_DATABASES = '1'
$env:TEMP = Join-Path (Get-Location) '.audit-runtime'
$env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m pytest -q -s
```

Resolved main packages: FastAPI 0.143.0, Pydantic 2.14.0, PyMongo 4.18.3,
Uvicorn 0.54.0, PyYAML 6.0.3, python-dotenv 1.2.4; pytest 9.1.1,
httpx 0.28.1 and jsonschema 4.26.0 for tests.

## Historical independent audit

**Historical independent audit (superseded by the submission-preparation update below).** On 9 October 2026, the original 101-test baseline was reproduced on
Python 3.14.8 / real MongoDB 7.0.41. Three additional implementation defects were confirmed
and fixed. The final suite passes **112 tests, zero failures, zero skips**, with one dependency
deprecation warning. Exact Python 3.11 and MongoDB 6.0 runs were not performed. Python 3.14.8 and MongoDB
7.0.41 satisfy the required minimum versions; exact-minimum runs are not blockers.

## Baseline and final commands

| Command / conditions | Observed result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | Could not execute: `.venv` does not exist |
| `python -m pytest -q`, before starting MongoDB | 37 passed, 64 skipped, 1 warning; 98.75s |
| Original 101 tests with existing MongoDB 7 binary, retention enabled | 101 passed, 0 skipped, 1 warning; 23.71s |
| New page/Unicode regressions before fixes | 8 failed; reproduced 201 for invalid digit forms and 500 for oversized pages |
| New BSON metadata regressions before fix | 2 failed; explain returned 500 |
| `python -m pytest -q -s`, final code | 112 passed, 0 skipped, 1 warning; 62.40s |
| `python -m pip check` | No broken requirements found |
| `python -m compileall -q app tests sample_seed.py` | Passed |

Real-database audit runs used these environment settings in PowerShell:

```powershell
$env:TEST_MONGO_URI = 'mongodb://127.0.0.1:27029'
$env:TEST_KEEP_DATABASES = '1'
$env:TEMP = Join-Path (Get-Location) '.audit-runtime'
$env:TMP = $env:TEMP
python -m pytest -q -s
```

The URI refers to the isolated audit process, not a bundled service. The process was stopped
after testing; data is retained. Reproduction requires a running MongoDB and the appropriate URI.
The warning is Starlette's deprecation of its httpx-based TestClient integration; it was not suppressed.
No packages were installed or removed during this audit.

## Confirmed defects and minimal fixes

1. **Pagination overflow, app/main.py.** `page=1000000000000000000000000000000` returned 500
   from employee list, attendance list and attendance explain because the offset exceeded BSON's
   integer range. The contract specifies no maximum page. Shared `page_offset` now saturates
   the database offset at the signed 64-bit limit while preserving the requested page in the
   response. Such pages are empty; filtered totals remain correct. List and explain use the
   same offset. [MongoDB documents the 64-bit skip limit](https://www.mongodb.com/docs/v6.0/reference/operator/aggregation/skip/).

2. **Unicode digit mismatch, app/main.py.** Values such as `shift_start="0\u0669:30"` were
   accepted, but `datetime.fromisoformat` rejected them during attendance calculations.
   Employee codes also accepted non-ASCII digits. Two patterns now use `[0-9]`, matching
   the contract's [OpenAPI regex dialect](https://spec.openapis.org/oas/v3.0.3#schema-object)
   and [ECMA-262 digit semantics](https://262.ecma-international.org/5.1/#sec-15.10.2.12).

3. **Explain BSON metadata serialization, app/main.py.** BSON `Timestamp` and binary signature
   values caused response serialization errors. `to_json` now delegates those types to PyMongo's
   Extended JSON encoder; attendance datetimes still use epoch milliseconds. Regression tests
   add representative BSON metadata to a real standalone explain response and verify the exact
   JSON representation. This is a serialization test, not an Atlas/replica-set deployment test.
   MongoDB documents these metadata fields in [command responses](https://www.mongodb.com/docs/v8.2/tutorial/use-database-commands/).

Additional audit improvements: tests now assert expected success/error codes before validating
response schemas, check date formats, require successful executionStats and positive key scans,
and assert the scale fixture really contains 100,000 logs. Existing assertions remain. An initially
added requirement for positive root document fetches proved invalid for covered scans and empty
pages; actual plans showed one examined index key with zero fetches. The corrected check accepts
that valid behavior while requiring successful execution and rejecting FETCH stages for nonempty
zero-fetch results. This was a new test-instrumentation error, not a production defect.

`REVIEW.md` now uses the demonstrably failing starter example 450 seconds = 0.125 hours
(Python round gives 0.12; R4 requires 0.13). A regression covers it; rounding code was already correct.
`TEST_KEEP_DATABASES=1` changes fixture teardown only, retaining every generated database.

## Contract audit

Reviewed the complete DOCX problem statement, OpenAPI, data model, production source, all tests,
seed fixtures, documentation, and ignore rules. No new business rules or endpoints were introduced.

| Operation / rules | Result on the tested runtimes |
|---|---|
| Health and environment configuration | PASS: real ping, 503 failure handling, startup index creation |
| Employee create/list, R10 | PASS: field validation, unique-code race, ordering, exact filters, totals, pagination |
| Punch-in, R1/R2/R6 | PASS: strict milliseconds, UTC BSON, second truncation, IST/overnight date, grace, uniqueness |
| Punch-out, R3–R5 | PASS: latest qualifying punch, 24h bound, Decimal half-up, rounded half-day threshold, conditional update |
| Attendance list, R10 | PASS: date desc/code asc, inclusive range/status/employee filters, bounded database pagination |
| Regularization | PASS: final-state validation, clear nonpresence times, immutable attendance date, actual-change audit, atomic append/update |
| Employee monthly, R6–R8 | PASS: stored derived values, joining-date weekdays, zero-log results, null denominator |
| Department summary, R6–R9 | PASS: employee-root headcount, eligibility, no-log employees, record-weighted average |
| Leaderboard | PASS: positive totals, ignore orphans, competition ranks, cutoff ties, department-before-ranking |
| Department trend | PASS: database-generated gaps, 92-day bound, weekend/null rates, joining headcount, seven-row requested-range window |
| Five explain targets | PASS: same command builders/filters/sort/pagination; real executionStats |

Route-set comparison confirms all 12 method/path operations. Runtime responses are projected
explicitly rather than validated by FastAPI response models. Publishing the supplied OpenAPI
alone does not prove implementation compliance; independent HTTP/schema tests provide that evidence.
The suite combines real-MongoDB integration tests, pure calculation/model tests, injected failure
tests, and the two simulated replica-metadata tests. It does not use mongomock for aggregations.
Remaining contract interpretations are unchanged: pre-earliest punch-out returns 404 under the
selection rule; equal shift times are rejected on creation; extra derived input fields are ignored.

## Aggregation and index evidence

The final 100k fixture has 500 employees × 200 dates. All five targets and four filter variants
report IXSCAN, no COLLSCAN, and zero reported lookup collection scans. Execution statistics
are present and successful, with positive examined index keys. This executes the real commands;
the endpoint does not substitute another query. Root statistics exclude work in later lookups.

| Main explain target | Time | Root documents examined |
|---|---:|---:|
| Filtered attendance, page 2 | 0.04s | 7 |
| Employee monthly | 0.12s | 1 |
| Department summary | 1.34s | 500 |
| Late leaderboard | 0.23s | 9,500 |
| Department trend, 31 days | 6.68s | 0 (covered root scan; lookups still execute) |

Index creation on the populated fixture took 7.93s and repeat creation succeeded. Separate
Uvicorn startup against sample data reached readiness in 5.79s. These are separate measurements,
not a measurement of full Uvicorn startup against the 100k fixture, and not a latency SLA.

## Runtime and submission status

- **Python 3.11: NOT VERIFIED.** `py -0p` exposes only Python 3.14.8. Source parses with the
  3.11 grammar and installed top-level package metadata permits 3.11, but neither proves a
  3.11 execution. No separate 3.11 environment was created and no software was installed.
- **MongoDB 6.0: NOT VERIFIED.** The actual integration server reports 7.0.41. The pipelines
  use features documented before 6.0, including [dateAdd](https://www.mongodb.com/docs/v7.0/reference/operator/aggregation/dateAdd/)
  and [window stages](https://www.mongodb.com/docs/v7.0/reference/operator/aggregation/setwindowfields/),
  but this is static evidence only. No 6.0 server was available for this audit.
- **Git tracking/diff/public reproduction: NOT VERIFIED.** `git status`, `git diff --stat`,
  and `git ls-files` cannot operate because this directory has no Git metadata. There is no
  public clone to verify. Nothing was initialized, committed, pushed, published or submitted.
- **Filesystem scan: PASS with packaging caveat.** Required files exist; no `.env` or Dockerfile
  was found, and a credential-pattern scan found no hits. This is not a proof about Git history
  or every possible secret. Existing caches and `desktop.ini` remain. `.gitignore` covers them,
  audit runtime files, logs and virtual environments; a raw ZIP would still need explicit exclusions.
- **Dependency consistency: PASS; clean install NOT VERIFIED.** Installed versions are consistent.
  Lower-bound requirements remain unpinned, so a future fresh resolution is not guaranteed to
  reproduce today's exact versions. The existing nonfatal `pymongo[srv]` extra warning is documented
  in VALIDATION.md. A fresh installation was not performed under the no-install constraint.

No existing files or MongoDB data were deleted. Audit-generated databases are retained under
`C:\Users\DELL\AppData\Local\Temp\attendance-independent-audit-20261009\data`.
The pre-existing MongoDB binary/data directory under `attendance-assessment-mongo7` was not cleaned.
Temporary startup-test files were confined to the ignored project `.audit-runtime` directory.

## Remaining blockers and final checklist

| Area | Final status |
|---|---|
| 12 operations, R1–R10 and corrected counterexamples on Python 3.14/MongoDB 7 | PASS |
| 112 tests, compilation, installed dependency consistency | PASS |
| Real aggregation and 100k executionStats/index verification | PASS |
| Required source/docs and inspected plaintext file hygiene | PASS |
| Requested existing `.venv` baseline | FAIL — environment absent |
| Python 3.11 runtime | NOT VERIFIED |
| MongoDB 6.0 runtime | NOT VERIFIED |
| Git-tracked hygiene, diff and clean public-clone reproduction | NOT VERIFIED |
| Final submission sign-off | NOT VERIFIED — withheld |

Correction to the original sign-off interpretation: Python >=3.11 and MongoDB >=6.0
are allowed. The tested runtimes meet those requirements. Restore the isolated project
environment and inspect local Git packaging; a public clone is outside the authorized scope. Exclude retained caches/runtime files from any
submission package. No known tested contract failure remains; these verification gaps do.
