"""Cryptographic helpers for session-bound CSRF tokens."""

import hashlib
import hmac
import ipaddress
import re
from collections.abc import Collection
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request, status
from starlette.datastructures import Headers

from app.auth.dependencies import SESSION_COOKIE_NAME, get_current_principal
from app.auth.models import Principal


_CSRF_MESSAGE_PREFIX = b"vigia:csrf:v1:"
_MIN_SECRET_BYTES = 32
_DNS_LABEL_PATTERN = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\Z")
_CSRF_TOKEN_ERROR = "CSRF token is missing or invalid."


def _normalize_url_origin(value: str, *, allow_url_components: bool = False) -> str:
    """Parse an HTTP URL and return its normalized origin."""
    if (
        not isinstance(value, str)
        or not value
        or "," in value
        or any(
            character.isspace()
            or ord(character) < 0x20
            or ord(character) == 0x7F
            for character in value
        )
    ):
        raise ValueError("Origin must be a non-empty URL without whitespace.")

    try:
        parsed = urlsplit(value)
    except (UnicodeError, ValueError) as exc:
        raise ValueError("Origin URL is malformed.") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Origin must use HTTP or HTTPS and include a hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Origin must not include user information.")
    if "@" in parsed.netloc or "*" in parsed.netloc:
        raise ValueError("Origin must not include user information or wildcards.")
    if not allow_url_components and (
        parsed.path or parsed.query or parsed.fragment or "?" in value or "#" in value
    ):
        raise ValueError("Origin must not include a path, query, or fragment.")
    if allow_url_components and ("#" in value or parsed.fragment):
        raise ValueError("Referer must not include a fragment.")

    authority = parsed.netloc
    if authority.startswith("["):
        closing_bracket = authority.find("]")
        if closing_bracket == -1:
            raise ValueError("Origin hostname is malformed.")
        port_suffix = authority[closing_bracket + 1 :]
        if port_suffix and not port_suffix.startswith(":"):
            raise ValueError("Origin port is malformed.")
        port_text = port_suffix[1:] if port_suffix else None
    else:
        if authority.count(":") > 1:
            raise ValueError("IPv6 hostnames must be enclosed in brackets.")
        port_text = authority.rsplit(":", 1)[1] if ":" in authority else None

    if port_text is not None and (
        not port_text.isascii() or not port_text.isdigit()
    ):
        raise ValueError("Origin port must be a valid number.")
    if port_text == "":
        raise ValueError("Origin port must not be empty.")

    try:
        port = int(port_text) if port_text is not None else (
            443 if scheme == "https" else 80
        )
    except ValueError as exc:
        raise ValueError("Origin port is malformed.") from exc
    if not 0 <= port <= 65535:
        raise ValueError("Origin port is outside the valid range.")

    hostname = parsed.hostname
    if not hostname or "%" in hostname:
        raise ValueError("Origin must include a valid hostname.")

    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            normalized_hostname = hostname.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("Origin hostname is malformed.") from exc
        labels = normalized_hostname.split(".")
        if normalized_hostname.endswith("."):
            labels.pop()
        if (
            not normalized_hostname
            or len(normalized_hostname) > 253
            or any(
                len(label) > 63 or not _DNS_LABEL_PATTERN.fullmatch(label)
                for label in labels
            )
        ):
            raise ValueError("Origin hostname is malformed.")
        rendered_hostname = normalized_hostname
    else:
        rendered_hostname = (
            f"[{address.compressed}]" if address.version == 6 else address.compressed
        )

    default_port = 443 if scheme == "https" else 80
    normalized_origin = f"{scheme}://{rendered_hostname}"
    if port != default_port:
        normalized_origin += f":{port}"
    return normalized_origin


def parse_trusted_origins(configured_value: str | None) -> frozenset[str]:
    """Parse and normalize the comma-separated trusted-origin configuration."""
    if not isinstance(configured_value, str) or not configured_value.strip():
        raise ValueError("VIGIA_TRUSTED_ORIGINS must contain at least one origin.")

    configured_origins = configured_value.split(",")
    if any(not origin.strip() for origin in configured_origins):
        raise ValueError("VIGIA_TRUSTED_ORIGINS contains an empty origin.")

    try:
        trusted_origins = frozenset(
            _normalize_url_origin(origin.strip())
            for origin in configured_origins
        )
    except ValueError as exc:
        raise ValueError(
            "VIGIA_TRUSTED_ORIGINS contains an invalid HTTP or HTTPS origin."
        ) from exc

    if not trusted_origins:
        raise ValueError("VIGIA_TRUSTED_ORIGINS must contain at least one origin.")
    return trusted_origins


def validate_request_origin(
    headers: Headers,
    trusted_origins: Collection[str],
) -> bool:
    """Return whether exactly one Origin or Referer matches the trusted list."""
    origin_values = headers.getlist("origin")
    referer_values = headers.getlist("referer")
    if len(origin_values) > 1 or len(referer_values) > 1:
        return False

    if origin_values:
        value = origin_values[0]
        allow_url_components = False
    elif referer_values:
        value = referer_values[0]
        allow_url_components = True
    else:
        return False

    try:
        request_origin = _normalize_url_origin(
            value,
            allow_url_components=allow_url_components,
        )
    except ValueError:
        return False
    return request_origin in trusted_origins


def generate_csrf_token(session_token: str, secret: bytes) -> str:
    """Generate a hexadecimal CSRF token bound to one session token."""
    if not isinstance(session_token, str) or not session_token:
        raise ValueError("session_token must be a non-empty string.")
    if not isinstance(secret, bytes) or len(secret) < _MIN_SECRET_BYTES:
        raise ValueError("secret must contain at least 32 bytes.")

    message = _CSRF_MESSAGE_PREFIX + session_token.encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def validate_csrf_token(
    session_token: str | None,
    csrf_token: str | None,
    secret: bytes,
) -> bool:
    """Validate a CSRF token using a constant-time comparison."""
    if not isinstance(session_token, str) or not session_token:
        return False
    if not isinstance(csrf_token, str) or not csrf_token:
        return False
    if len(csrf_token) != 64 or any(
        character not in "0123456789abcdef" for character in csrf_token
    ):
        return False

    expected_token = generate_csrf_token(session_token, secret)
    return hmac.compare_digest(
        expected_token.encode("ascii"),
        csrf_token.encode("ascii"),
    )


def validate_csrf_request(
    headers: Headers,
    session_token: str | None,
    secret: bytes,
) -> bool:
    """Validate exactly one session-bound CSRF token header."""
    csrf_tokens = headers.getlist("x-csrf-token")
    return len(csrf_tokens) == 1 and validate_csrf_token(
        session_token,
        csrf_tokens[0],
        secret,
    )


def require_csrf_token(
    request: Request,
    _principal: Annotated[Principal, Depends(get_current_principal)],
) -> None:
    """Require a valid CSRF token for an authenticated session."""
    session_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not validate_csrf_request(
        request.headers,
        session_token,
        request.app.state.csrf_secret,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_CSRF_TOKEN_ERROR,
        )


__all__ = [
    "generate_csrf_token",
    "parse_trusted_origins",
    "require_csrf_token",
    "validate_csrf_token",
    "validate_csrf_request",
    "validate_request_origin",
]
