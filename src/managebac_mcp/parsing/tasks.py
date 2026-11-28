"""Tasks and deadlines: overview lists, class task lists, detail pages and category weights."""

from __future__ import annotations

import re
from datetime import date

from bs4 import BeautifulSoup, Tag

from .util import (
    MONTHS,
    clean,
    combine,
    html_to_text,
    id_from_href,
    infer_year,
    is_blank_slate,
    main_content,
    parse_full_date,
    parse_full_datetime,
    parse_month_day,
    parse_time,
    text_of,
    weekday_in,
)

LEVELS = {"HL", "SL"}
STATUSES = {
    "pending",
    "submitted",
    "overdue",
    "late",
    "not submitted",
    "not assessed yet",
    "n/a",
    "complete",
    "incomplete",
}


def task_ref(href: str | None) -> dict:
    """Classify a task link: class core task, class deadline/event, or programme (IB) deadline."""
    href = href or ""
    m = re.search(r"/classes/(\d+)/(core_tasks|events)/(\d+)", href)
    if m:
        kind = "task" if m.group(2) == "core_tasks" else "deadline"
        return {"id": m.group(3), "class_id": m.group(1), "kind": kind}
    m = re.search(r"/(ib|myp|pyp|cp|ms|hs|ds)/events/(\d+)", href)
    if m:
        return {"id": m.group(2), "class_id": None, "kind": "programme_deadline", "programme": m.group(1)}
    m = re.search(r"/events/(\d+)", href)
    if m:
        return {"id": m.group(1), "class_id": None, "kind": "event"}
    return {"id": None, "class_id": None, "kind": "unknown"}


def _split_labels(labels: list[str]) -> tuple[list[str], list[str], str | None]:
    levels, other, status = [], [], None
    for lab in labels:
        if lab in LEVELS:
            levels.append(lab)
        elif lab.lower() in STATUSES:
            status = lab
        else:
            other.append(lab)
    return levels, other, status


def _score_from_suffix(suffix: Tag | None) -> dict:
    """Read the `.f-task-score` block on an overview tile."""
    if suffix is None:
        return {}
    score = suffix.select_one(".f-task-score")
    if score is None:
        return {}
    modifier = next((c.split("--", 1)[1] for c in score.get("class", []) if c.startswith("f-task-score--")), None)
    out: dict = {"submission": modifier.replace("-", "_") if modifier else None}
    grade = score.select_one("h4, .grade, .f-task-score__grade")
    if grade is not None and text_of(grade):
        out["grade"] = text_of(grade)
    detail = [text_of(p) for p in score.select("p") if text_of(p)]
    if detail:
        out["score_text"] = " ".join(detail)
    return out


def parse_overview_tasks(soup: BeautifulSoup, *, today: date, view: str) -> list[dict]:
    """`/student/tasks_and_deadlines?view=...` tiles grouped under day headings."""
    out: list[dict] = []
    container = soup.select_one(".js-tasks") or main_content(soup)
    prefer = "past" if view == "past" else "future" if view == "upcoming" else "nearest"
    heading_date: date | None = None
    for el in container.find_all(["p", "div"]):
        if el.name == "p" and el.parent is container:
            md = parse_month_day(text_of(el))
            heading_date = infer_year(*md, today=today, weekday=weekday_in(text_of(el)), prefer=prefer) if md else None
        elif el.name == "div" and "f-tile" in el.get("class", []):
            item = _parse_overview_tile(el, heading_date, today=today, prefer=prefer)
            if item:
                out.append(item)
    return out


def _parse_overview_tile(tile: Tag, heading_date: date | None, *, today: date, prefer: str) -> dict | None:
    link = tile.select_one("a.f-tile__title-link[href]")
    if link is None:
        return None
    ref = task_ref(link["href"])
    desc = tile.select_one(".f-tile__description")
    due_text, class_name, class_id, labels = None, None, ref.get("class_id"), []
    if desc is not None:
        first_span = desc.select_one(".hstack > span")
        due_text = text_of(first_span) if first_span is not None else None
        cls = desc.select_one("a[href]")
        if cls is not None:
            class_name = text_of(cls)
            class_id = class_id or id_from_href(cls["href"], "classes")
        labels = [text_of(b) for b in desc.select(".badge-label")]
    levels, categories, status = _split_labels(labels)
    due_date = heading_date
    if due_text:
        full = parse_full_date(due_text)
        md = parse_month_day(due_text)
        if full:
            due_date = full
        elif md and (due_date is None or (due_date.month, due_date.day) != md):
            due_date = infer_year(*md, today=today, prefer=prefer)
    return {
        **ref,
        "class_id": class_id,
        "title": text_of(link),
        "due": combine(due_date, parse_time(due_text or "")),
        "class_name": class_name,
        "levels": levels,
        "labels": categories,
        "status": status,
        **_score_from_suffix(tile.select_one(".f-tile__suffix")),
        "url": link["href"],
    }


