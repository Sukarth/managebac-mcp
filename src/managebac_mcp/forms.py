"""Helpers for reading Rails forms and interpreting ManageBac's write responses."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup, Tag

from .parsing.util import clean

Fields = list[tuple[str, str]]

_SKIP_TYPES = {"file", "submit", "button", "image", "reset"}


def find_form(soup: BeautifulSoup, action_contains: str) -> Tag | None:
    for form in soup.find_all("form"):
        action = form.get("action") or ""
        if action_contains in action and (form.get("method") or "get").lower() == "post":
            return form
    return None


def form_defaults(form: Tag) -> Fields:
    """The name/value pairs a browser would submit for the form as rendered."""
    out: Fields = []
    for el in form.find_all(["input", "select", "textarea"]):
        name = el.get("name")
        if not name or el.has_attr("disabled"):
            continue
        if el.name == "textarea":
            out.append((name, el.get_text().lstrip("\n")))
        elif el.name == "select":
            options = el.find_all("option")
            chosen = [o for o in options if o.has_attr("selected")] or options[:1]
            for o in chosen:
                out.append((name, o.get("value", o.get_text(strip=True))))
        else:
            kind = (el.get("type") or "text").lower()
            if kind in _SKIP_TYPES:
                continue
            if kind in ("checkbox", "radio") and not el.has_attr("checked"):
                continue
            out.append((name, el.get("value", "on" if kind in ("checkbox", "radio") else "")))
    return out


def set_field(fields: Fields, name: str, value: str | list[str] | None) -> Fields:
    """Replace every pair named `name`.

    A list sets a Rails array field (with its empty sentinel). None unchecks a checkbox, keeping
    the hidden "0" Rails uses for unchecked boxes.
    """
    old = [v for n, v in fields if n == name]
    rest = [(n, v) for n, v in fields if n != name]
    if isinstance(value, list):
        return [*rest, (name, ""), *((name, v) for v in value)]
    if value is None:
        return rest + ([(name, "0")] if "0" in old else [])
    return [*rest, (name, value)]


def checkbox_options(form: Tag, name: str) -> dict[str, str]:
    """Map label text -> value for a checkbox group (e.g. learning outcomes)."""
    soup = form
    while soup.parent is not None:
        soup = soup.parent
    out: dict[str, str] = {}
    for el in form.find_all("input", attrs={"type": "checkbox", "name": name}):
        label = None
        if el.get("id"):
            lbl = soup.find("label", attrs={"for": el["id"]})
            label = clean(lbl.get_text(" ", strip=True)) if lbl else None
        if not label and el.parent is not None:
            label = clean(el.parent.get_text(" ", strip=True))
        if label:
            out[label] = el.get("value", "")
    return out


def select_options(form: Tag, name: str) -> list[tuple[str, str]]:
    out = []
    for sel in form.find_all("select", attrs={"name": name}):
        out.extend((o.get("value", ""), clean(o.get_text(" ", strip=True)) or "") for o in sel.find_all("option"))
    return out


def match_choices(wanted: list[str], options: dict[str, str], what: str) -> list[str]:
    """Resolve user-supplied names to option values (case-insensitive, prefix or substring)."""
    values = []
    for w in wanted:
        key = w.strip().lower()
        if key in {v for v in options.values()}:
            values.append(key)
            continue
        hits = [v for label, v in options.items() if label.lower() == key]
        hits = hits or [v for label, v in options.items() if label.lower().startswith(key)]
        hits = hits or [v for label, v in options.items() if key in label.lower()]
        if len(set(hits)) != 1:
            raise ValueError(f"Unknown or ambiguous {what} {w!r}. Options: {', '.join(options)}")
        values.append(hits[0])
    return list(dict.fromkeys(values))


def csrf_token(soup: BeautifulSoup, form: Tag | None = None) -> str | None:
    if form is not None:
        el = form.find("input", attrs={"name": "authenticity_token"})
        if el and el.get("value"):
            return el["value"]
    meta = soup.find("meta", attrs={"name": "csrf-token"})
    return meta.get("content") if meta else None


@dataclass
class WriteResult:
    ok: bool
    redirect: str | None = None
    errors: list[str] = field(default_factory=list)
    status: int = 0

    @property
    def redirect_path(self) -> str | None:
        return urlparse(self.redirect).path if self.redirect else None


def _error_messages(text: str) -> list[str]:
    soup = BeautifulSoup(text, "html.parser")
    msgs = []
    for el in soup.select(
        ".invalid-feedback, .help-block.error, .has-error .help-block, .alert-danger, .error_notification"
    ):
        msg = clean(el.get_text(" ", strip=True))
        if msg and msg not in msgs:
            msgs.append(msg)
    if not msgs:
        for m in re.finditer(
            r"(?:flash|notify|toastr)[\w.]*\(\s*['\"](?:error|alert)['\"]\s*,\s*['\"]([^'\"]{3,200})", text
        ):
            msgs.append(m.group(1))
    return msgs[:10]


def interpret(resp: httpx.Response) -> WriteResult:
    """ManageBac answers a successful form post with a redirect (HTTP 302, or `X-Xhr-Redirect` for XHR posts)."""
    redirect = resp.headers.get("x-xhr-redirect")
    if not redirect and resp.status_code in (301, 302, 303):
        redirect = resp.headers.get("location")
    if not redirect:
        m = re.search(r"Turbolinks\.visit\(\s*[\"']([^\"']+)", resp.text[:2000])
        if m:
            redirect = m.group(1)
    if redirect:
        if urlparse(redirect).path.startswith(("/login", "/sessions")):
            return WriteResult(
                False, redirect, ["The ManageBac session expired before the change was sent."], resp.status_code
            )
        return WriteResult(True, redirect, [], resp.status_code)
    if resp.status_code < 300 and resp.request.method == "PUT" and not resp.text.strip():
        return WriteResult(True, None, [], resp.status_code)
    errors = _error_messages(resp.text)
    if resp.status_code >= 400 and not errors:
        errors = [f"ManageBac returned HTTP {resp.status_code}"]
    return WriteResult(False, None, errors or ["ManageBac did not confirm the change."], resp.status_code)
