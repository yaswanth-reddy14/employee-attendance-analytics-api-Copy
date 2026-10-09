# Employee Attendance and Analytics API

The supplied contract is implemented in `app/main.py`. Requirements: Python 3.11+ and
MongoDB 6.0+ (validated on Python 3.14.8 and MongoDB 7.0.41). These versions satisfy
the stated minimums. The application connects only to MongoDB.

Install and run from the repository root (PowerShell):

Create a local environment (PowerShell activation is not required). On a fresh clone:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:MONGO_URI = 'mongodb://localhost:27017'
$env:MONGO_DB = 'attendance_db'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Install MongoDB 6.0 or newer separately and start it using your chosen local service or
standalone setup before launching the API. Set `MONGO_URI` to that running server; the
example assumes port 27017. No server, data directory, credentials, or virtual environment
is bundled. `MONGO_DB` selects the application's database (default `attendance_db`).
The current working copy has a local ignored `.venv`; a fresh clone must create its own.

The specified `uvicorn app.main:app --port 8000` also works when Python's Scripts directory
is on PATH. On POSIX shells, use `export MONGO_URI=...` and `export MONGO_DB=...`.
Real environment variables take precedence; no `.env` is supplied or required.
Indexes are created automatically. MongoDB must be available and seeded natural keys must
be unique at startup; health pings MongoDB and returns 503 on an outage after startup.

Use `.\.venv\Scripts\python.exe sample_seed.py` only against a disposable database: the supplied script deletes
all employees and attendance logs in the configured database before loading its samples.

Contract: [openapi.yaml](openapi.yaml), published unchanged at `/openapi.json` and browsable
at `/docs`. Storage: [DATA_MODEL.md](DATA_MODEL.md). Rule mapping: [REQUIREMENTS.md](REQUIREMENTS.md).
Review: [REVIEW.md](REVIEW.md). Decisions: [DECISIONS.md](DECISIONS.md).
Implementation walkthrough and interview questions: [INTERVIEW.md](INTERVIEW.md).

Tests use fresh UUID-named databases and remove them afterward; they do not use `MONGO_DB`.
The test MongoDB user needs permission to create/drop those test databases.
Set `$env:TEST_KEEP_DATABASES = '1'` to retain all generated test databases when deletion
is prohibited. This changes teardown only, not assertions or isolation between tests.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:TEST_MONGO_URI = 'mongodb://localhost:27017'
$env:TEST_KEEP_DATABASES = '1' # Retain generated test databases; omit for default teardown.
New-Item -ItemType Directory -Force .audit-runtime | Out-Null
$env:TEMP = Join-Path (Get-Location) '.audit-runtime'
$env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m compileall -q app tests sample_seed.py
.\.venv\Scripts\python.exe -m pytest -q -s
.\.venv\Scripts\python.exe -m pytest tests/test_contract_explain.py -q -s -k 100k
```

The default suite includes the 100,000-record test. `.\.venv\Scripts\python.exe -m pytest -q -m "not slow"`
omits it. Without reachable MongoDB, integration tests explicitly skip; unit tests still run.
Actual commands, outcomes, timings and remaining verification limits are in [VALIDATION.md](VALIDATION.md).
The latest independent review and current readiness blockers are in [FINAL_AUDIT.md](FINAL_AUDIT.md).

Known limits: actor names are unverified free text; there is no authentication, authorization,
rate limiting, deletion, or employee editing in the contract. List totals and pages are separate
reads and can differ during concurrent writes. Analytics similarly do not promise a multi-document
snapshot. Atomic attendance writes preserve their embedded history; a connection failure after
a successful server write can leave the client uncertain whether it succeeded, so reload before
retrying. Embedded history grows with corrections. Python 3.11 specifically and MongoDB 6.0
specifically have not been runtime-tested; testing those exact minimum versions is optional,
not a submission blocker. Dependency ranges are unpinned, so future installs can resolve
different versions. All specified endpoints are implemented.
