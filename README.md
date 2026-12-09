# VIGIA

**Data quality, schema change, and incident visibility for CSV datasets.**

VIGIA is a backend project for detecting data problems early and making them traceable. It analyzes uploaded CSV datasets, compares their structure with a registered baseline, and records detected issues as incidents with occurrences and status history.

The API includes session-based authentication, role-based authorization (RBAC), and CSRF protection for state-changing operations.

## Key Features

- **Data Quality** — profiles columns and reports missing values and duplicate rows, with a quality score.
- **Statistical Anomaly Detection** — identifies numeric outliers using interquartile range (IQR) bounds.
- **Schema Drift** — detects added or removed columns and changes to Pandas dtypes compared with a dataset's registered baseline.
- **Schema Registry** — creates a dataset baseline on its first analysis and keeps version history. A new schema version requires explicit approval.
- **Incident Management** — converts quality and schema drift issues into incidents, records analysis occurrences and status history, and supports revision-checked status changes.
- **Session-based Authentication** — authenticates users through server-side sessions and an HttpOnly cookie.
- **Role-based Authorization (RBAC)** — enforces server-defined permissions for reading incidents and schemas, analyzing datasets, changing incident statuses, and approving schema versions.
- **CSRF Protection** — validates trusted request origins and session-bound CSRF tokens for state-changing operations.
- **Audit Attribution** — records the authenticated user responsible for incident status changes and schema approvals.

## Architecture Overview

The backend processes an analysis through these stages:

1. `POST /datasets/analyze` validates and reads a CSV upload into a Pandas DataFrame.
2. The quality engine builds column profiles, detects missing values, duplicate rows, and numeric anomalies, and calculates a quality score.
3. VIGIA derives the column schema from Pandas dtypes. On the first analysis, it stores this as the dataset baseline; on later analyses, it detects drift against that baseline.
4. Quality and drift issues are sent to the incident service. Incidents are deduplicated by dataset, issue code, and column; analysis occurrences and status changes are stored separately.
5. The API returns the quality report, drift issues, baseline information, and incident-processing counts.

Authentication is handled separately through server-side sessions. The session token is stored in an HttpOnly cookie, while only its SHA-256 hash is persisted in the authentication database.

Authorization is enforced at the API boundary through role-based permissions. State-changing requests are protected by trusted-origin validation and session-bound CSRF tokens.

For an analysis, baseline persistence and incident writes share one SQLite transaction; see [the architecture guide](docs/ARCHITECTURE.md) for details.

The schema registry, incident repositories, and authentication components use SQLite. By default, application data is stored in `backend/data/schema_registry.sqlite3`; set `VIGIA_DATABASE_PATH` to use another database file.

## Tech Stack

