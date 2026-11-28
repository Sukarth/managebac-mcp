"""Units, discussions, groups, calendar events, notifications, timetable and profile."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from .util import (
    badges,
    clean,
    html_to_text,
    id_from_href,
    int_or_none,
    is_blank_slate,
    main_content,
    page_title,
    parse_full_datetime,
    query_param,
    text_of,
)

# Units ---------------------------------------------------------------------


def parse_units(soup: BeautifulSoup) -> list[dict]:
    """`/student/classes/{id}/units` list view."""
    out = []
    for wrap in soup.select("#units .stream-plans-wrapper, .units-list .unit-component"):
        unit = wrap.select_one(".unit-component") or wrap
        link = unit.select_one(".unit-details a[href*='/units/'], a[href*='/units/']")
        if link is None:
            continue
        state = next((c for c in unit.get("class", []) if c in ("completed", "current", "upcoming", "future")), None)
        labels = [text_of(e) for e in unit.select(".labels-set .label, .labels-set span.label")]
        start = next((lab for lab in labels if lab.lower().startswith("starts")), None)
        lessons = text_of(unit.select_one(".lessons .number"))
        tasks = text_of(unit.select_one(".tasks .number"))
        out.append(
            {
                "id": id_from_href(link["href"], "units"),
                "title": text_of(link),
                "levels": [b for b in badges(unit) if b in ("HL", "SL")],
                "state": state,
                "current": unit.select_one(".label-unit-current") is not None or state == "current",
                "starts": start.replace("Starts", "").strip() if start else None,
                "duration": text_of(unit.select_one(".unit-duration")) or None,
                "lessons": int_or_none(lessons),
                "tasks": int_or_none(tasks),
            }
        )
    seen, unique = set(), []
    for u in out:
        if u["id"] not in seen:
            seen.add(u["id"])
            unique.append(u)
    return unique


def parse_unit_detail(soup: BeautifulSoup, unit_id: str) -> dict:
    content = main_content(soup)
    title = text_of(content.select_one(".unit-cover-photo .unit-name, .unit-name"))
    labels = [text_of(e) for e in content.select(".unit-cover-photo > .unit-details > .labels-set .label")]
    progress = text_of(content.select_one(".duration-chart"))
    sections: dict[str, str] = {}
    pending = content.find(string=re.compile(r"Unit Plan Pending", re.I))
    for block in content.select(
        ".unit-planner-section, .planner-section, .at-a-glance-section, .fusion-card, section.section"
    ):
        heading = text_of(block.select_one("h2, h3, h4, .h4, .title"))
        body = html_to_text(block)
        if heading and body:
            sections[heading] = body.removeprefix(heading).strip()
    if not sections and not pending:
        body = content.select_one(".unit-content, .unit-plan, .fr-view")
        if body is not None:
            sections["Plan"] = html_to_text(body)
    return {
        "id": unit_id,
        "title": title or None,
        "labels": labels,
        "progress": progress or None,
        "plan_published": not bool(pending),
        "sections": sections,
    }


# Discussions -----------------------------------------------------------------


def parse_discussion_list(soup: BeautifulSoup) -> list[dict]:
    content = main_content(soup)
    if is_blank_slate(content) and not content.select("a[href*='/discussions/']"):
        return []
    out, seen = [], set()
    for a in content.select("a[href*='/discussions/']"):
        did = id_from_href(a["href"], "discussions")
        if not did or did in seen or not text_of(a):
            continue
        seen.add(did)
        tile = a.find_parent(class_=re.compile(r"f-tile|discussion|topic|card")) or a.parent
        meta = text_of(tile).replace(text_of(a), "", 1).strip()
        out.append({"id": did, "title": text_of(a), "summary": meta[:300] or None, "url": a["href"]})
    return out


def parse_discussion(soup: BeautifulSoup, discussion_id: str) -> dict:
    content = main_content(soup)
    title = text_of(content.select_one(".discussion-title, h3, h2"))
    posts = []
    for post in content.select(".discussion-post, .reply, .comment, .f-comment, .message"):
        author = text_of(post.select_one(".author, .user-name, .name, strong"))
        body = html_to_text(post.select_one(".fr-view, .body, .content, .text") or post)
        when = parse_full_datetime(text_of(post.select_one(".date, time, .timestamp, .meta")))
        if body:
            posts.append({"author": author or None, "when": when, "body": body})
    if not posts:
        body = content.select_one(".fr-view")
        if body is not None:
            posts.append({"author": None, "when": None, "body": html_to_text(body)})
    return {"id": discussion_id, "title": title or None, "posts": posts}


# Groups ----------------------------------------------------------------------


def parse_groups(soup: BeautifulSoup) -> list[dict]:
    content = main_content(soup)
    out, seen = [], set()
    for tile in content.select(".f-tile"):
        link = tile.select_one("a[href*='/groups/']")
        if link is None:
            continue
        gid = id_from_href(link["href"], "groups")
        if not gid or gid in seen:
            continue
        seen.add(gid)
        title = tile.select_one(".title .h4, .f-tile__title, .title") or link
        members = re.search(r"(\d+)\s+Members?", text_of(tile))
        out.append(
            {
                "id": gid,
                "name": text_of(title),
                "members": int(members.group(1)) if members else None,
                "joined": "/join" not in link["href"] and tile.select_one("a[href$='/join']") is None,
            }
        )
    return out


# Calendar ----------------------------------------------------------------------


def simplify_event(ev: dict) -> dict:
    """Trim a `/student/events.json` entry to the fields that carry meaning."""
    url = ev.get("url") or ""
    class_id = id_from_href(url, "classes")
    return {
        "id": str(ev.get("id")) if ev.get("id") is not None else None,
        "title": ev.get("title"),
        "start": ev.get("start"),
        "end": ev.get("end"),
        "all_day": bool(ev.get("allDay")),
        "type": ev.get("type"),
        "category": ev.get("category"),
        "class_id": class_id,
        "description": html_to_text(BeautifulSoup(ev["description"], "html.parser")) if ev.get("description") else None,
        "url": url or None,
    }


# Notifications ----------------------------------------------------------------


def simplify_notification(n: dict, *, full: bool = False) -> dict:
    origin = n.get("origin") or {}
    sender = n.get("sender") or {}
    out = {
        "id": str(n.get("id")),
        "title": n.get("title"),
        "created_at": n.get("created_at"),
        "event": n.get("event_name"),
        "read": n.get("is_read"),
        "starred": n.get("starred"),
        "sender": sender.get("name"),
        "origin": origin.get("name"),
        "origin_type": origin.get("type"),
        "preview": clean(n.get("body_preview")) or None,
    }
    if full and n.get("body"):
        out["body"] = html_to_text(BeautifulSoup(n["body"], "html.parser"))
    return out


def parse_hub_config(soup: BeautifulSoup) -> dict | None:
    el = soup.select_one("[data-mnn-hub-endpoint][data-token]")
    if el is None:
        return None
    return {
        "endpoint": el["data-mnn-hub-endpoint"].rstrip("/"),
        "token": el["data-token"],
        "timezone": el.get("data-timezone"),
        "school": el.get("data-school-name"),
        "role": el.get("data-namespace"),
    }


# Timetable --------------------------------------------------------------------


def parse_timetable(soup: BeautifulSoup) -> dict:
    table = soup.select_one("table.f-timetable")
    if table is None or not table.select("tbody tr"):
        return {"days": [], "lessons": [], "note": text_of(soup.select_one(".f-blank-slate .h3")) or None}
    days = [
        {"label": text_of(th), "today": "table-active-th" in th.get("class", [])} for th in table.select("thead th")[1:]
    ]
    lessons = []
    for row in table.select("tbody tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) < 2:
            continue
        period = text_of(cells[0])
        for idx, cell in enumerate(cells[1:]):
            for item in cell.select("a.f-timetable-item, .f-timetable-item"):
                body = item.select_one(".f-box-item__body") or item
                ps = body.find_all("p")
                subject = text_of(body.select_one("p.fw-semibold"))
                if not subject:
                    continue
                truncs = [text_of(p) for p in ps if "text-truncate" in p.get("class", [])]
                room = text_of(ps[-1]) if ps and not ps[-1].get("class") else None
                lessons.append(
                    {
                        "day": days[idx]["label"] if idx < len(days) else None,
                        "period": period,
                        "time": text_of(body.select_one("small")) or None,
                        "class_name": subject,
                        "class_id": query_param(item.get("data-bs-content-url", ""), "ib_class_id")
                        or id_from_href(item.get("href"), "classes"),
                        "group": truncs[0] if truncs else None,
                        "teacher": truncs[-1] if len(truncs) > 1 else None,
                        "room": room or None,
                    }
                )
    return {"days": days, "lessons": lessons}


# Profile ----------------------------------------------------------------------


def parse_profile(soup: BeautifulSoup) -> dict:
    content = main_content(soup)
    fields: dict[str, str] = {}
    for label in content.select(".grid-panel label"):
        value = label.find_next_sibling(class_="form-control-static")
        k, v = text_of(label), text_of(value)
        if k and v and k not in fields:
            fields[k] = v
    name = text_of(soup.select_one(".f-menu__account .user-name, .account-name, .f-avatar__body .fw-semibold"))
    stats = {}
    for label in ("Resources", "Goals", "Reflections", "Task Submissions"):
        el = content.find(string=re.compile(rf"^\s*{label}\s*$"))
        if el is not None:
            num = el.find_next(string=re.compile(r"^\s*\d+\s*$"))
            if num is not None:
                stats[label.lower().replace(" ", "_")] = int(num.strip())
    return {"name": name or None, "fields": fields, "portfolio_counts": stats or None}


def _key_values(root: Tag) -> dict[str, str]:
    out: dict[str, str] = {}
    for label in root.select("label, dt, .label-title, strong"):
        k = text_of(label).rstrip(":")
        nxt = label.find_next_sibling()
        v = text_of(nxt) if nxt is not None else ""
        if k and v and len(k) < 120 and k not in out:
            out[k] = v
    return out


def parse_page_sections(soup: BeautifulSoup) -> dict:
    """Generic fallback: page title plus headed sections as plain text."""
    content = main_content(soup)
    sections: dict[str, str] = {}
    for h in content.select("h3, h4, .h4"):
        heading = text_of(h)
        parts = []
        for sib in h.find_all_next():
            if sib.name in ("h3", "h4") or "h4" in sib.get("class", []):
                break
            if sib.name in ("p", "div", "ul", "table") and sib.find_parent(["p", "ul", "table"]) is None:
                t = html_to_text(sib)
                if t and t not in parts:
                    parts.append(t)
            if sum(len(p) for p in parts) > 4000:
                break
        if heading and parts and heading not in sections:
            sections[heading] = "\n".join(dict.fromkeys(parts))[:4000]
    return {"title": page_title(soup) or text_of(content.select_one("h2")) or None, "sections": sections}
