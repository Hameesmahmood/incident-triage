import os
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class Settings:
    database_url: str
    # Off only for local http development; browsers drop Secure cookies on plain http.
    cookie_secure: bool = True
    session_days: int = 30
    # Who may start live AI runs. None means anyone signed in, which only a local app falls back to.
    live_run_emails: frozenset[str] | None = None
    # Without a key everything works except the investigations themselves.
    anthropic_api_key: str | None = field(default=None, repr=False)
    agent_model: str = "claude-sonnet-5-6"
    # The most to spend on AI in a day (UTC) in all workspaces together, on top of each one's own limit.
    ai_daily_cap_usd: Decimal | None = None
    # For hosts that give one process: the worker's loops run inside the api.
    worker_in_api: bool = False
    # Where the sample shop's control service is, for the Lab. Without them there is no Lab.
    control_url: str | None = None
    control_token: str | None = field(default=None, repr=False)
    # Tells which workspace the shop reports to.
    shop_ingest_token: str | None = field(default=None, repr=False)
    # Where people open the app, for the links in alerts.
    app_url: str = "http://localhost:5173"
    # How many proxies of our own a request from the web app passes, each adding to X-Forwarded-For.
    proxy_hops: int = 0
    # What the web host adds as X-Edge-Secret. A request without it went past that host, straight to us.
    edge_secret: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        cookie_secure = os.environ.get("COOKIE_SECURE", "1") != "0"
        # A public host where nobody set the list must not let strangers spend the key.
        live = os.environ.get("LIVE_RUN_EMAILS", "" if cookie_secure else None)
        return cls(
            database_url=os.environ["DATABASE_URL"],
            cookie_secure=cookie_secure,
            live_run_emails=frozenset(e.strip().lower() for e in live.split(",") if e.strip())
            if live is not None
            else None,
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
            agent_model=os.environ.get("AGENT_MODEL") or cls.agent_model,
            ai_daily_cap_usd=Decimal(cap) if (cap := os.environ.get("AI_DAILY_CAP_USD")) else None,
            control_url=os.environ.get("CONTROL_URL") or None,
            control_token=os.environ.get("CONTROL_TOKEN") or None,
            shop_ingest_token=os.environ.get("SHOP_INGEST_TOKEN") or None,
            worker_in_api=os.environ.get("RUN_WORKER_IN_API") == "1",
            app_url=(os.environ.get("APP_URL") or cls.app_url).rstrip("/"),
            proxy_hops=int(os.environ.get("PROXY_HOPS") or 0),
            edge_secret=os.environ.get("EDGE_SECRET") or None,
        )
