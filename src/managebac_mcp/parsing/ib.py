"""IB programme pages: CAS experiences, core projects (EE/TOK) and the programme overview."""

from __future__ import annotations

import json
import re

from bs4 import BeautifulSoup

from .util import (
    badges,
    html_to_text,
    id_from_href,
    int_or_none,
    main_content,
    parse_full_date,
    text_of,
)

_HOUR_TYPES = {"c": "Creativity", "a": "Activity", "s": "Service"}


def parse_cas_overview(soup: BeautifulSoup) -> dict:
    content = main_content(soup)
    progress = None
    label = content.find(string=re.compile(r"Overall CAS Progress"))
    if label is not None:
        rest = label.split(":", 1)[1].strip() if ":" in label else ""
        nxt = rest or label.find_next(string=lambda s: bool(s.strip()))
        progress = str(nxt).strip() or None
    experiences = []
    for tile in content.select(".experience-section, .activity-tile"):
        link = tile.select_one("a[href*='/activity/cas/']")
        if link is None:
            continue
        status = text_of(tile.select_one(".flag-badge .visually-hidden, .flag-badge"))
        hour_types = []
        for tip in tile.select("[class*=hour-type-hint-]"):
            for c in tip.get("class", []):
                if c.startswith("hour-type-hint-"):
                    hour_types.append(_HOUR_TYPES.get(c.rsplit("-", 1)[1], c.rsplit("-", 1)[1]))
        dates = text_of(tile.select_one(".cas-activity-calendar .cell"))
        start, _, end = dates.partition(" - ")
        experiences.append(
            {
                "id": id_from_href(link["href"], "cas"),
                "title": text_of(link),
                "status": status or None,
                "strands": hour_types,
                "tags": badges(tile),
                "reflections": int_or_none(text_of(tile.select_one(".reflections-count"))),
                "start": (parse_full_date(start) or None) and parse_full_date(start).isoformat(),
                "end": (parse_full_date(end) or None) and parse_full_date(end).isoformat(),
                "hours": text_of(tile.select_one(".hours")) or None,
                "summary": text_of(tile.select_one(".text-ellipsis")) or None,
            }
        )
    seen, unique = set(), []
    for e in experiences:
        if e["id"] not in seen:
            seen.add(e["id"])
            unique.append(e)
    return {"progress": progress, "experiences": unique}


def parse_cas_experience(soup: BeautifulSoup, experience_id: str) -> dict:
    content = main_content(soup)
    title = text_of(content.select_one(".experience-title, .experience-name, h3.title"))
    text = text_of(content)
    dates = re.search(r"([A-Z][a-z]{2} \d{2}, \d{4})\s*-\s*([A-Z][a-z]{2} \d{2}, \d{4})", text)
    hours = re.search(r"(\d+(?:\.\d+)?)\s+hours", text)
    approved_by = re.search(r"Approved by:\s*(.+?)(?:\s{2,}|Description|$)", text)
    outcomes = []
    for item in content.select(".learning-outcomes li, .learning-outcome, .outcome"):
        t = text_of(item)
        if t:
            outcomes.append(t)
    if not outcomes:
        m = re.search(r"Learning Outcomes:(.+?)(?:Summary|Reflections & Evidence)", text)
        if m:
            outcomes = [o.strip() for o in re.split(r"\s(?=\d\s)", m.group(1)) if o.strip()]
    desc_el = None
    for h in content.find_all(string=re.compile(r"Description and Goals")):
        desc_el = h.find_parent().find_next_sibling()
        if desc_el is not None:
            break
    reflections = []
    for r in content.select(".reflection, .reflection-item, .js-reflection"):
        body = html_to_text(r.select_one(".fr-view") or r)
        if body:
            reflections.append(body[:2000])
    status = text_of(content.select_one(".status-info .label[class*='cas-'], .status-info .label")) or None
    if not status:
        status = next(
            (s for s in ("Approved", "Completed", "Needs Approval", "Rejected", "Pending") if s in text), None
        )
    return {
        "id": experience_id,
        "title": title or None,
        "status": status,
        "start": dates.group(1) if dates else None,
        "end": dates.group(2) if dates else None,
        "hours": float(hours.group(1)) if hours else None,
        "approved_by": approved_by.group(1).strip() if approved_by else None,
        "description": html_to_text(desc_el) if desc_el is not None else None,
        "learning_outcomes": outcomes,
        "reflections": reflections,
    }


def parse_core_projects(profile_soup: BeautifulSoup) -> list[dict]:
    """Links to EE / TOK / other core project workspaces found on the profile page."""
    out, seen = [], set()
    for a in profile_soup.select("a[href*='/ib/pbl/']"):
        pid = id_from_href(a["href"], "pbl")
        if not pid or pid in seen or "show_guide" in a["href"]:
            continue
        seen.add(pid)
        card = a.find_parent(class_=re.compile(r"f-tile|card|section|widget")) or a.parent
        title = text_of(card.select_one("h3, h4, .h4, .title")) or text_of(a)
        out.append({"id": pid, "title": title or None})
    return out


def parse_core_project(soup: BeautifulSoup, project_id: str) -> dict:
    content = main_content(soup)
    heading = content.select_one(".js-page-heading, .f-page-title h2")
    text = text_of(content)
    status_flags = [b for b in ("On-track", "Off-track", "Approved", "Pending Approval", "Completed") if b in text]
    fields: dict[str, str] = {}
    for p in content.select("p.pbl-body, .pbl-body"):
        key_el = p.find("b") or p.find("strong")
        if key_el is None:
            continue
        key = text_of(key_el).rstrip(":")
        val = html_to_text(p).removeprefix(text_of(key_el)).strip(" :\n")
        if key and val and key not in fields:
            fields[key] = val
    documents = []
    for el in content.select("[data-ec3-info]"):
        try:
            info = json.loads(el["data-ec3-info"])
        except ValueError:
            continue
        documents.append(
            {
                "name": info.get("name"),
                "mime_type": info.get("mime_type"),
                "uploaded": info.get("created_at"),
                "annotated": "Annotated by" in text_of(el.parent),
            }
        )
    return {
        "id": project_id,
        "title": text_of(heading) or None,
        "programme_group": text_of(soup.select_one("#layout-hero h1")) or None,
        "status": status_flags,
        "fields": fields,
        "documents": documents,
    }
