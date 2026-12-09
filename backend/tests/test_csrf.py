
import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

from app.auth.csrf import (
    generate_csrf_token,
    parse_trusted_origins,
    validate_csrf_request,
    validate_csrf_token,
    validate_request_origin,
)
from app.auth.dependencies import SESSION_COOKIE_NAME
from app.auth.models import UserRole
from app.auth.sqlite_repository import SQLiteAuthRepository
from app.incidents.sqlite_repository import SQLiteIncidentRepository
from app.main import create_app
from app.schema_registry.sqlite_repository import SQLiteSchemaRegistryRepository


_SECRET = b"test-csrf-secret-with-at-least-32-bytes"
_SESSION_TOKEN = "session-token"
_TRUSTED_ORIGINS = parse_trusted_origins("https://trusted.example")


def _headers(*items: tuple[str, str]) -> Headers:
    return Headers(
        raw=[
            (name.lower().encode("ascii"), value.encode("ascii"))
            for name, value in items
        ]
    )


@pytest.fixture
def middleware_client(tmp_path):
    database_path = tmp_path / "csrf-middleware.sqlite3"
    repository = SQLiteSchemaRegistryRepository(database_path)
    incident_repository = SQLiteIncidentRepository(database_path)
    app = create_app(
        repository=repository,
        incident_repository=incident_repository,
        auth_repository=SQLiteAuthRepository(database_path),
    )

    with TestClient(app, base_url="https://testserver") as client:
        yield client


@pytest.fixture
def authenticated_business_client(tmp_path):
    database_path = tmp_path / "csrf-business.sqlite3"
    repository = SQLiteSchemaRegistryRepository(database_path)
    incident_repository = SQLiteIncidentRepository(database_path)
    app = create_app(
        repository=repository,
        incident_repository=incident_repository,
        auth_repository=SQLiteAuthRepository(database_path),
    )
    app.state.auth_service.create_user(
        "csrf-admin",
        "csrf-admin-password",
        role=UserRole.ADMIN,
    )

    with TestClient(app, base_url="https://testserver") as client:
        authenticated_session = app.state.auth_service.authenticate(
            "csrf-admin",
            "csrf-admin-password",
        )
        client.cookies.set(
            SESSION_COOKIE_NAME,
            authenticated_session.session_token,
        )
        yield client


def _csrf_token(client: TestClient) -> str:
    response = client.get("/auth/csrf")
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_generate_csrf_token_is_deterministic_for_same_inputs():
    first = generate_csrf_token(_SESSION_TOKEN, _SECRET)
    second = generate_csrf_token(_SESSION_TOKEN, _SECRET)

    assert first == second


def test_generate_csrf_token_differs_by_session_and_secret():
    token = generate_csrf_token(_SESSION_TOKEN, _SECRET)

    assert generate_csrf_token("another-session", _SECRET) != token
    assert generate_csrf_token(
        _SESSION_TOKEN,
        b"different-secret-with-at-least-32-bytes",
    ) != token


def test_generate_csrf_token_rejects_short_secret_and_empty_session():
    with pytest.raises(ValueError):
        generate_csrf_token(_SESSION_TOKEN, b"short")

    with pytest.raises(ValueError):
        generate_csrf_token("", _SECRET)


def test_validate_csrf_token_accepts_correct_token():
    token = generate_csrf_token(_SESSION_TOKEN, _SECRET)

    assert validate_csrf_token(_SESSION_TOKEN, token, _SECRET) is True


def test_validate_csrf_token_rejects_incorrect_token():
    token_for_another_session = generate_csrf_token("another-session", _SECRET)

    assert validate_csrf_token(
        _SESSION_TOKEN,
        token_for_another_session,
        _SECRET,
    ) is False


@pytest.mark.parametrize(
    "token",
    [None, "", "malformed", "g" * 64, "A" * 64, "0" * 63],
)
def test_validate_csrf_token_rejects_missing_empty_or_malformed_token(token):
    assert validate_csrf_token(_SESSION_TOKEN, token, _SECRET) is False


def test_validate_csrf_token_rejects_empty_session():
    token = generate_csrf_token(_SESSION_TOKEN, _SECRET)

    assert validate_csrf_token("", token, _SECRET) is False


def test_validate_csrf_request_rejects_duplicate_token_headers():
    token = generate_csrf_token(_SESSION_TOKEN, _SECRET)

    headers = _headers(
        ("X-CSRF-Token", token),
        ("X-CSRF-Token", token),
    )

    assert not validate_csrf_request(
        headers,
        _SESSION_TOKEN,
        _SECRET,
    )


def test_parse_trusted_origins_normalizes_scheme_hostname_and_default_ports():
    origins = parse_trusted_origins(
        "HTTP://EXAMPLE.COM:80,HTTPS://EXAMPLE.COM:443"
    )

    assert origins == frozenset({"http://example.com", "https://example.com"})


