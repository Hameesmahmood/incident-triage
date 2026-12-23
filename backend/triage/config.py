import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Off only for local http development; browsers drop Secure cookies on plain http.
    cookie_secure: bool = True
    session_days: int = 30
    # None means anyone signed in may start live AI runs (local use). The hosted demo sets a list.
    live_run_emails: frozenset[str] | None = None
    # Without a key everything works except the investigations themselves.
    anthropic_api_key: str | None = field(default=None, repr=False)
    agent_model: str = "claude-sonnet-5-6"
    # For hosts that give one process: the worker's loops run inside the api.
    worker_in_api: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        live = os.environ.get("LIVE_RUN_EMAILS")
        return cls(
            database_url=os.environ["DATABASE_URL"],
            cookie_secure=os.environ.get("COOKIE_SECURE", "1") != "0",
            live_run_emails=frozenset(e.strip().lower() for e in live.split(",") if e.strip())
            if live is not None
            else None,
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
            agent_model=os.environ.get("AGENT_MODEL") or cls.agent_model,
            worker_in_api=os.environ.get("RUN_WORKER_IN_API") == "1",
        )
