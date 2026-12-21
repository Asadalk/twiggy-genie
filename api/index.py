"""Vercel entrypoint: expose the ASGI app. vercel.json rewrites every path here."""
from twiggy.main import app  # noqa: F401
