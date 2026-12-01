"""One-time local sign-in page that saves credentials to the OS keychain.

The page listens on 127.0.0.1 with a random port and an unguessable path, so the password
goes straight from the browser to this process and never through the MCP client or the model.
"""

from __future__ import annotations

import asyncio
import html
import logging
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from .client import Credentials, ManageBacClient, normalize_base_url
from .credentials import load_stored_account, save_credentials
from .errors import ManageBacError

log = logging.getLogger(__name__)

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ManageBac MCP sign-in</title>
<style>
:root{{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--fg:#1d2433;--muted:#5b6475;--accent:#1f6feb;--err:#c62828;--ok:#1b7f3b}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0f1218;--card:#181c24;--fg:#e6e9ef;--muted:#9aa3b2;--accent:#4c8dff}}}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--fg);display:grid;place-items:center;min-height:100vh;padding:16px}}
main{{background:var(--card);max-width:420px;width:100%;padding:28px;border-radius:14px;box-shadow:0 4px 24px rgba(0,0,0,.08)}}
h1{{font-size:20px;margin:0 0 4px}}p{{color:var(--muted);margin:0 0 18px}}label{{display:block;font-weight:600;margin:14px 0 6px}}
input{{width:100%;padding:10px 12px;border:1px solid #8884;border-radius:8px;background:transparent;color:inherit;font:inherit}}
button{{margin-top:20px;width:100%;padding:11px;border:0;border-radius:8px;background:var(--accent);color:#fff;font-weight:600;font:inherit;cursor:pointer}}
.err{{color:var(--err);margin-top:14px}}.ok{{color:var(--ok)}}small{{display:block;color:var(--muted);margin-top:6px}}
</style></head><body><main>{body}</main></body></html>"""

FORM = """<h1>Connect ManageBac</h1>
<p>Your password is checked with ManageBac and saved in your system keychain. It is never sent to the AI assistant.</p>
<form method="post" autocomplete="on">
<label for="url">School ManageBac address</label>
<input id="url" name="url" placeholder="yourschool.managebac.com" value="{url}" required>
<small>The address you use to sign in, for example <code>yourschool.managebac.com</code>.</small>
<label for="email">Email</label><input id="email" name="email" type="email" value="{email}" required autocomplete="username">
<label for="password">Password</label><input id="password" name="password" type="password" required autocomplete="current-password">
<button type="submit">Sign in and save</button>{error}
</form>"""

DONE = """<h1 class="ok">Connected</h1><p>Signed in as <b>{email}</b>. Your credentials are saved in the system keychain.
You can close this tab and return to your assistant.</p>"""


class SetupSession:
    """Runs the sign-in page in a background thread until it succeeds or times out."""

    def __init__(self, *, timeout: float = 900.0) -> None:
        self.token = secrets.token_urlsafe(24)
        self.done = threading.Event()
        self.saved: Credentials | None = None
        self._deadline = time.monotonic() + timeout
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self._thread = threading.Thread(target=self._serve, name="managebac-setup", daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/setup/{self.token}"

    def start(self) -> SetupSession:
        self._thread.start()
        return self

    def stop(self) -> None:
        self.done.set()

    @property
    def active(self) -> bool:
        return self._thread.is_alive()

    def _serve(self) -> None:
        self._server.timeout = 1.0
        while not self.done.is_set() and time.monotonic() < self._deadline:
            self._server.handle_request()
        self._server.server_close()

    def _handler_class(self):
        session = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                log.debug("setup page: " + args[0], *args[1:])

            def _send(self, status: int, body: str) -> None:
                data = PAGE.format(body=body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'"
                )
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self) -> bool:
                host = (self.headers.get("Host") or "").split(":")[0]
                return self.path.split("?")[0] == f"/setup/{session.token}" and host in ("127.0.0.1", "localhost")

            def do_GET(self) -> None:  # noqa: N802
                if not self._authorized():
                    self._send(404, "<h1>Not found</h1>")
                    return
                if session.saved:
                    self._send(200, DONE.format(email=html.escape(session.saved.email)))
                    return
                stored = load_stored_account()
                self._send(
                    200,
                    FORM.format(
                        url=html.escape(stored.base_url.removeprefix("https://") if stored else ""),
                        email=html.escape(stored.email if stored else ""),
                        error="",
                    ),
                )

            def do_POST(self) -> None:  # noqa: N802
                if not self._authorized():
                    self._send(404, "<h1>Not found</h1>")
                    return
                try:
                    length = max(0, min(int(self.headers.get("Content-Length") or 0), 16_384))
                except ValueError:
                    length = 0
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8", "replace")).items()}
                url, email, password = form.get("url", ""), form.get("email", "").strip(), form.get("password", "")
                try:
                    creds = Credentials(normalize_base_url(url), email, password)
                    asyncio.run(_verify(creds))
                    save_credentials(creds)
                except (ManageBacError, ValueError) as exc:
                    self._send(
                        400,
                        FORM.format(
                            url=html.escape(url),
                            email=html.escape(email),
                            error=f'<p class="err">{html.escape(str(exc))}</p>',
                        ),
                    )
                    return
                session.saved = creds
                self._send(200, DONE.format(email=html.escape(email)))
                session.done.set()

        return Handler


async def _verify(creds: Credentials) -> None:
    async with ManageBacClient(creds) as client:
        await client.login()
