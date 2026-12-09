"""Shared environment configuration for tests importing the FastAPI app."""

import os


os.environ["VIGIA_CSRF_SECRET"] = (
    "vigia-tests-only-csrf-secret-32-bytes-minimum"
)
os.environ["VIGIA_TRUSTED_ORIGINS"] = (
    "https://testserver,http://testserver,"
    "https://first,https://second,https://test"
)
