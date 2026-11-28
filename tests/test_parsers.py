from datetime import date

from bs4 import BeautifulSoup

from managebac_mcp.parsing import classes, files, ib, misc, tasks
from managebac_mcp.parsing.util import html_to_text, infer_year, parse_full_datetime

TODAY = date(2026, 11, 28)


def test_class_list(soup):
    items = classes.parse_class_list(soup("classes_my.html"))
    assert [c["id"] for c in items] == ["1001", "1002"]
    assert items[0] == {
        "id": "1001",
        "name": "Example Chemistry HL",
        "programme": "ib",
        "levels": ["HL", "SL"],
        "counts": {"units": 3, "tasks": 1},
    }
    assert items[1]["programme"] == "myp"
    assert items[1]["counts"] is None


def test_class_menu_fallback(soup):
    assert classes.parse_class_menu(soup("classes_my.html")) == [{"id": "1001", "name": "Example Chemistry HL"}]


def test_overview_tasks(soup):
    items = tasks.parse_overview_tasks(soup("tasks_upcoming.html"), today=TODAY, view="upcoming")
    assert [t["id"] for t in items] == ["5001", "5002", "5003"]
    first, second, third = items
    assert first["kind"] == "deadline" and first["class_id"] == "1001"
    assert first["due"] == "2026-12-11T23:55"
    assert first["status"] == "Pending" and first["submission"] == "due"
    assert second["kind"] == "task"
    assert second["due"] == "2027-02-01T20:00"
    assert second["levels"] == ["HL"] and second["labels"] == ["Formative"]
    assert second["grade"] == "6" and second["submission"] == "assessment"
    assert third["kind"] == "programme_deadline" and third["class_id"] is None
    assert third["due"] == "2027-01-15T20:00"


def test_hint(soup):
    data = tasks.parse_hint(soup("task_hint.html"), today=TODAY, url="/student/classes/1001/events/5010/hint")
    assert data["id"] == "5010" and data["kind"] == "task"
    assert data["url"] == "/student/classes/1001/core_tasks/5010"
    assert data["title"] == "Final lab report"
    assert data["due"] == "2026-10-16T18:00"
    assert data["details"]["Teacher"] == "Alex Example"
    assert "final" in data["description"] and "- Include graphs" in data["description"]
    assert data["status"] == "Pending"


def test_task_detail(soup):
    data = tasks.parse_task_detail(soup("task_detail.html"), today=TODAY, url="/student/ib/events/6000")
    assert data["kind"] == "programme_deadline"
    assert data["title"] == "Project final"
    assert data["due"] == "2026-09-18T22:00"
    assert "the guide (https://example.org/guide)" in data["description"]
    assert data["submissions"] == [
        {
            "id": "9001",
            "name": "final.pdf",
            "uploaded": "2026-09-18T18:29",
            "similarity_index": "12",
            "has_feedback_link": True,
        }
    ]
    assert data["discussions"] == []


def test_file_listing(soup):
    data = files.parse_file_listing(soup("files.html"))
    assert data["path"] == ["Files", "Labs"]
    assert data["folders"] == [{"id": "78", "name": "Week 1", "modified": "2026-03-02T14:32"}]
    f = data["files"][0]
    assert f["id"] == "555" and f["name"] == "notes.pdf" and f["size"] == "60 KB"
    assert f["author"] == "Alex Example" and f["modified"] == "2026-11-20T10:01"
    assert f["_url"].startswith("https://cdn.example.managebac.com/")
    assert data["next_page"] == 2


def test_cas_overview(soup):
    data = ib.parse_cas_overview(soup("cas.html"))
    assert data["progress"] == "Good"
    exp = data["experiences"][0]
    assert exp["id"] == "301" and exp["status"] == "Approved"
    assert exp["strands"] == ["Activity", "Service"]
    assert exp["reflections"] == 4
    assert (exp["start"], exp["end"]) == ("2026-01-05", "2026-03-20")


def test_simplify_event():
    ev = misc.simplify_event(
        {
            "id": 7,
            "title": "Quiz",
            "start": "2026-12-01T10:00:00.000+02:00",
            "end": None,
            "allDay": False,
            "description": "<p>Chapter <b>3</b></p>",
            "type": "CoreTask",
            "category": "Quiz",
            "url": "/student/classes/1001/core_tasks/7",
        }
    )
    assert ev["id"] == "7" and ev["class_id"] == "1001"
    assert ev["description"] == "Chapter 3"


def test_simplify_notification():
    n = misc.simplify_notification(
        {
            "id": 1,
            "title": "New File Uploaded",
            "is_read": False,
            "body": "<p>A file was added.</p>",
            "body_preview": "A file  was added.",
            "sender": {"name": "Alex Example"},
            "origin": {"name": "Example Chemistry HL", "type": "IbClass"},
        },
        full=True,
    )
    assert n["preview"] == "A file was added." and n["body"] == "A file was added."
    assert n["origin_type"] == "IbClass" and n["read"] is False


def test_infer_year():
    assert infer_year(1, 15, today=TODAY, prefer="future") == date(2027, 1, 15)
    assert infer_year(12, 1, today=TODAY, prefer="past") == date(2025, 12, 1)
    # Weekday disambiguates: Aug 12 is a Wednesday in 2026.
    assert infer_year(8, 12, today=TODAY, weekday=2) == date(2026, 8, 12)


def test_parse_full_datetime():
    assert parse_full_datetime("Uploaded Sep 18, 2026 at 6:29 PM") == "2026-09-18T18:29"
    assert parse_full_datetime("on Nov 2, 2026 at 12:04 AM") == "2026-11-02T00:04"
    assert parse_full_datetime("no date here") is None


def test_html_to_text():
    html = BeautifulSoup("<div><p>a<br>b</p><ul><li>x</li><li>y</li></ul></div>", "html.parser")
    assert html_to_text(html) == "a\nb\n- x\n- y"
