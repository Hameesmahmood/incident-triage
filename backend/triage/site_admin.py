"""Who runs the whole site. The app itself can't change this, so nobody can gain it by getting into the app.

    DATABASE_URL=... python -m triage.site_admin grant|revoke|reset someone@example.com

"reset" prints a link that sets a new password, for when a site admin has forgotten theirs.
"""

import asyncio
import os
import sys
from datetime import UTC

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from triage.auth import RESET_HOURS, log_as_site, new_reset_link
from triage.db import migrate


async def run(conn: AsyncConnection, what: str, email: str, app_url: str = "") -> None:
    user = await (
        await conn.execute(
            "SELECT id, email, created_at FROM users WHERE email = lower(%s) AND NOT is_visitor FOR UPDATE",
            [email],
        )
    ).fetchone()
    if user is None:
        raise SystemExit("There is no such account. Create it in the app first.")
    if what == "reset":
        link = await new_reset_link(conn, user["id"])
        action, said = "user.reset_link", f"Open this within {RESET_HOURS} hours. It works once:\n"
        said += f"{app_url}/reset#{link['token']}"
    else:
        await conn.execute("UPDATE users SET is_site_admin = %s WHERE id = %s", [what == "grant", user["id"]])
        action = "admin.granted" if what == "grant" else "admin.revoked"
        # Addresses aren't verified, so anyone could have signed up with this one first.
        made = user["created_at"].astimezone(UTC)
        said = f"{user['email']} {'is now' if what == 'grant' else 'is no longer'} a site admin"
        said += f" (account made {made:%-d %b %Y, %H:%M} UTC)"
    await log_as_site(conn, "Command line", action, user["email"])
    print(said)


async def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("grant", "revoke", "reset"):
        raise SystemExit(__doc__)
    url = os.environ["DATABASE_URL"]
    await migrate(url)
    app_url = (os.environ.get("APP_URL") or "http://localhost:5173").rstrip("/")
    async with await AsyncConnection.connect(url, row_factory=dict_row) as conn:
        await run(conn, sys.argv[1], sys.argv[2], app_url)


if __name__ == "__main__":
    asyncio.run(main())