def _assessment(cell: Tag | None) -> dict:
    """Read the grade/status cell on a class task card or task detail page."""
    if cell is None:
        return {}
    out: dict = {}
    classes = " ".join(" ".join(e.get("class", [])) for e in [cell, *cell.find_all(True)])
    for key in ("not-assessed", "not-submitted", "not-applicable", "submitted", "late", "excused"):
        if re.search(rf"(?<![\w-]){key}(?![\w-])", classes):
            out["submission"] = key.replace("-", "_")
            break
    grade = cell.select_one(".grade, h4, .f-task-score__grade")
    if grade is not None and text_of(grade):
        out["grade"] = text_of(grade)
    points = cell.select_one(".points, .score")
    if points is not None and text_of(points):
        out["points"] = text_of(points)
    txt = text_of(cell)
    if txt:
        out["assessment_text"] = txt
    criteria = []
    for row in cell.select(".criteria .criterion, .criterion-row, .rubric-row"):
        t = text_of(row)
        if t:
            criteria.append(t)
    if criteria:
        out["criteria"] = criteria
    return out


def _card_due(card: Tag, *, today: date) -> str | None:
    month = text_of(card.select_one(".date-badge .month"))
    day = text_of(card.select_one(".date-badge .day"))
    due_text = text_of(card.select_one(".due, .due-date"))
    if month[:3].lower() not in MONTHS or not day.isdigit():
        return None
    past = "past-due" in (card.select_one(".date-badge") or {}).get("class", [])
    d = infer_year(
        MONTHS[month[:3].lower()],
        int(day),
        today=today,
        weekday=weekday_in(due_text),
        prefer="past" if past else "future",
    )
    return combine(d, parse_time(due_text))


def parse_task_card(card: Tag, *, today: date) -> dict:
    """A `.short-assignment` card, used on class task lists and on task detail headers."""
    title_el = card.select_one(".title a[href]") or card.select_one(".title")
    href = title_el.get("href") if title_el is not None and title_el.name == "a" else None
    labels = [text_of(e) for e in card.select(".labels-set .badge-label, .labels-set > .label, .labels-set div.label")]
    levels, categories, status = _split_labels(labels)
    title = clean(title_el.find(string=True, recursive=False) or "") if title_el is not None else ""
    return {
        **(task_ref(href) if href else {}),
        "title": title or text_of(title_el),
        "due": _card_due(card, today=today),
        "levels": levels,
        "labels": categories,
        "status": status,
        **_assessment(card.select_one(".assessment-cell, .task-score")),
        **({"url": href} if href else {}),
    }


def parse_class_tasks(soup: BeautifulSoup, *, today: date) -> dict:
    """`/student/classes/{id}/core_tasks`: task cards grouped by section plus completion stats."""
    content = main_content(soup)
    tasks = []
    for card in content.select(".short-assignment"):
        section = card.find_previous(["h3"])
        item = parse_task_card(card, today=today)
        item["section"] = text_of(section) if section is not None else None
        tasks.append(item)
    stats = {}
    for key in ("task", "submitted", "late", "pending"):
        el = content.select_one(f".task-completion-chart-section span.{key}")
        if el is not None and text_of(el).isdigit():
            stats["total" if key == "task" else key] = int(text_of(el))
    return {
        "tasks": tasks,
        "completion": stats or None,
        "categories": parse_task_categories(soup),
        "terms": [
            {"id": o.get("value"), "name": text_of(o), "selected": o.has_attr("selected")}
            for o in soup.select("select#term option")
        ],
    }


def parse_task_categories(soup: BeautifulSoup) -> list[dict]:
    """Task category weights (and averages when grades are published) from the sidebar table."""
    table = soup.select_one("#categories-table, .sidebar-items-list")
    if table is None:
        return []
    header = [text_of(c).lower() for c in table.select(".list-item-head .cell")]
    rows = []
    for row in table.select(".list-item:not(.list-item-head)"):
        cells = [text_of(c) for c in row.select(".cell")]
        if not cells or not cells[0]:
            continue
        entry: dict = {"category": cells[0]}
        for i, value in enumerate(cells[1:], start=1):
            key = header[i] if i < len(header) and header[i] else f"col{i}"
            entry[key] = value
        rows.append(entry)
    return rows


