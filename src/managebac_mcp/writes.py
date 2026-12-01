"""Write operations. Each one is planned first (read-only), previewed, then executed once on confirmation."""

from __future__ import annotations

import html
import mimetypes
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from . import forms
from .errors import AccessDeniedError, NotFoundError, UpstreamError
from .forms import Fields, WriteResult
from .service import ManageBac

MAX_UPLOAD = 100_000_000
NOTIFICATION_ACTIONS = ("read", "unread", "star", "unstar")
APPROACHES = {
    "ongoing": "ongoing_approach",
    "school_based": "school_based_approach",
    "community_based": "community_based_approach",
    "individual": "individual_approach",
}
SERVICE_TYPES = {"direct": "1", "indirect": "2", "advocacy": "3", "research": "4"}
STRANDS = {"creativity": "creativity", "activity": "action", "service": "service"}
REFLECTION_KINDS = {
    "journal": "JournalEvidence",
    "website": "WebsiteEvidence",
    "video": "YoutubeEvidence",
    "file": "FileEvidence",
    "photos": "AlbumEvidence",
}
MAX_PHOTOS = 20
MAX_PHOTO_TOTAL = 500_000_000
IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif"}
_URL = re.compile(r"(?<![\"'=])\bhttps?://[^\s<>\"']+[^\s<>\"'.,;:!?)]")


