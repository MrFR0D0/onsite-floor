# onsite-floor

[![CI](https://github.com/MrFR0D0/onsite-floor/actions/workflows/ci.yml/badge.svg)](https://github.com/MrFR0D0/onsite-floor/actions/workflows/ci.yml)

Self-hosted OEE and shop-floor traceability for small manufacturers.

> **Status:** early development. The technical foundation and user access are ready; the production features come next. See [Status](#status).

## The problem

In a small factory, what happens on the shop floor often lives in paper logs and in people's memory:

- **Lost time is invisible.** A machine counts as busy for the whole shift, but nobody knows how much of it went to breakdowns, setup and waiting.
- **The history of a batch is rebuilt by hand.** A customer complaint means leafing through journals to find out which machine made the part and who worked on it.
- **Ready-made systems do not fit.** They are expensive, take months to introduce, and every change in the process needs a contractor.

onsite-floor is meant to replace this with recorded facts: how machines really work, why they stand still, and the path of every batch. It runs on the factory's own server, so the data never leaves the building, and no feature may depend on the internet.

I worked as a lead process engineer at an aviation plant for six years before moving to software development. This project is about the problems of that job.

## Status

| Area | What it covers | State |
|---|---|---|
| Technical foundation | Settings, logging, one format for answers and errors, migrations, CI | ✅ Ready |
| Users and access | Sign-in, sessions, roles and permissions, audit log | ✅ Ready |
| Production data | Equipment, shift calendar, process plans, batches, shop-floor events | 🔜 Next |
| Machine efficiency | OEE, causes of downtime, bottlenecks | 📋 Planned |
| Traceability | History of a batch, defects linked to the operation and the machine | 📋 Planned |
| Web interface | Pages for the people on the shop floor and in the office | 📋 Planned |

## Tech stack

| Part | Tools |
|---|---|
| Backend | Python 3.14, FastAPI, Pydantic, SQLAlchemy 2 (async), Alembic |
| Database | PostgreSQL 18, TimescaleDB |
| Quality | pytest, mypy (strict), Ruff, pre-commit |
| Infrastructure | Docker Compose, GitHub Actions, CodeQL, Dependabot, uv |

## Architecture

Every feature is a package of its own with three layers. The application knows only the `Feature` object that the package exposes.

```text
backend/src/onsite_floor/
├── app.py                 builds the application and plugs the features in
├── core/                  shared by all features: database, errors, logging, audit log
└── features/
    └── auth/
        ├── module.py      the only thing the application imports from the feature
        ├── presentation/  HTTP: endpoints, schemas, cookies
        ├── domain/        business rules, one class per operation
        └── data/          storage: PostgreSQL, and memory for the tests
```

- **The domain does not know about the framework or the database.** It imports neither FastAPI nor SQLAlchemy and describes the storage it needs with `Protocol` classes.
- **One operation, one class, explicit transactions.** An operation such as [`SignInInteractor`](backend/src/onsite_floor/features/auth/domain/interactors/sign_in.py) decides itself when its work is saved, through a [unit of work](backend/src/onsite_floor/core/unit_of_work.py). Repositories never commit.

## Worth a look in the code

- **An audit log that the service cannot rewrite.** The service connects with a limited database account that can only read the log and add to it; it cannot even choose the time of an entry. A trigger also refuses changes. See the [migration](backend/migrations/versions/2026_12_23_0948-220d88960c08_create_the_audit_log_table.py) and the [test of the rights](backend/tests/db/test_application_rights.py).
- **Password guessing is slowed down, not locked out.** After several mistakes each pause is twice as long as the one before, up to a limit. An attempt is counted before the password is checked, so many requests sent at once do not get around the limit. See [`LoginInteractor`](backend/src/onsite_floor/features/auth/domain/interactors/login.py).
- **A refusal does not tell which logins exist.** An unknown login and a wrong password get the same answer, and both cost one password check, so the response time gives no hint either.
- **One set of tests for both storages.** The [contract tests](backend/tests/contract) run against the memory version and against PostgreSQL, so the fast tests can rely on the memory version behaving like the real one.
- **CI checks the database too.** It starts PostgreSQL, applies all migrations and fails if a model was changed without a migration. See the [workflow](.github/workflows/ci.yml).

## Documentation

- **Run it:** [locally](#running-the-backend-locally) · [with a database](#running-with-a-database) · [migrations](#database-migrations) · [the first administrator](#the-first-administrator) · [configuration](#configuration)
- **Use the API:** [request ID and access log](#request-id-and-access-log) · [response format](#response-format) · [error format](#error-format)
- **Develop:** [tests](#running-the-tests) · [code quality](#code-quality) · [license](#license)

## Running the backend locally

Requires Python 3.14+ and [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync
uv run uvicorn onsite_floor.app:app --reload
```

The API is then available at http://localhost:8000, with interactive documentation at http://localhost:8000/docs and a health check at http://localhost:8000/api/health.

The server starts without a database. `/api/health` only says that the process is alive; `/api/health/ready` also checks the database and answers `503` while it is unreachable (see [Running with a database](#running-with-a-database)).

## Running with a database

The service uses PostgreSQL with the [TimescaleDB](https://github.com/timescale/timescaledb) extension. `compose.yaml` runs it for local development; it requires [Docker](https://docs.docker.com/get-docker/) with Compose.

```bash
docker compose up -d db     # start the database in the background
docker compose ps           # wait until its status is "healthy"
docker compose stop db      # stop it; the data stays
docker compose down         # remove the container; the data stays in the volume
docker compose down -v      # remove the container AND the data
```

The database listens on `127.0.0.1:5432` only (not reachable from other machines), and its name is `onsite_floor`. It has two accounts:

| Account | Default password | Who uses it | What it may do |
|---|---|---|---|
| `onsite_floor` | `onsite_floor` | the migrations | everything: it owns the tables |
| `onsite_floor_app` | `onsite_floor_app` | the service and its commands | only what the migrations grant; it can add entries to the audit log, but not change or delete them |

So whoever breaks into the running service cannot erase the traces in the audit log. This holds only while the service cannot find the password of the owner: on a server, do not keep `ONSITE_FLOOR_MIGRATION_DATABASE_URL` in the `.env` of the service, set it only for the time the migrations run.

The defaults of the settings match these accounts. Do not use these passwords anywhere but on your own machine: set `POSTGRES_PASSWORD` and `POSTGRES_APP_PASSWORD` before the first start. They are applied only when the database is created, so changing them later has no effect on an existing one.

Two health endpoints serve different purposes:

| Endpoint | Question it answers | When the database is down |
|---|---|---|
| `GET /api/health` | Is the process alive? | `200`: restarting a healthy process would not repair the database |
| `GET /api/health/ready` | Can the service do its work? | `503` with `{"message": "Database is unavailable", "code": "DATABASE_UNAVAILABLE"}` |

Use the first as a liveness probe and the second as a readiness probe (Kubernetes) or a health check (Docker Compose).

## Database migrations

The database schema is managed with [Alembic](https://alembic.sqlalchemy.org/). The migration scripts are in `backend/migrations/versions/`, and Alembic records the last applied one in the `alembic_version` table. Run the commands from `backend/` with the database started:

```bash
uv run alembic upgrade head                    # apply all migrations that are not applied yet
uv run alembic current                         # show which migration the database is on
uv run alembic history                         # list all migrations
uv run alembic downgrade -1                    # revert the last applied migration
uv run alembic revision -m "describe change"   # create an empty migration file to fill in
```

Alembic connects with `ONSITE_FLOOR_MIGRATION_DATABASE_URL` as the owner of the tables, not with the `ONSITE_FLOOR_DATABASE_URL` of the application. Both must point to the same database.

A migration that creates a table also grants the rights on it to `onsite_floor_app`. Without them the service cannot use the table; a test in `tests/db/test_application_rights.py` reminds you.

When you move to a newer TimescaleDB image in `compose.yaml`, update the extension inside the existing database too. Run this as the first command of a new `psql` session (it must come before anything else in that session):

```sql
ALTER EXTENSION timescaledb UPDATE;
```

The migration tests in `tests/db` create a temporary database for each test and drop it afterwards, so your working database is not touched.

## The first administrator

A new database has no users. After the migrations, create the first one from `backend/`:

```bash
uv run onsite-floor create-admin            # the login is `admin`; choose another one with --login
```

The command shows a random password once. After the first sign-in the service lets the administrator do only one thing: choose a password of his own (at least 12 characters). Running the command again changes nothing while there is an administrator.

There is no "forgot my password" e-mail, because the service may run without the internet. Whoever has access to the server gives the user a new random password instead, which also ends all his sessions:

```bash
uv run onsite-floor reset-password anna
```

To try it at http://localhost:8000/docs: call `POST /api/auth/login`, copy `csrf_token` from the answer, press **Authorize** and paste it. The other requests then work. Use Chrome or Firefox: Safari does not keep a `Secure` cookie from `http://localhost` (or set `ONSITE_FLOOR_COOKIE_SECURE=false` on your own machine).

## Configuration

Settings are read from environment variables prefixed with `ONSITE_FLOOR_`, or from a `.env` file in the directory the app is started from. To get started:

```bash
cd backend
cp .env.example .env
```

**Logging and debugging**

- `ONSITE_FLOOR_LOG_LEVEL`: minimum severity that is logged. One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. Default: `INFO`.
- `ONSITE_FLOOR_LOG_FORMAT`: `text` for human-readable lines, `json` for one JSON object per line. Default: `text`.
- `ONSITE_FLOOR_ACCESS_LOG`: one log line per request with the method, path, status and duration. `true` or `false`. Default: `true`.
- `ONSITE_FLOOR_FASTAPI_DEBUG_MODE`: FastAPI debug mode with detailed error pages. `true` or `false`. Default: `false`.

**Database**

Both addresses have the format `postgresql+asyncpg://USER:PASSWORD@HOST:PORT/DATABASE`. By default they point to the database from `compose.yaml` (`onsite_floor` on `localhost:5432`).

- `ONSITE_FLOOR_DATABASE_URL`: PostgreSQL connection of the service. Use the account with limited rights, not the owner of the tables. It contains the password and is never printed in logs or errors, so set it from the environment, not from the code. Default account: `onsite_floor_app`.
- `ONSITE_FLOOR_MIGRATION_DATABASE_URL`: PostgreSQL connection for the migrations only, with the account that owns the tables. The service does not read it. Default account: `onsite_floor`.

**Sign-in and sessions**

- `ONSITE_FLOOR_SESSION_IDLE_TIMEOUT_MINUTES`: a session ends after this many minutes without requests. Default: `120`.
- `ONSITE_FLOOR_SESSION_MAX_AGE_MINUTES`: a session ends after this many minutes in any case. Default: `720`.
- `ONSITE_FLOOR_LOGIN_ATTEMPTS_BEFORE_PAUSE`: which wrong password in a row starts the pauses before the next attempt. From `1` to `20`. Default: `5`.
- `ONSITE_FLOOR_LOGIN_MAX_PAUSE_MINUTES`: a pause never grows longer than this many minutes. From `1` to `1440`. Default: `15`.
- `ONSITE_FLOOR_COOKIE_SECURE`: send the session cookie over HTTPS only. `true` or `false`; turn it off only in an isolated trusted network. Default: `true`.

## Request ID and access log

Every response carries an `X-Request-ID` header. If the client or a proxy in front of the service sends this header with a safe value (up to 64 letters, digits, `.`, `_` or `-`), the service keeps it; otherwise it generates one. The same identifier is written into every log line the request produces, so a reported problem can be found by quoting the id from its response:

```
2026-11-29 09:42:08,713 INFO     [5099bbb5a49443fca8647170a7a41c9c] onsite_floor.access: GET /missing 404 0.5 ms
```

Each request is written once to the access log (switch it off with `ONSITE_FLOOR_ACCESS_LOG=false`). The query string is never logged, because it may carry tokens. Probes of `/api/health` are logged at `DEBUG` only, so that Docker or Kubernetes health checks do not fill the log. In JSON mode `request_id`, `method`, `path`, `status` and `duration_ms` are separate keys.

## Response format

A successful answer always has two parts: `data` (the result) and `meta` (information about the answer itself). For a single object `meta` is empty:

```json
{"data": {"id": 42, "name": "Drilling"}, "meta": {}}
```

A list endpoint returns one page and accepts `limit` (1 to 100, default 50) and `offset` (default 0):

```
GET /api/processes?limit=20&offset=40
```

```json
{
  "data": [{"id": 41, "name": "Drilling"}],
  "meta": {"total": 120, "limit": 20, "offset": 40}
}
```

`total` counts the matching objects over all pages. A page past the end is not an error: `data` is an empty list and `meta` stays the same. Invalid paging parameters are answered with the error format below.

## Error format

Every error the API returns has the same JSON shape, so a frontend can handle them in one place:

```json
{"message": "Process '42' was not found", "code": "PROCESS_NOT_FOUND"}
```

`message` is for developers and logs; the frontend chooses its own user-facing text by the stable `code`. An invalid request also carries `details` with one entry per offending field:

```json
{
  "message": "Request validation failed",
  "code": "REQUEST_INVALID",
  "details": [{"field": "name", "message": "Field required"}]
}
```

| Situation | Status | `code` |
|---|---|---|
| Object does not exist | 404 | `OBJECT_NOT_FOUND` or a feature-specific code |
| Conflict with the current state | 409 | `CONFLICT` or a feature-specific code |
| Data violates a business rule | 422 | `VALIDATION_FAILED` or a feature-specific code |
| Not authenticated / not allowed | 401 / 403 | `AUTHENTICATION_REQUIRED` / `PERMISSION_DENIED` |
| External system unavailable | 502 | `GATEWAY_UNAVAILABLE` |
| Malformed request | 422 | `REQUEST_INVALID` |
| Unknown path / wrong method | 404 / 405 | `NOT_FOUND` / `METHOD_NOT_ALLOWED` |
| Unexpected failure | 500 | `INTERNAL_ERROR` (no internal details are exposed) |

## Running the tests

```bash
cd backend
uv run pytest            # run all tests
uv run pytest --cov      # with a coverage report
```

The tests in `tests/db` talk to a real database, so start it first (`docker compose up -d db`). When it is not running they are skipped with a hint, and `uv run pytest -m "not db"` leaves them out on purpose. In CI the database is always started, and unreachable means failed, not skipped.

## Code quality

[Ruff](https://docs.astral.sh/ruff/) is used for linting and formatting, [mypy](https://mypy.readthedocs.io/) in strict mode for type checking.

```bash
cd backend
uv run ruff check .            # find problems
uv run ruff check . --fix      # fix what can be fixed safely
uv run ruff format .           # format the code
uv run ruff format --check .   # only check formatting
uv run mypy                    # check types
```

### Git hooks

[pre-commit](https://pre-commit.com/) runs the same checks as CI before every commit: ruff lint, ruff formatting and mypy (only when `backend/` changes), plus generic file checks on every staged file (broken YAML or TOML, leftover merge-conflict markers, files over 500 KB). Git does not copy hooks when a repository is cloned, so they are switched on once per clone:

```bash
cd backend
uv sync                      # installs pre-commit together with the other dev dependencies
uv run pre-commit install    # one time: creates the git hook
```

From then on every `git commit` runs the checks by itself, and a commit with problems is refused until they are fixed (`uv run ruff check . --fix` and `uv run ruff format .` fix most of them). The hooks use the ruff and mypy from `uv.lock` and the settings from `pyproject.toml`, so they cannot differ from CI. CI runs the same checks, so a commit made without the hooks is still caught there. To run the checks by hand: `uv run pre-commit run --all-files`; to skip them once: `git commit --no-verify`.

## License

Source-available under the [PolyForm Shield License 1.0.0](LICENSE). The source code is public and free to use, but the license does not allow using it to build a competing product. This is not an OSI-approved open-source license.
