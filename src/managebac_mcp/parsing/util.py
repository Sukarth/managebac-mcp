"""Shared HTML and date helpers for the page parsers."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

_WS = re.compile(r"\s+")
MONTHS = {
    m: i
    for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)
}
WEEKDAYS = {d: i for i, d in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}


def clean(text: str | None) -> str:
    return _WS.sub(" ", text or "").strip()


def text_of(el: Tag | None, sep: str = " ") -> str:
    return clean(el.get_text(sep, strip=True)) if el is not None else ""


def first_text(root: Tag, *selectors: str) -> str | None:
    for sel in selectors:
        el = root.select_one(sel)
        if el is not None:
            t = text_of(el)
            if t:
                return t
    return None


def int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    m = re.search(r"-?\d+", value.replace(",", ""))
    return int(m.group()) if m else None


def id_from_href(href: str | None, segment: str) -> str | None:
    """Return the numeric id that follows `/segment/` in a path."""
    if not href:
        return None
    m = re.search(rf"/{re.escape(segment)}/(\d+)", href)
    return m.group(1) if m else None


def query_param(href: str, name: str) -> str | None:
    values = parse_qs(urlparse(href).query).get(name)
    return values[0] if values else None


def main_content(soup: BeautifulSoup) -> Tag:
    return soup.select_one(".f-layout-main__content") or soup.select_one("main") or soup


def page_title(soup: BeautifulSoup) -> str | None:
    return first_text(soup, "h1.f-hero__title", "#layout-hero h1", "h1")


def badges(root: Tag) -> list[str]:
    out: list[str] = []
    for el in root.select(".badge-label, .labels-set .label, div.label"):
        t = text_of(el)
        if t and t not in out:
            out.append(t)
    return out


def html_to_text(el: Tag | None) -> str:
    """Flatten rich text to readable plain text, keeping paragraph breaks, list bullets and link targets."""
    if el is None:
        return ""
    el = BeautifulSoup(str(el), "html.parser")
    for bad in el(["script", "style", "svg", "noscript"]):
        bad.decompose()
    for br in el.find_all("br"):
        br.replace_with("\n")
    for a in el.find_all("a", href=True):
        label = a.get_text(" ", strip=True)
        href = a["href"]
        if href.startswith(("http://", "https://")) and href != label:
            a.replace_with(f"{label} ({href})" if label else href)
    for li in el.find_all("li"):
        li.insert_before(NavigableString("\n- "))
    for block in el.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "ul", "ol", "blockquote"]):
        block.insert_after(NavigableString("\n"))
    lines = [clean(line) for line in el.get_text().split("\n")]
    text = "\n".join(line for line in lines if line)
    return text.strip()


def parse_time(text: str) -> tuple[int, int] | None:
    m = re.search(r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])?", text)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    ampm = (m.group(3) or "").lower()
    if ampm == "pm" and h != 12:
        h += 12
    elif ampm == "am" and h == 12:
        h = 0
    return h, mi


def parse_month_day(text: str) -> tuple[int, int] | None:
    """Find a `Mon DD` pair such as `Dec 11` or `December 11`."""
    m = re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})\b", text)
    if not m or m.group(1).lower() not in MONTHS:
        return None
    return MONTHS[m.group(1).lower()], int(m.group(2))


def parse_full_date(text: str) -> date | None:
    """Parse `Nov 20, 2026` / `November 20, 2026` / `2026-11-20`."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b", text)
    if m and m.group(1).lower() in MONTHS:
        try:
            return date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
        except ValueError:
            return None
    return None


def parse_full_datetime(text: str) -> str | None:
    d = parse_full_date(text)
    if d is None:
        return None
    t = parse_time(text.split(str(d.year), 1)[-1]) if str(d.year) in text else None
    if t:
        return datetime(d.year, d.month, d.day, *t).isoformat(timespec="minutes")
    return d.isoformat()


def infer_year(
    month: int,
    day: int,
    *,
    today: date,
    weekday: int | None = None,
    prefer: str = "nearest",
) -> date | None:
    """Pick a year for a month/day shown without one.

    A weekday name wins when available. Otherwise `prefer` is `future`, `past` or `nearest`.
    """
    candidates = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(date(y, month, day))
        except ValueError:
            continue
    if not candidates:
        return None
    if weekday is not None:
        matching = [c for c in candidates if c.weekday() == weekday]
        if matching:
            candidates = matching
    slack = timedelta(days=1)
    if prefer == "future":
        future = [c for c in candidates if c >= today - slack]
        if future:
            return min(future)
    elif prefer == "past":
        past = [c for c in candidates if c <= today + slack]
        if past:
            return max(past)
    return min(candidates, key=lambda c: abs((c - today).days))


def weekday_in(text: str) -> int | None:
    m = re.search(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text, re.I)
    return WEEKDAYS[m.group(1).lower()] if m else None


def combine(d: date | None, t: tuple[int, int] | None) -> str | None:
    if d is None:
        return None
    if t is None:
        return d.isoformat()
    return datetime(d.year, d.month, d.day, *t).isoformat(timespec="minutes")


def is_blank_slate(root: Tag) -> bool:
    return root.select_one(".blank-slate-container, .f-blank-slate, .blank-slate-image") is not None


def next_page_href(soup: BeautifulSoup) -> str | None:
    nxt = soup.select_one("ul.pagination a.next[href], ul.pagination a[rel=next][href]")
    return nxt["href"] if nxt else None