def _local_file(path: str, *, image: bool = False) -> tuple[str, bytes, str]:
    """Read a local file for upload, enforcing ManageBac's size and type limits."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ValueError(f"File not found: {p}")
    if p.stat().st_size > MAX_UPLOAD:
        raise ValueError(f"{p.name} is larger than ManageBac's 100 MB limit")
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    if image and ctype not in IMAGE_TYPES:
        raise ValueError(f"{p.name}: only JPEG, PNG and GIF photos are allowed")
    return p.name, p.read_bytes(), ctype


@dataclass
class Plan:
    action: str
    details: dict[str, Any]
    method: str = "POST"
    path: str = ""
    fields: Fields = field(default_factory=list)
    token: str | None = None
    referer: str = "/student"
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None
    xhr: bool = True
    after: Callable[[WriteResult], Awaitable[dict]] | None = None
    custom: Callable[[], Awaitable[dict]] | None = None


def to_html(text: str) -> str:
    """Rich-text fields store HTML. Plain text becomes escaped paragraphs; HTML is passed through."""
    text = text.strip()
    if re.match(r"^<(p|div|ul|ol|h\d|blockquote|table)\b", text, re.I):
        return text
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]

    def para(p: str) -> str:
        escaped = html.escape(p.strip(), quote=False).replace("\n", "<br>")
        return _URL.sub(lambda m: f'<a href="{m.group(0)}" target="_blank" rel="noopener">{m.group(0)}</a>', escaped)

    return "".join(f"<p>{para(p)}</p>" for p in paras)


def long_date(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"


def _id(value: Any, name: str) -> str:
    """Ids are placed in URL paths, so accept digits only."""
    text = str(value).strip()
    if not re.fullmatch(r"\d{1,20}", text):
        raise ValueError(f"{name} must be a numeric id")
    return text


def _ids(soup: BeautifulSoup, pattern: str) -> set[str]:
    found = set()
    for el in soup.find_all(href=True):
        m = re.search(pattern, el["href"])
        if m:
            found.add(m.group(1))
    return found


def _strip_meta(fields: Fields) -> Fields:
    return [(n, v) for n, v in fields if n not in ("_method", "authenticity_token", "utf8", "commit")]


class Writer:
    def __init__(self, svc: ManageBac) -> None:
        self.svc = svc
        self.client = svc.client

    async def execute(self, plan: Plan) -> dict:
        if plan.custom is not None:
            return await plan.custom()
        resp = await self.client.send_form(
            plan.method, plan.path, plan.fields, token=plan.token, referer=plan.referer, files=plan.files, xhr=plan.xhr
        )
        result = forms.interpret(resp)
        if not result.ok:
            raise UpstreamError("ManageBac rejected the change: " + "; ".join(result.errors))
        self.svc.cache = type(self.svc.cache)()
        out = {"done": True, "action": plan.action}
        if plan.after is not None:
            # The change is already saved; a failed lookup of the new id must not look like a failed write.
            try:
                out.update(await plan.after(result))
            except Exception:  # noqa: BLE001
                out["note"] = "The change was saved, but its new id could not be looked up. Check before retrying."
        return out

    async def _form(self, page: str, action: str):
        soup, _ = await self.client.get_page(page)
        form = forms.find_form(soup, action)
        if form is None:
            raise AccessDeniedError(f"No editable form found at {page}. The item may not exist or is not editable.")
        return soup, form

    # -- notifications -------------------------------------------------------

    async def _hub_put(self, path: str, payload: dict | None = None) -> None:
        cfg = await self.svc._hub()
        headers = {"Authorization": f"Bearer {cfg['token']}", "Accept": "application/json"}
        async with httpx.AsyncClient(base_url=cfg["endpoint"], timeout=20.0, headers=headers) as hub:
            resp = await hub.put(f"/api/frontend/v2/{path}", json=payload)
            if resp.status_code == 401:
                raise UpstreamError("The notifications service rejected the session; nothing was changed. Try again.")
            if resp.status_code >= 400:
                raise UpstreamError(f"Notifications service returned HTTP {resp.status_code}")

    async def plan_notification(self, notification_id: str, action: str) -> Plan:
        if action not in NOTIFICATION_ACTIONS:
            raise ValueError(f"action must be one of {', '.join(NOTIFICATION_ACTIONS)}")
        nid = _id(notification_id, "notification_id")
        note = await self.svc.get_notification(nid)

        label = {"read": "Mark as read", "unread": "Mark as unread", "star": "Star", "unstar": "Unstar"}[action]

        async def run() -> dict:
            await self._hub_put(f"notifications/{nid}/{action}")
            return {"done": True, "action": f"{label}: notification {nid}"}

        return Plan(
            action=f"{label}: notification {nid}",
            details={"notification_id": nid, "title": note.get("title"), "currently_read": note.get("read")},
            custom=run,
        )

    async def plan_mark_all_read(self) -> Plan:
        data = await self.svc.notifications("unread", 1, 1)

        async def run() -> dict:
            await self._hub_put("notifications/mark_as_read", {"ids": "all"})
            return {"done": True, "action": "Marked all notifications as read", "were_unread": data.get("unread_count")}

        return Plan(
            action="Mark ALL notifications as read",
            details={"unread_count": data.get("unread_count"), "note": "This cannot be undone in bulk."},
            custom=run,
        )

    # -- personal calendar events ---------------------------------------------

    @staticmethod
    def _event_fields(
        fields: Fields,
        form,
        *,
        name: str | None,
        day: date | None,
        time: str | None,
        duration_minutes: int | None,
        all_day: bool | None,
        location: str | None,
        notes: str | None,
    ) -> tuple[Fields, dict]:
        shown: dict[str, Any] = {}
        if name is not None:
            if not name.strip():
                raise ValueError("name must not be empty")
            fields = forms.set_field(fields, "event[name]", name.strip())
            shown["name"] = name.strip()
        if location is not None:
            fields = forms.set_field(fields, "event[location]", location)
            shown["location"] = location
        if notes is not None:
            fields = forms.set_field(fields, "event[notes]", to_html(notes))
            shown["notes"] = notes
        if day is not None:
            fields = forms.set_field(fields, "event[start_at]", long_date(day))
            fields = forms.set_field(fields, "event[start_at(1i)]", str(day.year))
            fields = forms.set_field(fields, "event[start_at(2i)]", str(day.month))
            fields = forms.set_field(fields, "event[start_at(3i)]", str(day.day))
            shown["date"] = day.isoformat()
        if time is not None:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", time.strip())
            if not m or int(m.group(1)) > 23 or int(m.group(2)) % 5 or int(m.group(2)) > 55:
                raise ValueError("time must be HH:MM (24h) with minutes in steps of 5")
            fields = forms.set_field(fields, "event[start_at(4i)]", f"{int(m.group(1)):02d}")
            fields = forms.set_field(fields, "event[start_at(5i)]", m.group(2))
            shown["time"] = f"{int(m.group(1)):02d}:{m.group(2)}"
        if all_day is not None:
            fields = forms.set_field(fields, "event[all_day]", "1" if all_day else None)
            shown["all_day"] = all_day
        is_all_day = any(n == "event[all_day]" and v == "1" for n, v in fields)
        durations = [v for n, v in fields if n == "event[duration]"]
        options = [int(v) for v, _ in forms.select_options(form, "event[duration]") if v.isdigit()]
        allowed = [o for o in options if (o >= 86400) == is_all_day]
        if duration_minutes is not None:
            seconds = duration_minutes * 60
            if seconds not in allowed:
                unit = 1440 if is_all_day else 1
                raise ValueError(
                    f"duration_minutes must be one of {', '.join(str(o // 60) for o in allowed)}"
                    + (" (multiples of 1440 for all-day events)" if unit > 1 else "")
                )
            chosen = str(seconds)
            shown["duration_minutes"] = duration_minutes
        else:
            keep = [d for d in durations if d.isdigit() and int(d) in allowed]
            chosen = keep[0] if keep else str(allowed[0] if allowed else 3600)
        fields = forms.set_field(fields, "event[duration]", chosen)
        return fields, shown

    async def plan_create_event(
        self,
        name: str,
        day: date,
        time: str | None = None,
        duration_minutes: int | None = None,
        all_day: bool = False,
        location: str | None = None,
        notes: str | None = None,
    ) -> Plan:
        soup, form = await self._form("/student/events/new", "/student/events")
        fields, shown = self._event_fields(
            _strip_meta(forms.form_defaults(form)),
            form,
            name=name,
            day=day,
            time=time or ("00:00" if all_day else "09:00"),
            duration_minutes=duration_minutes if duration_minutes is not None else (1440 if all_day else 60),
            all_day=all_day,
            location=location,
            notes=notes,
        )

        async def after(res: WriteResult) -> dict:
            m = re.search(r"/events/(\d+)", res.redirect or "")
            return {"event_id": m.group(1) if m else None}

        return Plan(
            action="Create a private calendar event",
            details=shown,
            path="/student/events",
            fields=[*fields, ("commit", "Add Event")],
            token=forms.csrf_token(soup, form),
            referer="/student/events/new",
            after=after,
        )

    async def plan_update_event(self, event_id: str, **changes: Any) -> Plan:
        eid = _id(event_id, "event_id")
        soup, form = await self._form(f"/student/events/{eid}/edit", f"/student/events/{eid}")
        fields, shown = self._event_fields(_strip_meta(forms.form_defaults(form)), form, **changes)
        if not shown:
            raise ValueError("Nothing to change; pass at least one field.")
        return Plan(
            action=f"Update private calendar event {eid}",
            details={"event_id": eid, "changes": shown},
            method="PATCH",
            path=f"/student/events/{eid}",
            fields=[*fields, ("commit", "Save Changes")],
            token=forms.csrf_token(soup, form),
            referer=f"/student/events/{eid}/edit",
        )

    async def plan_delete_event(self, event_id: str) -> Plan:
        eid = _id(event_id, "event_id")
        soup, _ = await self.client.get_page(f"/student/events/{eid}")
        link = soup.select_one(f"a[data-method='delete'][href$='/student/events/{eid}']")
        if link is None:
            raise AccessDeniedError("Only personal events you created can be deleted.")
        title = soup.select_one("main h3, main .title, main strong")
        return Plan(
            action=f"Delete private calendar event {eid}",
            details={"event_id": eid, "title": forms.clean(title.get_text(" ", strip=True)) if title else None},
            method="DELETE",
            path=f"/student/events/{eid}",
            token=forms.csrf_token(soup),
            referer=f"/student/events/{eid}",
        )

    # -- CAS experiences -----------------------------------------------------

    @staticmethod
    def _cas_fields(fields: Fields, form, args: dict[str, Any]) -> tuple[Fields, dict]:
        shown: dict[str, Any] = {}

        def put(key: str, value: Any, label: str | None = None, display: Any = None) -> None:
            nonlocal fields
            fields = forms.set_field(fields, f"cas_activity[{key}]", value)
            shown[label or key] = value if display is None else display

        if args.get("name") is not None:
            if not args["name"].strip():
                raise ValueError("name must not be empty")
            put("name", args["name"].strip())
        if args.get("description") is not None:
            put("notes", to_html(args["description"]), "description", args["description"])
        for key in ("start_date", "end_date"):
            if args.get(key) is not None:
                put(key, long_date(args[key]), key, args[key].isoformat())
        if args.get("strands") is not None:
            unknown = set(args["strands"]) - set(STRANDS)
            if unknown:
                raise ValueError(f"Unknown strand(s) {sorted(unknown)}; use creativity, activity, service")
            for strand, key in STRANDS.items():
                fields = forms.set_field(fields, f"cas_activity[{key}]", "1" if strand in args["strands"] else None)
            shown["strands"] = list(args["strands"])
        for strand, key in STRANDS.items():
            hours = args.get(f"{strand}_hours")
            if hours is not None:
                if hours < 0:
                    raise ValueError("hours must not be negative")
                put(f"{key}_hours", f"{float(hours):g}", f"{strand}_hours", hours)
        if args.get("cas_project") is not None:
            put("cas_project", "1" if args["cas_project"] else None, "cas_project", args["cas_project"])
        if args.get("approaches") is not None:
            unknown = set(args["approaches"]) - set(APPROACHES)
            if unknown:
                raise ValueError(f"Unknown approach(es) {sorted(unknown)}; use {', '.join(APPROACHES)}")
            for name, key in APPROACHES.items():
                fields = forms.set_field(fields, f"cas_activity[{key}]", "1" if name in args["approaches"] else None)
            shown["approaches"] = list(args["approaches"])
        if args.get("service_type") is not None:
            if args["service_type"] not in SERVICE_TYPES:
                raise ValueError(f"service_type must be one of {', '.join(SERVICE_TYPES)}")
            put("service_action_type", SERVICE_TYPES[args["service_type"]], "service_type", args["service_type"])
        if args.get("learning_outcomes") is not None:
            options = forms.checkbox_options(form, "cas_activity[learning_outcome_ids][]")
            values = forms.match_choices(args["learning_outcomes"], options, "learning outcome")
            fields = forms.set_field(fields, "cas_activity[learning_outcome_ids][]", values)
            shown["learning_outcomes"] = [label for label, v in options.items() if v in values]
        for key in ("supervisor_name", "supervisor_title", "supervisor_email", "supervisor_contact_number"):
            if args.get(key) is not None:
                put(key, args[key])
        return fields, shown

    async def plan_create_cas(self, **args: Any) -> Plan:
        if not args.get("strands"):
            raise ValueError("Pick at least one strand: creativity, activity or service")
        soup, form = await self._form("/student/ib/activity/cas/new", "/student/ib/activity/cas")
        fields, shown = self._cas_fields(_strip_meta(forms.form_defaults(form)), form, args)
        before = {e["id"] for e in (await self.svc.cas())["experiences"]}

        async def after(res: WriteResult) -> dict:
            now = (await self.svc.cas())["experiences"]
            new = [e["id"] for e in now if e["id"] not in before]
            return {"experience_id": new[0] if len(new) == 1 else None}

        return Plan(
            action="Create a CAS experience",
            details=shown,
            path="/student/ib/activity/cas",
            fields=[*fields, ("commit", "Add CAS Experience")],
            token=forms.csrf_token(soup, form),
            referer="/student/ib/activity/cas/new",
            xhr=False,
            after=after,
        )

    async def plan_update_cas(self, experience_id: str, **args: Any) -> Plan:
        xid = _id(experience_id, "experience_id")
        soup, form = await self._form(f"/student/ib/activity/cas/{xid}/edit", f"/student/ib/activity/cas/{xid}")
        fields, shown = self._cas_fields(_strip_meta(forms.form_defaults(form)), form, args)
        if not shown:
            raise ValueError("Nothing to change; pass at least one field.")
        return Plan(
            action=f"Update CAS experience {xid}",
            details={"experience_id": xid, "changes": shown},
            method="PATCH",
            path=f"/student/ib/activity/cas/{xid}",
            fields=[*fields, ("commit", "Save Changes")],
            token=forms.csrf_token(soup, form),
            referer=f"/student/ib/activity/cas/{xid}/edit",
            xhr=form.get("data-remote") is not None,
        )

    async def plan_delete_cas(self, experience_id: str) -> Plan:
        xid = _id(experience_id, "experience_id")
        exp = await self.svc.cas_experience(xid)
        soup, _ = await self.client.get_page(f"/student/ib/activity/cas/{xid}")
        if soup.select_one("a[data-method='delete'][data-keyword]") is None:
            raise AccessDeniedError("This CAS experience cannot be deleted from your account.")
        return Plan(
            action=f"Delete CAS experience {xid} with all its reflections and comments",
            details={"experience_id": xid, "title": exp.get("title"), "status": exp.get("status")},
            method="DELETE",
            path=f"/student/ib/activity/cas/{xid}",
            token=forms.csrf_token(soup),
            referer=f"/student/ib/activity/cas/{xid}",
        )

    # -- CAS reflections ---------------------------------------------------------

    async def _reflection_ids(self, xid: str) -> set[str]:
        soup, _ = await self.client.get_page(f"/student/ib/activity/cas/{xid}/reflections")
        return _ids(soup, rf"/cas/{xid}/reflections/(\d+)(?:/edit)?$")

    async def plan_add_reflection(
        self,
        experience_id: str,
        kind: str = "journal",
        text: str | None = None,
        url: str | None = None,
        file_path: str | None = None,
        learning_outcomes: list[str] | None = None,
        photos: list[dict[str, Any]] | None = None,
    ) -> Plan:
        xid = _id(experience_id, "experience_id")
        if kind not in REFLECTION_KINDS:
            raise ValueError(f"kind must be one of {', '.join(REFLECTION_KINDS)}")
        soup, form = await self._form(
            f"/student/ib/activity/cas/{xid}/reflections/new", f"/student/ib/activity/cas/{xid}/reflections"
        )
        fields: Fields = [("type", REFLECTION_KINDS[kind])]
        shown: dict[str, Any] = {"experience_id": xid, "kind": kind}
        files = None
        if kind == "journal":
            if not (text and text.strip()):
                raise ValueError("text is required for a journal reflection")
            fields.append(("evidence[body]", to_html(text)))
            shown["text"] = text
        elif kind in ("website", "video"):
            if not (url and re.match(r"^https?://", url)):
                raise ValueError("url (http/https) is required for website and video evidence")
            fields.append(("evidence[url]", url))
            shown["url"] = url
        elif kind == "file":
            if not file_path:
                raise ValueError("file_path is required for file evidence")
            name, data, ctype = _local_file(file_path)
            files = [("evidence[asset_attributes][file]", (name, data, ctype))]
            shown["file"] = {"name": name, "path": str(Path(file_path).expanduser().resolve()), "bytes": len(data)}
        else:
            if not photos:
                raise ValueError("photos (a list of {path, caption}) is required for photo evidence")
            if len(photos) > MAX_PHOTOS:
                raise ValueError(f"At most {MAX_PHOTOS} photos per entry")
            files, listed, total = [], [], 0
            for i, photo in enumerate(photos):
                name, data, ctype = _local_file(photo["path"], image=True)
                total += len(data)
                if total > MAX_PHOTO_TOTAL:
                    raise ValueError("Photos together are larger than ManageBac's 500 MB limit")
                files.append((f"evidence[photos_attributes][{i}][file]", (name, data, ctype)))
                caption = (photo.get("caption") or "").strip()
                fields.append((f"evidence[photos_attributes][{i}][caption]", caption))
                listed.append(
                    {
                        "name": name,
                        "path": str(Path(photo["path"]).expanduser().resolve()),
                        "bytes": len(data),
                        "caption": caption or None,
                    }
                )
            shown["photos"] = listed
        if learning_outcomes:
            options = forms.checkbox_options(form, "evidence[learning_outcome_ids][]")
            if not options:
                raise ValueError("This experience has no learning outcomes to tag.")
            values = forms.match_choices(learning_outcomes, options, "learning outcome")
            fields += [("evidence[learning_outcome_ids][]", "")] + [
                ("evidence[learning_outcome_ids][]", v) for v in values
            ]
            shown["learning_outcomes"] = [label for label, v in options.items() if v in values]
        before = await self._reflection_ids(xid)

        async def after(res: WriteResult) -> dict:
            new = sorted((await self._reflection_ids(xid)) - before)
            return {"reflection_id": new[0] if len(new) == 1 else None}

        return Plan(
            action=f"Add a {kind} reflection to CAS experience {xid}",
            details=shown,
            path=f"/student/ib/activity/cas/{xid}/reflections",
            fields=[*fields, ("commit", "Add Entry")],
            token=forms.csrf_token(soup, form),
            referer=f"/student/ib/activity/cas/{xid}/reflections/new",
            files=files,
            after=after,
        )

    async def plan_update_reflection(
        self,
        experience_id: str,
        reflection_id: str,
        text: str | None = None,
        learning_outcomes: list[str] | None = None,
    ) -> Plan:
        xid, rid = _id(experience_id, "experience_id"), _id(reflection_id, "reflection_id")
        base = f"/student/ib/activity/cas/{xid}/reflections/{rid}"
        soup, form = await self._form(f"{base}/edit", base)
        fields = _strip_meta(forms.form_defaults(form))
        shown: dict[str, Any] = {}
        if text is not None:
            if not text.strip():
                raise ValueError("text must not be empty")
            fields = forms.set_field(fields, "evidence[body]", to_html(text))
            shown["text"] = text
        if learning_outcomes is not None:
            options = forms.checkbox_options(form, "evidence[learning_outcome_ids][]")
            values = forms.match_choices(learning_outcomes, options, "learning outcome")
            fields = forms.set_field(fields, "evidence[learning_outcome_ids][]", values)
            shown["learning_outcomes"] = [label for label, v in options.items() if v in values]
        if not shown:
            raise ValueError("Nothing to change; pass text and/or learning_outcomes.")
        return Plan(
            action=f"Update reflection {rid} on CAS experience {xid}",
            details={"experience_id": xid, "reflection_id": rid, "changes": shown},
            method="PATCH",
            path=base,
            fields=[*fields, ("commit", "Save Changes")],
            token=forms.csrf_token(soup, form),
            referer=f"{base}/edit",
        )

    async def plan_delete_reflection(self, experience_id: str, reflection_id: str) -> Plan:
        xid, rid = _id(experience_id, "experience_id"), _id(reflection_id, "reflection_id")
        base = f"/student/ib/activity/cas/{xid}/reflections/{rid}"
        soup, _ = await self.client.get_page(f"/student/ib/activity/cas/{xid}/reflections")
        if soup.select_one(f"a[data-method='delete'][href$='{base}']") is None:
            raise NotFoundError(f"Reflection {rid} not found on experience {xid}, or it cannot be deleted.")
        return Plan(
            action=f"Delete reflection {rid} from CAS experience {xid}",
            details={"experience_id": xid, "reflection_id": rid},
            method="DELETE",
            path=base,
            token=forms.csrf_token(soup),
            referer=f"/student/ib/activity/cas/{xid}/reflections",
        )

    # -- CAS comments ------------------------------------------------------------

    async def plan_add_cas_comment(self, experience_id: str, text: str) -> Plan:
        xid = _id(experience_id, "experience_id")
        if not text.strip():
            raise ValueError("text must not be empty")
        soup, form = await self._form(f"/student/ib/activity/cas/{xid}", f"/student/ib/activity/cas/{xid}/notes")
        before = _ids(soup, rf"/cas/{xid}/notes/(\d+)$")

        async def after(res: WriteResult) -> dict:
            page, _ = await self.client.get_page(f"/student/ib/activity/cas/{xid}")
            new = sorted(_ids(page, rf"/cas/{xid}/notes/(\d+)$") - before)
            return {"comment_id": new[0] if len(new) == 1 else None}

        return Plan(
            action=f"Post a comment on CAS experience {xid} (visible to your CAS advisor/coordinator)",
            details={"experience_id": xid, "text": text},
            path=f"/student/ib/activity/cas/{xid}/notes",
            fields=[("comment[body]", to_html(text)), ("commit", "Comment")],
            token=forms.csrf_token(soup, form),
            referer=f"/student/ib/activity/cas/{xid}",
            after=after,
        )

    async def plan_delete_cas_comment(self, experience_id: str, comment_id: str) -> Plan:
        xid, cid = _id(experience_id, "experience_id"), _id(comment_id, "comment_id")
        path = f"/student/ib/activity/cas/{xid}/notes/{cid}"
        soup, _ = await self.client.get_page(f"/student/ib/activity/cas/{xid}")
        if soup.select_one(f"a[data-method='delete'][href$='{path}']") is None:
            raise NotFoundError(f"Comment {cid} not found on experience {xid}, or it is not yours to delete.")
        return Plan(
            action=f"Delete comment {cid} from CAS experience {xid}",
            details={"experience_id": xid, "comment_id": cid},
            method="DELETE",
            path=path,
            token=forms.csrf_token(soup),
            referer=f"/student/ib/activity/cas/{xid}",
        )
