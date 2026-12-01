"""Async HTTP session for the ManageBac web app."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from . import __version__
from .errors import AccessDeniedError, AuthenticationError, CredentialsRejected, NotFoundError, UpstreamError

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    f"(KHTML, like Gecko) Chrome/131.0 Safari/537.36 managebac-mcp/{__version__}"
)


@dataclass(frozen=True)
class Credentials:
    base_url: str
    email: str
    password: str

    def __repr__(self) -> str:
        return f"Credentials(base_url={self.base_url!r}, email={self.email!r}, password='***')"


def normalize_base_url(value: str) -> str:
    """Accept `school`, `school.managebac.com` or a full URL and return `https://host`."""
    value = value.strip().rstrip("/")
    if not value:
        raise ValueError("ManageBac school URL is empty")
    if "://" not in value:
        value = value if "." in value else f"{value}.managebac.com"
        value = f"https://{value}"
    parsed = urlparse(value)
    host = parsed.hostname or ""
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host):
        raise ValueError(f"Invalid ManageBac address: {value!r}")
    return f"https://{host}"


def _is_login_url(url: httpx.URL | str) -> bool:
    path = urlparse(str(url)).path
    return path.startswith("/login") or path.startswith("/sessions")


class ManageBacClient:
    """Cookie-based session that signs in lazily and re-authenticates when the session expires."""

    def __init__(
        self,
        credentials: Credentials,
        *,
        timeout: float = 30.0,
        max_concurrency: int = 4,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.credentials = credentials
        self.base_url = credentials.base_url
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
            transport=transport,
        )
        self._login_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._authenticated = False
        self.role: str | None = None

    async def __aenter__(self) -> ManageBacClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    @property
    def authenticated(self) -> bool:
        return self._authenticated

    async def login(self) -> None:
        async with self._login_lock:
            await self._login_unlocked()

    async def _login_unlocked(self) -> None:
        try:
            await self._do_login()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"Could not reach {self.base_url}: {type(exc).__name__}") from exc

    async def _do_login(self) -> None:
        self._http.cookies.clear()
        page = await self._http.get("/login")
        if page.status_code >= 400:
            raise UpstreamError(f"ManageBac login page returned HTTP {page.status_code}")
        soup = BeautifulSoup(page.text, "html.parser")
        form = soup.select_one("form[action$='/sessions']")
        token_el = (form or soup).select_one("input[name=authenticity_token]")
        if form is None or token_el is None:
            raise AuthenticationError(
                "This school's login page has no email/password form. "
                "It probably uses single sign-on, which is not supported yet."
            )
        data = {
            "authenticity_token": token_el.get("value", ""),
            "login": self.credentials.email,
            "password": self.credentials.password,
            "remember_me": "1",
            "commit": "Sign in",
        }
        resp = await self._http.post(
            "/sessions",
            data=data,
            headers={"Referer": urljoin(self.base_url, "/login"), "Origin": self.base_url},
        )
        if _is_login_url(resp.url) or 'name="password"' in resp.text:
            raise CredentialsRejected("ManageBac rejected the email or password.")
        path = urlparse(str(resp.url)).path
        self.role = path.strip("/").split("/")[0] or None
        self._authenticated = True
        log.debug("Signed in to %s as %s", self.base_url, self.role)

    async def _ensure_login(self) -> None:
        if not self._authenticated:
            async with self._login_lock:
                if not self._authenticated:
                    await self._login_unlocked()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        _retry: bool = True,
    ) -> httpx.Response:
        await self._ensure_login()
        async with self._semaphore:
            try:
                resp = await self._http.request(method, path, params=params, headers=headers)
            except httpx.TimeoutException as exc:
                raise UpstreamError(f"ManageBac timed out on {path}") from exc
            except httpx.HTTPError as exc:
                raise UpstreamError(f"Network error talking to ManageBac: {exc}") from exc

        if resp.status_code == 401 or _is_login_url(resp.url):
            self._authenticated = False
            if _retry:
                return await self.request(method, path, params=params, headers=headers, _retry=False)
            raise AuthenticationError("ManageBac session expired and re-login failed.")
        if resp.status_code == 404:
            raise NotFoundError(f"Not found: {path}")
        if resp.status_code == 403:
            raise AccessDeniedError(f"Access denied: {path}")
        if resp.status_code >= 400:
            raise UpstreamError(f"ManageBac returned HTTP {resp.status_code} for {path}")
        return resp

    async def send_form(
        self,
        method: str,
        path: str,
        data: list[tuple[str, str]],
        *,
        token: str | None,
        referer: str,
        files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
        xhr: bool = True,
    ) -> httpx.Response:
        """Submit a Rails form once. Never retried or redirected, so a change is sent at most one time."""
        await self._ensure_login()
        method = method.upper()
        body = list(data)
        if method not in ("GET", "POST"):
            body = [("_method", method.lower()), *body]
        if token:
            body = [("authenticity_token", token), *body]
        headers = {"Referer": urljoin(self.base_url, referer), "Origin": self.base_url}
        if xhr:
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Accept"] = "text/javascript, application/javascript, text/html, */*; q=0.01"
        if token:
            headers["X-CSRF-Token"] = token
        grouped: dict[str, list[str]] = {}
        for key, value in body:
            grouped.setdefault(key, []).append(value)
        async with self._semaphore:
            try:
                resp = await self._http.request(
                    "POST", path, data=grouped, files=files or None, headers=headers, follow_redirects=False
                )
            except httpx.TimeoutException as exc:
                raise UpstreamError(
                    f"ManageBac timed out on {path}; the change may or may not have been saved. Check before retrying."
                ) from exc
            except httpx.HTTPError as exc:
                raise UpstreamError(f"Network error talking to ManageBac: {exc}") from exc
        location = resp.headers.get("location") or ""
        if resp.status_code == 401 or (resp.status_code in (301, 302, 303) and _is_login_url(location)):
            self._authenticated = False
            raise AuthenticationError("ManageBac session expired; nothing was changed. Try again.")
        if resp.status_code == 404:
            raise NotFoundError(f"Not found: {path}")
        if resp.status_code == 403:
            raise AccessDeniedError(f"ManageBac did not allow this change: {path}")
        return resp

    async def get_page(self, path: str) -> tuple[BeautifulSoup, str]:
        """Fetch a page and return (soup, final path) for building a form submission."""
        resp = await self.request("GET", path, headers={"Accept": "text/html"})
        return BeautifulSoup(resp.text, "html.parser"), urlparse(str(resp.url)).path

    async def get_html(self, path: str, params: dict[str, Any] | None = None) -> str:
        resp = await self.request("GET", path, params=params, headers={"Accept": "text/html"})
        return resp.text

    async def get_soup(self, path: str, params: dict[str, Any] | None = None) -> BeautifulSoup:
        return BeautifulSoup(await self.get_html(path, params), "html.parser")

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = await self.request(
            "GET",
            path,
            params=params,
            headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
        )
        try:
            return resp.json()
        except ValueError as exc:
            raise UpstreamError(f"Expected JSON from {path}") from exc

    async def get_bytes(self, path: str, *, max_bytes: int) -> tuple[bytes, httpx.Headers, str]:
        """Download a file, refusing anything larger than `max_bytes`. Returns (data, headers, final_url)."""
        await self._ensure_login()
        async with self._semaphore, self._http.stream("GET", path) as resp:
            if _is_login_url(resp.url):
                self._authenticated = False
                raise AuthenticationError("ManageBac session expired; retry the request.")
            if resp.status_code == 404:
                raise NotFoundError(f"Not found: {path}")
            if resp.status_code >= 400:
                raise UpstreamError(f"ManageBac returned HTTP {resp.status_code} for {path}")
            declared = int(resp.headers.get("content-length") or 0)
            if declared > max_bytes:
                raise UpstreamError(f"File is {declared} bytes, over the {max_bytes} byte limit")
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise UpstreamError(f"File is over the {max_bytes} byte limit")
                chunks.append(chunk)
            return b"".join(chunks), resp.headers, str(resp.url)
