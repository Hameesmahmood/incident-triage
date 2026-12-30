"""The app as a plain variable, for hosts that can't call create_app (Vercel)."""

from triage.app import create_app

app = create_app()