def parse_task_detail(soup: BeautifulSoup, *, today: date, url: str) -> dict:
    """Detail page for a core task, class deadline or programme deadline."""
    content = main_content(soup)
    card = content.select_one(".short-assignment") or content.select_one(".f-tile")
    out: dict = {**task_ref(url), "url": url}
    if card is not None:
        out.update({k: v for k, v in parse_task_card(card, today=today).items() if k not in ("id", "kind", "url")})
        if not out.get("title"):
            out["title"] = text_of(card.select_one(".title"))
    out["page_type"] = text_of(content.select_one(".f-page-title h2")) or None

    sections: dict[str, str] = {}
    for block in content.select(".fusion-section-content, .core-task-details"):
        if block.find_parent("form") is not None or block.select_one("form, table.table"):
            continue
        heading = text_of(block.select_one(".h4, h4, h3")) or "Details"
        body = block.select_one(".fr-view, .redactor-styles, .show-more") or block
        txt = html_to_text(body)
        if txt and heading not in sections:
            sections[heading] = txt
    out["description"] = sections.pop("Description", None)
    if sections:
        out["sections"] = sections

    out["attachments"] = parse_attachments(content)
    out["submissions"] = parse_dropbox(content)
    out["dropbox_open"] = content.select_one("form[id^=edit_dropbox], a[href$='/dropbox']") is not None
    late = content.find(string=re.compile(r"deadline has passed", re.I))
    if late:
        out["dropbox_note"] = clean(late)
    comments = [html_to_text(c) for c in content.select(".assessment-comments .fr-view, .teacher-comment .fr-view")]
    if comments:
        out["teacher_comments"] = comments
    rubric = [text_of(r) for r in content.select(".rubric-table tr, .criteria-table tr") if text_of(r)]
    if rubric:
        out["rubric"] = rubric
    out["discussions"] = (
        []
        if is_blank_slate(content.select_one(".recent-discussions") or content)
        else [
            {"title": text_of(a), "url": a["href"]}
            for a in content.select(".recent-discussions a[href*='/discussions/']")
            if re.search(r"/discussions/\d+", a["href"])
        ]
    )
    return out


def parse_hint(soup: BeautifulSoup, *, today: date, url: str) -> dict:
    """Task popover (`.../events/{id}/hint`): header tile plus a `dt`/`dd` list of details."""
    out: dict = {**task_ref(url)}
    tile = soup.select_one(".popover-content .f-tile") or soup.select_one(".f-tile")
    if tile is not None:
        card = parse_task_card(tile, today=today)
        link = tile.select_one(".f-tile__title a[href]")
        if link is not None:
            card["title"] = text_of(link)
            out.update(task_ref(link["href"]))
            out["url"] = link["href"]
        out.update(
            {k: v for k, v in card.items() if k not in ("id", "kind", "url", "class_id") and v not in (None, [])}
        )
    details: dict[str, str] = {}
    for dt in soup.select("dl dt"):
        dd = dt.find_next_sibling("dd")
        key = text_of(dt).rstrip(":").strip()
        if not key or dd is None:
            continue
        rich = dd.select_one(".fr-view")
        details[key] = html_to_text(rich) if rich is not None else text_of(dd)
    if details:
        out["details"] = details
        desc = details.pop("Details", None) or details.pop("Description", None)
        if desc:
            out["description"] = desc
        status = details.get("Submission Status")
        if status and not out.get("status"):
            out["status"] = status
    return out


def parse_attachments(root: Tag) -> list[dict]:
    """Teacher-provided files and links on a task page (outside the dropbox)."""
    out, seen = [], set()
    for a in root.select(".fr-view a[href], .attachments a[href], .resources a[href], a.fr-file[href]"):
        href = a["href"]
        if href.startswith(("javascript:", "#", "mailto:")) or href in seen:
            continue
        if a.find_parent(class_=re.compile("dropbox")):
            continue
        seen.add(href)
        out.append({"name": text_of(a) or a.get("data-name") or href, "url": href})
    return out


def parse_dropbox(root: Tag) -> list[dict]:
    """Files already submitted to the task dropbox."""
    out = []
    for row in root.select("form[id^=edit_dropbox] tr.file, .dropbox-files .file"):
        link = row.select_one(".details a[href]") or row.select_one("a[href]")
        if link is None:
            continue
        uploaded = text_of(row.select_one(".details label"))
        cells = row.select("td")
        similarity = text_of(cells[1]) if len(cells) > 2 else ""
        feedback = row.select_one("a[title*=Feedback], a[href*=annotat]")
        out.append(
            {
                "id": (row.get("id") or "").removeprefix("asset_") or None,
                "name": text_of(link),
                "uploaded": parse_full_datetime(uploaded) or uploaded or None,
                "similarity_index": similarity or None,
                "has_feedback_link": feedback is not None,
            }
        )
    return out
