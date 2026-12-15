"""Audit tokens as django_app mints them, for calling the routes over HTTP."""

from datetime import datetime, timedelta, timezone

import jwt
from src.shared.audit.token import AUDIT_TOKEN_ISSUER, AUDIT_TOKEN_ORG_CREATED_AT_CLAIM

# 2020-01-01T00:00:00Z: earlier than every event the tests store, except in the tests
# about events older than the organization.
ORG_CREATED_AT = 1577836800.0

DEFAULT_CLAIMS = {
    "user_id": 42,
    "org_id": 7,
    AUDIT_TOKEN_ORG_CREATED_AT_CLAIM: ORG_CREATED_AT,
    "retention_days": 0,
    "AUDIT": ["read", "export"],
}


def make_token(**overrides) -> str:
    """A token as django_app mints it; an override of None drops that claim."""
    from app.core import settings

    now = datetime.now(timezone.utc)
    claims = {
        "iss": AUDIT_TOKEN_ISSUER,
        "iat": now,
        "exp": now + timedelta(seconds=300),
        **DEFAULT_CLAIMS,
        **overrides,
    }
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, settings.AUDIT_JWT_SECRET, algorithm="HS256")


def auth(**overrides) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(**overrides)}"}