- Python
- FastAPI
- Pandas
- Pydantic
- SQLite (Python's standard-library `sqlite3`)
- Argon2id password hashing through `pwdlib`
- HMAC-SHA256 for session-bound CSRF tokens
- Pytest
- Uvicorn

## Project Structure

The tree below is representative, not an exhaustive listing of every file.

```text
.
├── README.md
├── backend/
│   ├── app/
│   │   ├── anomaly/          # Numeric anomaly detection
│   │   ├── auth/             # Authentication, sessions, RBAC, and CSRF
│   │   ├── core/             # Minimal package scaffold
│   │   ├── datasets/         # Analysis orchestration
│   │   ├── incidents/        # Incident domain, services, API schemas, SQLite
│   │   ├── ingestion/        # CSV reading and validation
│   │   ├── quality/          # Quality rules, engine, and report schemas
│   │   ├── schema_drift/     # DataFrame-to-baseline comparisons
│   │   ├── schema_registry/  # Schema versioning and SQLite persistence
│   │   ├── samples/
│   │   │   └── customers.csv
│   │   └── main.py           # FastAPI application and routes
│   ├── data/                 # Local persistence directory
│   ├── requirements.txt
│   └── tests/                # Pytest suite
├── docs/
│   ├── ARCHITECTURE.md
│   ├── API.md
│   └── DEVELOPMENT.md
├── frontend/                 # Placeholder; no frontend implementation yet
│   └── .gitkeep
└── pytest.ini
```

## Getting Started

### Requirements

- Python compatible with the pinned packages in `backend/requirements.txt`
- A shell with support for Python virtual environments

The repository does not currently declare a supported Python version range.

### Create and activate a virtual environment

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Unix-like shells**

```sh
python3 -m venv .venv
source .venv/bin/activate
```

### Install dependencies

**Windows PowerShell**

```powershell
python -m pip install -r backend\requirements.txt
```

**Unix-like shells**

```sh
python -m pip install -r backend/requirements.txt
```

### Configure environment variables

Authentication and CSRF configuration must be provided before starting the application.

| Variable                | Requirement | Description                                                                             |
| ----------------------- | ----------- | --------------------------------------------------------------------------------------- |
| `VIGIA_DATABASE_PATH`   | Optional    | SQLite database path. Defaults to `backend/data/schema_registry.sqlite3`.               |
| `VIGIA_CSRF_SECRET`     | Required    | Secret used to generate and validate CSRF tokens. Must contain at least 32 UTF-8 bytes. |
| `VIGIA_TRUSTED_ORIGINS` | Required    | Comma-separated list of trusted HTTP or HTTPS origins.                                  |
| `VIGIA_COOKIE_SECURE`   | Optional    | Defaults to `true`. Controls the Secure attribute of the session cookie.                |
| `VIGIA_ENV`             | Optional    | Must be set to `development` to allow `VIGIA_COOKIE_SECURE=false`.                      |

`VIGIA_TRUSTED_ORIGINS` must contain explicit origins, including their scheme and optional port, for example:

```text
VIGIA_TRUSTED_ORIGINS=http://127.0.0.1:8000,http://localhost:8000
```

Do not include paths, wildcards, query strings, or fragments in trusted origins.

`VIGIA_CSRF_SECRET` has no development fallback. Generate a strong random secret of at least 32 bytes and keep it outside source control.

For example, on Windows PowerShell:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set the resulting value in your environment before starting the API. Do not commit secrets to the repository.

The session cookie is Secure by default. Disabling this attribute is permitted only when `VIGIA_ENV=development`.

### Run the API

From the repository root, start the development server:

```sh
uvicorn app.main:app --app-dir backend --reload
```

The health endpoint is available at
[`http://127.0.0.1:8000/health`](http://127.0.0.1:8000/health) and returns a `healthy` status when the application is running.

To select a database file, set `VIGIA_DATABASE_PATH` before starting the application. If it is unset, VIGIA uses `backend/data/schema_registry.sqlite3`.

## Authentication and Authorization

VIGIA uses server-side sessions. After successful login, the API places an opaque session token in the `vigia_session` cookie.

The cookie uses the following attributes:

- `HttpOnly`
- `SameSite=Lax`
- `Path=/`
- `Secure` by default
- An expiration based on the session lifetime

The raw session token is not stored in the SQLite database. Only its SHA-256 hash is persisted.

Passwords are hashed using Argon2id.

### Available roles

| Role                | Read incidents and schemas | Analyze datasets | Change incident status | Approve schemas |
| ------------------- | -------------------------: | ---------------: | ---------------------: | --------------: |
| `viewer`            |                        Yes |               No |                     No |              No |
| `analyst`           |                        Yes |              Yes |                     No |              No |
| `incident_operator` |                        Yes |              Yes |                    Yes |              No |
| `admin`             |                        Yes |              Yes |                    Yes |             Yes |

Permissions are defined and enforced by the backend. Client-supplied role information is not trusted for authorization.

### CSRF protection

State-changing requests must pass trusted-origin validation. The API accepts a valid trusted `Origin` header or, when `Origin` is absent, a valid `Referer` header.

Business state-changing operations require a session-bound CSRF token in the `X-CSRF-Token` header.

`POST /auth/login` is protected by trusted-origin validation but does not require a session-bound CSRF token. `POST /auth/logout` requires a valid CSRF token when an active session exists.

The token is obtained through `GET /auth/csrf` after authentication. It is generated using HMAC-SHA256 and the configured `VIGIA_CSRF_SECRET`.

The CSRF endpoint returns `Cache-Control: no-store`.

Safe HTTP methods (`GET`, `HEAD`, `OPTIONS`, and `TRACE`) are excluded from the global origin middleware. This does not make protected read endpoints public: authentication and permission dependencies still apply where required.

## API Overview

| Method  | Endpoint                                | Purpose                                            |
| ------- | --------------------------------------- | -------------------------------------------------- |
| `GET`   | `/`                                     | Return static service metadata                     |
| `GET`   | `/health`                               | Check application health                           |
| `POST`  | `/auth/login`                           | Authenticate credentials and create a session      |
| `POST`  | `/auth/logout`                          | Revoke the current session and clear the cookie    |
| `GET`   | `/auth/me`                              | Return the authenticated user's public information |
| `GET`   | `/auth/csrf`                            | Generate a CSRF token for the current session      |
| `POST`  | `/datasets/analyze`                     | Upload and analyze a CSV dataset                   |
| `PUT`   | `/datasets/{dataset_id}/schema`         | Explicitly approve a schema version                |
| `GET`   | `/datasets/{dataset_id}/schema/history` | List registered schema versions                    |
| `GET`   | `/incidents`                            | List incidents with filters and pagination         |
| `GET`   | `/incidents/{incident_id}`              | Retrieve an incident                               |
| `GET`   | `/incidents/{incident_id}/occurrences`  | List incident occurrences                          |
| `GET`   | `/incidents/{incident_id}/history`      | List status changes                                |
| `PATCH` | `/incidents/{incident_id}/status`       | Change status using an expected revision           |

### Authentication endpoints

`POST /auth/login` accepts login credentials. Successful authentication returns the authenticated user's ID and role and sets the session cookie.

Invalid credentials return HTTP 401 with a generic error message.

`GET /auth/me` returns the authenticated user's public information. It requires a valid session.

`GET /auth/csrf` returns a CSRF token for the current authenticated session. It requires a valid session.

`POST /auth/logout` revokes the current valid session and clears the session cookie. When an active session exists, the request must include a valid CSRF token. An absent or invalid session is handled idempotently by clearing the cookie.

### Dataset and schema endpoints

`GET /datasets/{dataset_id}/schema/history` returns `dataset_id` and `versions`. It can return HTTP 404 when no schema versions are registered.

`POST /datasets/analyze` accepts a multipart CSV upload and requires the `Idempotency-Key` header. The value is passed to the analysis as `analysis_id` and is used by incident processing to identify duplicate occurrences.

It does not cache or replay an analysis response, prevent the analysis from running again, or bind the key to a request payload. Empty keys and keys with leading or trailing whitespace are rejected with HTTP 422.

Dataset analysis requires the `analyst`, `incident_operator`, or `admin` role, as well as valid CSRF protection.

Schema approval requires the `admin` role and valid CSRF protection.

### Incident endpoints

`GET /incidents` supports the `dataset_id`, `status`, `severity`, and `code` filters.

Incident, occurrence, and status-history list endpoints support pagination with `limit` (1–100, default 50) and `offset` (non-negative, default 0). Collection responses include `items`, `limit`, and `offset`; they do not include a total count.

Incident and schema read operations require an authenticated user with the corresponding read permission.

`PATCH /incidents/{incident_id}/status` requires:

- `status`: a valid `IncidentStatus`.
- `expected_revision`: a strict integer greater than or equal to 1.
- `reason`: a value that is not empty or whitespace-only.

Extra fields, including `actor`, are rejected. The API derives the actor from the authenticated principal instead of accepting it from the client.

Status changes require the `incident_operator` or `admin` role and valid CSRF protection.

Nonexistent incidents return 404. Stale revisions and invalid transitions return 409. Invalid parameters or request bodies return 422, and unexpected failures return 500.

Repeating the current status is a no-op: it does not increment the revision or add a history record.

## Running Tests

From the repository root, run:

```sh
python -m pytest
```

`pytest.ini` configures `backend` as the Python import path and `backend/tests` as the test directory.

The most recently reported full-suite run passed **416 tests**. This is a historical result, not a guarantee for every checkout or environment.

## Current Limitations

- The `frontend/` directory is only a placeholder; no frontend is implemented.
- User administration and account provisioning are not exposed through a public API.
- SQLite is the current persistence backend; PostgreSQL is not implemented.
- Docker and CI/CD workflows are not configured.
- The collection APIs do not provide total-count pagination metadata.
- Dataset freshness or stale-dataset detection is not implemented.

## Roadmap

The following items are planned, not implemented:

- Build a frontend for exploring quality results and managing incidents.
- Evaluate PostgreSQL support and deployment/backup requirements.
- Add Docker-based development or deployment workflows.
- Add CI workflows for automated checks.
- Explore dataset freshness monitoring.
- Evaluate additional operational and account-management capabilities.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [API reference](docs/API.md)
- [Development guide](docs/DEVELOPMENT.md)