def test_parse_trusted_origins_preserves_trailing_dot_in_hostname():
    origins = parse_trusted_origins(
        "https://example.com,https://example.com."
    )

    assert origins == frozenset(
        {"https://example.com", "https://example.com."}
    )


def test_parse_trusted_origins_normalizes_ip_addresses_and_idn():
    origins = parse_trusted_origins(
        "http://127.0.0.1,https://[2001:0db8::1],https://bücher.example"
    )

    assert origins == frozenset(
        {
            "http://127.0.0.1",
            "https://[2001:db8::1]",
            "https://xn--bcher-kva.example",
        }
    )


@pytest.mark.parametrize("configured_value", [None, "", " \t "])
def test_parse_trusted_origins_rejects_empty_configuration(configured_value):
    with pytest.raises(ValueError):
        parse_trusted_origins(configured_value)


@pytest.mark.parametrize(
    "configured_value",
    [
        ",https://example.com",
        "https://example.com,",
        "https://example.com,,https://other.example",
    ],
)
def test_parse_trusted_origins_rejects_empty_entries(configured_value):
    with pytest.raises(ValueError):
        parse_trusted_origins(configured_value)


@pytest.mark.parametrize(
    "configured_value",
    [
        "ftp://example.com",
        "https://*.example.com",
        "null",
        "https://user@example.com",
        "https://example.com/path",
        "https://example.com?query=1",
        "https://example.com#fragment",
        "https://example.com:invalid",
        "https://example.com:",
        "https://example.com:65536",
    ],
)
def test_parse_trusted_origins_rejects_invalid_origins(configured_value):
    with pytest.raises(ValueError):
        parse_trusted_origins(configured_value)


def test_validate_request_origin_accepts_trusted_origin():
    assert validate_request_origin(
        _headers(("Origin", "https://trusted.example")),
        _TRUSTED_ORIGINS,
    ) is True


def test_validate_request_origin_rejects_untrusted_and_null_origins():
    assert validate_request_origin(
        _headers(("Origin", "https://other.example")),
        _TRUSTED_ORIGINS,
    ) is False
    assert validate_request_origin(
        _headers(("Origin", "null")),
        _TRUSTED_ORIGINS,
    ) is False


@pytest.mark.parametrize("header_name", ["Origin", "Referer"])
def test_validate_request_origin_rejects_duplicate_headers(header_name):
    headers = _headers(
        (header_name, "https://trusted.example"),
        (header_name, "https://trusted.example"),
    )

    assert validate_request_origin(headers, _TRUSTED_ORIGINS) is False


@pytest.mark.parametrize(
    ("header_name", "value"),
    [
        ("Origin", "https://trusted.example,https://other.example"),
        ("Referer", "https://trusted.example/path,https://other.example"),
    ],
)
def test_validate_request_origin_rejects_comma_separated_values(
    header_name,
    value,
):
    assert validate_request_origin(
        _headers((header_name, value)),
        _TRUSTED_ORIGINS,
    ) is False


def test_validate_request_origin_uses_origin_instead_of_referer_when_present():
    headers = _headers(
        ("Origin", "https://trusted.example"),
        ("Referer", "https://other.example/path"),
    )

    assert validate_request_origin(headers, _TRUSTED_ORIGINS) is True


def test_validate_request_origin_uses_referer_only_when_origin_is_absent():
    headers = _headers(
        ("Referer", "https://trusted.example/path/to/page?query=value")
    )

    assert validate_request_origin(headers, _TRUSTED_ORIGINS) is True


def test_validate_request_origin_rejects_referer_with_fragment():
    headers = _headers(
        ("Referer", "https://trusted.example/path#fragment")
    )

    assert validate_request_origin(headers, _TRUSTED_ORIGINS) is False


def test_validate_request_origin_rejects_request_without_origin_or_referer():
    assert validate_request_origin(_headers(), _TRUSTED_ORIGINS) is False


def test_validate_request_origin_does_not_fall_back_from_invalid_origin():
    headers = _headers(
        ("Origin", "null"),
        ("Referer", "https://trusted.example/path"),
    )

    assert validate_request_origin(headers, _TRUSTED_ORIGINS) is False


def test_validate_request_origin_does_not_trust_host_header():
    trusted_origin_with_untrusted_host = _headers(
        ("Origin", "https://trusted.example"),
        ("Host", "other.example"),
    )
    untrusted_origin_with_trusted_host = _headers(
        ("Origin", "https://other.example"),
        ("Host", "trusted.example"),
    )

    assert validate_request_origin(
        trusted_origin_with_untrusted_host,
        _TRUSTED_ORIGINS,
    ) is True
    assert validate_request_origin(
        untrusted_origin_with_trusted_host,
        _TRUSTED_ORIGINS,
    ) is False


def test_origin_middleware_does_not_block_get_without_origin(middleware_client):
    response = middleware_client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


