# VIGIA Development Guide

This guide covers setting up the current Python backend, configuring authentication and CSRF protection, running tests, and making changes in line with the repository's existing structure. It describes the implementation as it exists today; it does not assume a particular deployment platform.

## Prerequisites

- Python installed and available from your shell.
- A Python version compatible with the pinned packages in `backend/requirements.txt`.
- Git, if you are working from a local clone.

The project does not currently declare an official supported Python version range. Consult the dependency requirements and your target environment when choosing an interpreter.

## Set up a virtual environment

Run these commands from the repository root.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend\requirements.txt
```

### Unix-like systems

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
```

The dependencies are pinned in `backend/requirements.txt`. There is no separate backend package-install or project-specific setup script.

## Configure environment variables

The application requires authentication and CSRF configuration before it starts.

| Variable                | Requirement | Description                                                                             |
| ----------------------- | ----------- | --------------------------------------------------------------------------------------- |
| `VIGIA_DATABASE_PATH`   | Optional    | SQLite database path. Defaults to `backend/data/schema_registry.sqlite3`.               |
| `VIGIA_CSRF_SECRET`     | Required    | Secret used to generate and validate CSRF tokens. Must contain at least 32 UTF-8 bytes. |
| `VIGIA_TRUSTED_ORIGINS` | Required    | Comma-separated list of trusted HTTP or HTTPS origins.                                  |
| `VIGIA_COOKIE_SECURE`   | Optional    | Defaults to `true`. Controls the Secure attribute of the session cookie.                |
| `VIGIA_ENV`             | Optional    | Must be `development` to allow `VIGIA_COOKIE_SECURE=false`.                             |

### Generate a CSRF secret

`VIGIA_CSRF_SECRET` has no development fallback. Generate a strong random secret and keep it outside source control.

**Windows PowerShell**

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set the generated value in the current PowerShell session:

```powershell
$env:VIGIA_CSRF_SECRET = "paste-generated-secret-here"
```

**Unix-like systems**

```sh
export VIGIA_CSRF_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
```

### Configure trusted origins

`VIGIA_TRUSTED_ORIGINS` must contain explicit HTTP or HTTPS origins, including the scheme and optional port.

For local development:

**Windows PowerShell**

```powershell
$env:VIGIA_TRUSTED_ORIGINS = "http://127.0.0.1:8000,http://localhost:8000"
```

**Unix-like systems**

```sh
export VIGIA_TRUSTED_ORIGINS="http://127.0.0.1:8000,http://localhost:8000"
```

Do not include paths, wildcards, query strings, or fragments in trusted origins.

### Configure the session cookie

The session cookie uses the `Secure` attribute by default. Disabling it is permitted only when `VIGIA_ENV=development`.

For local HTTP development, if necessary:

**Windows PowerShell**

```powershell
$env:VIGIA_ENV = "development"
$env:VIGIA_COOKIE_SECURE = "false"
```

**Unix-like systems**

```sh
export VIGIA_ENV="development"
export VIGIA_COOKIE_SECURE="false"
```

Do not disable the Secure attribute in production environments.

Set all required variables before starting the application. The module-level FastAPI application is constructed during import, so configuration must already be available when the application is loaded.

## Run the API

With the virtual environment active and the required environment variables configured, run this from the repository root:

```sh
uvicorn app.main:app --app-dir backend --reload
```

The API listens at `http://127.0.0.1:8000` by default. `GET /health` reports the current health status. See [API Reference](API.md) for routes and request contracts.

## Configure SQLite persistence

The application reads `VIGIA_DATABASE_PATH` while `create_app()` constructs the repositories. Set it before starting the server process.

**Windows PowerShell**

```powershell
$env:VIGIA_DATABASE_PATH = "C:\path\to\vigia.sqlite3"
uvicorn app.main:app --app-dir backend --reload
```

**Unix-like systems**

```sh
export VIGIA_DATABASE_PATH="/path/to/vigia.sqlite3"
uvicorn app.main:app --app-dir backend --reload
```

If unset, the application uses `backend/data/schema_registry.sqlite3`. The schema registry and incident repositories share the configured database file. Authentication persistence also uses SQLite.

