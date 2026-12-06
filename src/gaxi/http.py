"""Shared HTTP status vocabulary, request headers, and small parsing helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gaxi.capability import Capability
    from gaxi.credentials import Credential

FIRST_SUCCESS = 200
FIRST_REDIRECT = 300
FIRST_FAILURE = 400
NOT_MODIFIED = 304


def request_headers(cap: Capability, credential: Credential | None) -> dict[str, str]:
    """The headers an advertised request sends: its media type and the bound credential."""
    headers = {"Accept": ", ".join(cap.produces) or "application/json"}
    if credential:
        headers.update(credential.headers())
    return headers


def parse_int(value: str | None) -> int | None:
    """Parse an integer assignment, or None when absent or invalid."""
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
