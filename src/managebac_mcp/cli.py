"""Command line entry point: `managebac-mcp [serve|login|logout|status]`."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import sys

from . import __version__
from .client import Credentials, ManageBacClient, normalize_base_url
from .credentials import (
    delete_credentials,
    keyring_available,
    load_stored_account,
    resolve_credentials,
    save_credentials,
)
from .errors import ManageBacError


def _login(args: argparse.Namespace) -> int:
    if not keyring_available():
        print(
            "No system keychain is available. On Linux install and unlock a Secret Service provider "
            "(GNOME Keyring or KWallet), or use the MANAGEBAC_URL / MANAGEBAC_EMAIL / MANAGEBAC_PASSWORD "
            "environment variables instead.",
            file=sys.stderr,
        )
        return 1
    stored = load_stored_account()
    default_url = stored.base_url.removeprefix("https://") if stored else ""
    url = (
        args.url
        or input(f"School ManageBac address [{default_url or 'yourschool.managebac.com'}]: ").strip()
        or default_url
    )
    email = (
        args.email or input(f"Email [{stored.email if stored else ''}]: ").strip() or (stored.email if stored else "")
    )
    if not url or not email:
        print("School address and email are required.", file=sys.stderr)
        return 1
    password = getpass.getpass("Password (hidden): ")
    try:
        creds = Credentials(normalize_base_url(url), email, password)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    async def verify() -> str | None:
        async with ManageBacClient(creds) as c:
            await c.login()
            return c.role

    print("Signing in to verify...")
    try:
        role = asyncio.run(verify())
    except ManageBacError as exc:
        print(f"Sign-in failed: {exc}", file=sys.stderr)
        return 1
    save_credentials(creds)
    print(f"Saved to the system keychain. Signed in to {creds.base_url} as {role or 'user'}.")
    return 0


def _logout(_: argparse.Namespace) -> int:
    print("Removed saved credentials." if delete_credentials() else "No saved credentials found.")
    return 0


def _status(_: argparse.Namespace) -> int:
    try:
        creds, source = resolve_credentials()
    except ManageBacError as exc:
        print(str(exc))
        return 1

    async def check() -> dict:
        async with ManageBacClient(creds) as c:
            await c.login()
            return {"school_url": creds.base_url, "account": creds.email, "role": c.role, "credentials_source": source}

    try:
        print(json.dumps(asyncio.run(check()), indent=2))
    except ManageBacError as exc:
        print(f"Sign-in failed: {exc}", file=sys.stderr)
        return 1
    return 0


def _serve(args: argparse.Namespace) -> int:
    from .server import main_stdio

    main_stdio(allow_writes=getattr(args, "allow_writes", False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="managebac-mcp", description="MCP server for ManageBac")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging to stderr")
    parser.add_argument(
        "--allow-writes",
        action="store_true",
        help="enable tools that change data on ManageBac (each change still needs a preview and confirmation)",
    )
    sub = parser.add_subparsers(dest="command")
    p_serve = sub.add_parser("serve", help="run the MCP server over stdio (default)")
    p_serve.add_argument("--allow-writes", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    p_login = sub.add_parser("login", help="save ManageBac credentials to the system keychain")
    p_login.add_argument("--url", help="school ManageBac address, e.g. yourschool.managebac.com")
    p_login.add_argument("--email", help="ManageBac login email")
    sub.add_parser("logout", help="remove saved credentials")
    sub.add_parser("status", help="check that saved credentials can sign in")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )
    handler = {"login": _login, "logout": _logout, "status": _status}.get(args.command or "serve", _serve)
    try:
        return handler(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
