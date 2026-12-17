"""Vercel entrypoint: Vercel looks for a module-level `app` here. Locally use `make api`."""

from jobradar.api.app import create_app

app = create_app()