Use a writable file path; an empty environment-variable value is rejected, and the SQLite adapters do not support `:memory:` because they open connections per operation. Relative paths are resolved from the server process's current working directory, so an absolute path avoids ambiguity.

The adapters create the database's parent directory when needed. At application construction, `create_app()` initializes the schema and incident repositories, then composes them into one `SQLiteDatasetAnalysisRepository`. The SQLite aggregate validates matching database paths and busy timeouts when constructed. If a SQLite aggregate is injected, `create_app()` also checks those values against the repositories. It does not verify equivalent settings or atomicity guarantees for a custom aggregate. The aggregate is retained by the application and opens one connection per analysis.

Each analysis runs baseline access or creation, schema-drift detection, and incident, occurrence, and status-history persistence in one transaction. The aggregate starts it with `BEGIN IMMEDIATE`, commits on success, and attempts rollback if the transaction body or commit fails while a transaction is still active. The SQLite repositories initialize their tables when constructed; the aggregate does not recreate them per request.

The existing `create_app(repository=..., incident_repository=...)` injection remains available for a matching SQLite pair. A custom persistence implementation must also be supplied as `dataset_analysis_repository=...`; that aggregate must make the schema and incident UoWs share one transaction. If it is not supplied, the app rejects a non-SQLite pair rather than falling back to separate transactions. For a custom backend, its implementer is responsible for shared-transaction semantics; the app cannot verify them. PostgreSQL support is not currently implemented.

When custom business repositories are used with authentication, the authentication repository must also be configured and must use the same SQLite database path and busy timeout as the business repositories.

## Authentication and authorization

VIGIA uses server-side sessions. Successful login creates a session and sets the `vigia_session` cookie.

The raw session token is stored in the client cookie. Only its SHA-256 hash is persisted in the SQLite database. Passwords are hashed using Argon2id.

The session cookie uses:

- `HttpOnly`
- `SameSite=Lax`
- `Path=/`
- `Secure` by default
- An expiration based on the session lifetime

The backend enforces permissions through the authenticated principal. Client-supplied role information is not trusted for authorization.

### Available roles

| Role                | Read incidents and schemas | Analyze datasets | Change incident status | Approve schemas |
| ------------------- | -------------------------: | ---------------: | ---------------------: | --------------: |
| `viewer`            |                        Yes |               No |                     No |              No |
| `analyst`           |                        Yes |              Yes |                     No |              No |
| `incident_operator` |                        Yes |              Yes |                    Yes |              No |
| `admin`             |                        Yes |              Yes |                    Yes |             Yes |

User administration and account provisioning are not exposed through a public API.

### CSRF protection

State-changing requests must pass trusted-origin validation. The API accepts a valid trusted `Origin` header or, when `Origin` is absent, a valid `Referer` header.

Business state-changing operations require a session-bound CSRF token in the `X-CSRF-Token` header.

`POST /auth/login` is protected by trusted-origin validation but does not require a session-bound CSRF token. `POST /auth/logout` requires a valid CSRF token when an active session exists.

The token is obtained through `GET /auth/csrf` after authentication. It is generated using HMAC-SHA256 and the configured `VIGIA_CSRF_SECRET`.

The CSRF endpoint returns `Cache-Control: no-store`.

The global origin middleware excludes `GET`, `HEAD`, `OPTIONS`, and `TRACE`. This does not make protected read endpoints public: authentication and permission dependencies still apply where required.

## Run tests

`pytest.ini` sets `backend` as the Python import path and `backend/tests` as the test directory. From the repository root, run the full suite with:

```sh
python -m pytest backend/tests -v
```

Run one test module by passing its path.

**Windows PowerShell**

```powershell
python -m pytest backend\tests\test_dataset_analysis_repository.py
python -m pytest backend\tests\test_dataset_analysis_service.py
python -m pytest backend\tests\test_api.py
python -m pytest backend\tests\test_auth_api.py
python -m pytest backend\tests\test_csrf.py
```

**Unix-like systems**

