"""Starts Docket inside Pyodide. boot.js runs this, then calls `handle` and `sample`."""

import os

os.environ.setdefault("DOCKET_DATA", "/tmp/docket")

import anyio.to_thread
import httpx


async def run_sync(func, *args, **_):
    """A browser tab can't start threads, so run the handler here."""
    # shortcut: handlers run one at a time and hold up the page, move Python to a web worker if one gets slow
    return func(*args)


anyio.to_thread.run_sync = run_sync

from docket import ai, db, demo  # noqa: E402
from docket.app import app  # noqa: E402

with db.connect() as conn:
    demo.load(conn)

# Like a real server, answer 500 when a handler fails.
client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://docket")


async def handle(method, path, content_type, body):
    headers = {"content-type": content_type} if content_type else {}
    r = await client.request(method, path, headers=headers, content=body.to_bytes())
    return r.status_code, list(r.headers.items()), r.content


def sample():
    """The invoice demo mode returns for any photo. boot.js draws its picture from this, so the two always match."""
    return ai.read_invoice([]).model_dump_json()
