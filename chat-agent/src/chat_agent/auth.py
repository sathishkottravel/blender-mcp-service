"""API key authentication for the chat agent endpoints.

Settings (environment or .env):
  API_KEYS              Comma-separated list of accepted keys, e.g. "key1,key2".
  API_KEY_AUTH_ENABLED  "true" (default) to require a key; "false" to disable
                        the check, for local development only.

Clients send the key in the X-API-Key header. When the check is enabled, the
Swagger UI (/docs) shows an "Authorize" button for entering it.
"""

import os
import secrets

from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Security, status
from fastapi.security import APIKeyHeader

load_dotenv()

API_KEY_HEADER = "X-API-Key"


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _parse_keys(raw: str | None) -> list[str]:
    return [key.strip() for key in (raw or "").split(",") if key.strip()]


API_KEY_AUTH_ENABLED = _env_flag("API_KEY_AUTH_ENABLED", default=True)
API_KEYS = _parse_keys(os.getenv("API_KEYS"))

# Fail closed: an enabled check with no keys would lock everyone out silently.
if API_KEY_AUTH_ENABLED and not API_KEYS:
    raise RuntimeError(
        "API key authentication is enabled but API_KEYS is empty. "
        "Set API_KEYS=key1,key2 in .env, or set API_KEY_AUTH_ENABLED=false "
        "for local development."
    )

api_key_header = APIKeyHeader(
    name=API_KEY_HEADER,
    scheme_name="ApiKeyAuth",
    description="One of the keys configured in API_KEYS.",
    auto_error=False,
)


def is_valid_key(candidate: str) -> bool:
    """Compare against every key in constant time."""
    matches = [
        secrets.compare_digest(candidate.encode(), key.encode())
        for key in API_KEYS
    ]
    return any(matches)


async def require_api_key(
    api_key: str | None = Security(api_key_header),
) -> None:
    if not api_key or not is_valid_key(api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Missing or invalid API key in the {API_KEY_HEADER} header.",
            headers={"WWW-Authenticate": API_KEY_HEADER},
        )


# Route dependencies for protected endpoints. Empty when the check is disabled,
# so the security scheme (and the Swagger "Authorize" button) disappears too.
protected = [Depends(require_api_key)] if API_KEY_AUTH_ENABLED else []