```sh
python -m pytest backend/tests/test_dataset_analysis_repository.py
python -m pytest backend/tests/test_dataset_analysis_service.py
python -m pytest backend/tests/test_api.py
python -m pytest backend/tests/test_auth_api.py
python -m pytest backend/tests/test_csrf.py
```

Other test modules cover CSV ingestion, dataset analysis, the aggregate repository's shared connection and commit/rollback behavior, quality rules, numeric anomaly detection, schema drift and the schema registry, as well as incident models, persistence, services, and management.

API tests use a `tmp_path`-backed SQLite database. The API fixture creates the schema-registry and incident repositories against the same temporary file; `create_app()` composes their analysis aggregate. Tests do not need a shared developer database. Follow that pattern for tests that need persistence; keep unit tests isolated from the default local database.

Authentication and CSRF tests also use isolated test configuration and temporary persistence. Follow the existing fixtures rather than relying on a developer's local database or production secrets.

## Backend organization

The backend code lives in `backend/app/`:

| Module             | Responsibility                                                                                                               |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| `main.py`          | FastAPI application creation, repository/service wiring, middleware, route handling, and HTTP error mapping                  |
| `auth/`            | User authentication, password hashing, session management, authorization dependencies, role permissions, and CSRF protection |
| `ingestion/`       | CSV parsing and upload data validation                                                                                       |
| `quality/`         | Quality report and issue schemas, quality rules, and the analysis engine                                                     |
| `anomaly/`         | Statistical numeric anomaly detection                                                                                        |
| `schema_drift/`    | Comparing DataFrame columns and Pandas dtypes with an expected schema                                                        |
| `schema_registry/` | Schema registry contracts, service operations, and SQLite persistence                                                        |
| `datasets/`        | Orchestrating quality analysis, schema baseline/drift, and incident processing                                               |
| `incidents/`       | Incident domain models, repository contracts and SQLite adapter, detection and management services, and API DTOs             |
| `samples/`         | Sample CSV data                                                                                                              |
| `core/`            | Minimal package scaffold                                                                                                     |

Tests live in `backend/tests/` and are organized by area, including `test_api.py`, `test_auth_api.py`, `test_csrf.py`, `test_csv_reader.py`, `test_quality_engine.py`, `test_anomaly_detector.py`, `test_schema_drift.py`, `test_schema_registry.py`, and incident-focused modules.

## Development conventions

- Keep HTTP concerns in the FastAPI layer, business rules in services, and persistence behind repository contracts and adapters.
- Reuse existing domain models, exception types, service methods, and DTOs instead of duplicating their behavior.
- Keep API request/response schemas separate from domain models where the existing API does so.
- Match nearby code's type annotations, naming, formatting, and docstring style.
- Add focused pytest coverage for new behavior and relevant invalid inputs. Prefer the existing `tmp_path` pattern when a test needs SQLite persistence.
- Keep authentication and authorization decisions in backend dependencies and services. Do not trust role or actor values supplied by clients.
- Protect new state-changing endpoints with the same trusted-origin and CSRF mechanisms used by existing business routes.
- Update the relevant documentation when API or contributor-facing behavior changes.

The repository does not define a separate formatter, linter, or development command in the inspected configuration. Use the existing test suite for automated verification and avoid documenting unconfigured tooling as required.

## Recommended contribution workflow

1. Identify the existing module, service, repository contract, and nearby tests for the behavior being changed.
2. Keep the change within the appropriate layer; add or adjust dependency wiring in `main.py` only when the feature needs an HTTP endpoint.
3. Add focused tests alongside the related test modules. Use temporary files for SQLite integration and persistence tests.
4. Run the specific test module first, then run the full suite with `python -m pytest backend/tests -v` when appropriate.
5. Review the API and documentation for any changed request, response, persistence, or error behavior.

## Current contributor-facing limitations

- SQLite is the only implemented persistence backend. PostgreSQL support is not present.
- User administration and account provisioning are not exposed through a public API.
- The frontend directory is a placeholder; no frontend is implemented.
- Docker and CI/CD workflows are not configured.
- Incident collection responses do not include total-count pagination metadata.
- Only the SQLite aggregate transaction is implemented; custom persistence backends must provide their own aggregate.
- No official Python support range is declared.