@pytest.mark.parametrize(
    ("method", "expected_status"),
    [("HEAD", 405), ("OPTIONS", 405), ("TRACE", 405)],
)
def test_origin_middleware_passes_safe_methods_to_route_processing(
    middleware_client,
    method,
    expected_status,
):
    response = middleware_client.request(method, "/health")

    assert response.status_code == expected_status


def test_origin_middleware_rejects_post_without_origin_or_referer(
    middleware_client,
):
    response = middleware_client.post("/auth/logout")

    assert response.status_code == 403


def test_origin_middleware_rejects_untrusted_origin(middleware_client):
    response = middleware_client.post(
        "/auth/logout",
        headers={"Origin": "https://attacker.example"},
    )

    assert response.status_code == 403


def test_origin_middleware_allows_trusted_origin_to_reach_route(
    middleware_client,
):
    response = middleware_client.post(
        "/auth/logout",
        headers={"Origin": "https://testserver"},
    )

    assert response.status_code == 204


def test_origin_middleware_does_not_trust_host_header(middleware_client):
    untrusted_origin = middleware_client.post(
        "/auth/logout",
        headers={
            "Origin": "https://attacker.example",
            "Host": "testserver",
        },
    )
    trusted_origin = middleware_client.post(
        "/auth/logout",
        headers={
            "Origin": "https://testserver",
            "Host": "attacker.example",
        },
    )

    assert untrusted_origin.status_code == 403
    assert trusted_origin.status_code == 204


@pytest.mark.parametrize(
    ("method", "path", "request_kwargs"),
    [
        (
            "PATCH",
            "/incidents/csrf-protected/status",
            {
                "json": {
                    "status": "ACKNOWLEDGED",
                    "expected_revision": 1,
                    "reason": "CSRF middleware test.",
                }
            },
        ),
        (
            "POST",
            "/datasets/analyze",
            {
                "data": {"dataset_id": "csrf-protected"},
                "files": {
                    "file": ("customers.csv", b"id,name\n1,Ana", "text/csv")
                },
                "headers": {"Idempotency-Key": "csrf-protected-analysis"},
            },
        ),
        (
            "PUT",
            "/datasets/csrf-protected/schema",
            {
                "json": {
                    "schema": {"id": "int64"},
                    "expected_version": 1,
                }
            },
        ),
    ],
    ids=["change-incident-status", "analyze-dataset", "approve-schema"],
)
@pytest.mark.parametrize(
    "csrf_token",
    [None, "invalid-csrf-token"],
    ids=["missing-token", "invalid-token"],
)
def test_business_routes_reject_missing_or_invalid_csrf(
    authenticated_business_client,
    method,
    path,
    request_kwargs,
    csrf_token,
):
    request_options = dict(request_kwargs)
    headers = {"Origin": "https://testserver"}
    headers.update(request_options.pop("headers", {}))
    if csrf_token is not None:
        headers["X-CSRF-Token"] = csrf_token

    response = authenticated_business_client.request(
        method,
        path,
        headers=headers,
        **request_options,
    )

    assert response.status_code == 403


def test_valid_csrf_token_reaches_business_route_processing(
    authenticated_business_client,
):
    csrf_token = _csrf_token(authenticated_business_client)

    response = authenticated_business_client.post(
        "/datasets/analyze",
        data={"dataset_id": "csrf-valid"},
        files={"file": ("customers.csv", b"id,name\n1,Ana", "text/csv")},
        headers={
            "Origin": "https://testserver",
            "Idempotency-Key": "csrf-valid-analysis",
            "X-CSRF-Token": csrf_token,
        },
    )

    assert response.status_code == 200
    assert response.json()["dataset_id"] == "csrf-valid"

@pytest.mark.parametrize(
    "configured_secret",
    [None, "", "   ", "short"],
)
def test_create_app_rejects_missing_or_invalid_csrf_secret(
    monkeypatch,
    configured_secret,
):
    if configured_secret is None:
        monkeypatch.delenv("VIGIA_CSRF_SECRET", raising=False)
    else:
        monkeypatch.setenv("VIGIA_CSRF_SECRET", configured_secret)

    with pytest.raises(ValueError, match="VIGIA_CSRF_SECRET"):
        create_app()


@pytest.mark.parametrize(
    "configured_origins",
    [None, "", "   "],
)
def test_create_app_rejects_missing_or_empty_trusted_origins(
    monkeypatch,
    configured_origins,
):
    monkeypatch.setenv(
        "VIGIA_CSRF_SECRET",
        _SECRET.decode("utf-8"),
    )

    if configured_origins is None:
        monkeypatch.delenv("VIGIA_TRUSTED_ORIGINS", raising=False)
    else:
        monkeypatch.setenv(
            "VIGIA_TRUSTED_ORIGINS",
            configured_origins,
        )

    with pytest.raises(ValueError):
        create_app()