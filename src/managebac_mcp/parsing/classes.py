"""Class list, class overview, members and activity feed."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from .util import badges, clean, id_from_href, main_content, page_title, parse_full_datetime, text_of

_CLASS_ID = re.compile(r"(?:^|_)class_(\d+)$")


def parse_class_list(soup: BeautifulSoup) -> list[dict]:
    """`/student/classes/my` (or `all`): one entry per class tile."""
    out: list[dict] = []
    seen: set[str] = set()
    root = soup.select_one("#classes") or main_content(soup)
    for tile in root.select(".f-class-tile, .f-tile"):
        link = tile.select_one("a.f-tile__title-link[href*='/classes/']")
        if link is None:
            continue
        cid = id_from_href(link["href"], "classes")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        wrapper = tile.find_parent(id=_CLASS_ID)
        programme = None
        if wrapper is not None:
            programme = wrapper["id"].rsplit("_class_", 1)[0] or None
        counts = {}
        for btn in tile.select(".f-tile__footer button"):
            label = text_of(btn)
            m = re.match(r"([A-Za-z]+)\s*\((\d+)\)", label)
            if m:
                key = m.group(1).lower().rstrip("s") + "s"
                counts[key] = int(m.group(2))
        desc = tile.select_one(".f-tile__description")
        out.append(
            {
                "id": cid,
                "name": text_of(link),
                "programme": programme,
                "levels": badges(desc) if desc is not None else [],
                "counts": counts or None,
            }
        )
    return out


def parse_class_menu(soup: BeautifulSoup) -> list[dict]:
    """Fallback: classes from the left navigation menu present on every page."""
    out: list[dict] = []
    seen: set[str] = set()
    for a in soup.select("li[data-path=classes] a[href]"):
        cid = id_from_href(a["href"], "classes")
        if cid and cid not in seen and re.search(r"/classes/\d+/?$", a["href"]):
            seen.add(cid)
            out.append({"id": cid, "name": text_of(a) or a.get("title")})
    return out


def parse_members_sidebar(soup: BeautifulSoup) -> dict:
    teachers = []
    for m in soup.select(".teachers-list .member"):
        name = text_of(m.select_one(".user-name")) or (m.select_one("[data-bs-title]") or {}).get("data-bs-title")
        mail = m.select_one("a[href^='mailto:']")
        teachers.append(
            {
                "name": name,
                "email": mail["href"][7:] if mail else None,
                "user_id": (m.select_one("[data-author-id]") or {}).get("data-author-id"),
            }
        )
    student_count = None
    for wrap in soup.select(".members-wrapper"):
        if "Students" in text_of(wrap.select_one(".members-head")):
            student_count = len(wrap.select(".member")) or None
    return {"teachers": teachers, "student_count_preview": student_count}


def parse_activity_items(root: Tag) -> list[dict]:
    items = []
    for item in root.select(".activity-log-item"):
        title_el = item.select_one(".f-tile__title a") or item.select_one(".f-tile__title")
        href = title_el.get("href") if title_el is not None and title_el.name == "a" else None
        summary_el = item.select_one(".f-tile__body div.w-100:not(.hstack)") or item.select_one(".f-tile__body")
        summary = text_of(summary_el)
        items.append(
            {
                "title": text_of(title_el),
                "summary": summary,
                "when": parse_full_datetime(summary),
                "url": href if href and href.startswith("/") else None,
            }
        )
    return items


def parse_class_overview(soup: BeautifulSoup, class_id: str) -> dict:
    hero = soup.select_one("#layout-hero") or soup
    subject = None
    desc = hero.select_one(".f-hero__description")
    if desc is not None:
        subject = clean(desc.find(string=True, recursive=False) or "") or None
    tabs = []
    for a in hero.select(".f-hero__tabs a.nav-link[href]"):
        label = text_of(a)
        if label and label != "More":
            tabs.append(label)
    content = main_content(soup)
    return {
        "id": class_id,
        "name": page_title(soup),
        "subject": subject,
        "levels": badges(desc) if desc is not None else [],
        "tabs": tabs,
        **parse_members_sidebar(soup),
        "latest_activity": parse_activity_items(content)[:15],
    }


def parse_students(soup: BeautifulSoup) -> dict:
    """`/student/classes/{id}/students`: roster table."""
    content = main_content(soup)
    heading = text_of(content.select_one("h2, h3"))
    total = None
    m = re.search(r"\((\d+)\)", heading)
    if m:
        total = int(m.group(1))
    students = []
    rows = content.select("table tbody tr") or content.select(".member, .f-tile")
    for row in rows:
        cells = row.select("td")
        if cells:
            name = text_of(cells[0])
            joined = text_of(cells[1]) if len(cells) > 1 else None
        else:
            name, joined = text_of(row), None
        if name:
            students.append({"name": name, "joined": joined or None})
    return {"total": total if total is not None else len(students), "students": students}
