import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Off only for local http development; browsers drop Secure cookies on plain http.
    cookie_secure: bool = True
    session_days: int = 30
    # None means anyone signed in may start live AI runs (local use). The hosted demo sets a list.
    live_run_emails: frozenset[str] | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        live = os.environ.get("LIVE_RUN_EMAILS")
        return cls(
            database_url=os.environ["DATABASE_URL"],
            cookie_secure=os.environ.get("COOKIE_SECURE", "1") != "0",
            live_run_emails=frozenset(e.strip().lower() for e in live.split(",") if e.strip())
            if live is not None
            else None,
        )
