"""Keyset paging, newest first. The time alone isn't unique; the id breaks ties so no row is skipped."""

import binascii
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime

from triage.errors import ApiError


def write_cursor(at: datetime, id) -> str:
    return urlsafe_b64encode(f"{at.isoformat()} {id}".encode()).decode()


def read_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        at, id = urlsafe_b64decode(cursor).decode().split(" ")
        return datetime.fromisoformat(at), id
    except (binascii.Error, ValueError) as e:
        raise ApiError(400, "invalid_request", "The cursor is not valid") from e
