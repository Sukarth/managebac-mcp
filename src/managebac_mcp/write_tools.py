"""Opt-in write tools. Registered only when writes are enabled; every change needs a preview and a confirmation."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from .writes import Plan, Writer

CONFIRM_TTL = 600.0

NOTIFY = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
CREATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True)
UPDATE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True)
DELETE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True)

Code = Annotated[
    str | None,
    Field(
        description="Leave empty to get a preview. To apply, pass the code from the preview with identical arguments."
    ),
]
ExperienceId = Annotated[str, Field(description="CAS experience id from get_cas")]
Strand = Literal["creativity", "activity", "service"]
Approach = Literal["ongoing", "school_based", "community_based", "individual"]
Hours = Annotated[float | None, Field(ge=0, le=1000)]
Outcomes = Annotated[
    list[str] | None,
    Field(description="Learning outcome names, e.g. 'Initiative & Planning' (partial names work)"),
]


class Photo(BaseModel):
    path: str = Field(description="Local JPEG, PNG or GIF file")
    caption: str | None = None


class Approve(BaseModel):
    approve: bool = Field(description="Allow this change on ManageBac?")


class Confirmations:
    """One-time codes binding a preview to the exact arguments that may then be executed."""

    def __init__(self, ttl: float = CONFIRM_TTL) -> None:
        self.ttl = ttl
        self._pending: dict[str, tuple[float, str]] = {}

    @staticmethod
    def key(tool: str, args: dict[str, Any]) -> str:
        return tool + json.dumps(args, sort_keys=True, default=str)

    def issue(self, key: str) -> str:
        now = time.monotonic()
        self._pending = {c: v for c, v in self._pending.items() if v[0] > now}
        code = secrets.token_hex(4)
        self._pending[code] = (now + self.ttl, key)
        return code

    def consume(self, code: str, key: str) -> bool:
        entry = self._pending.pop(code.strip(), None)
        return bool(entry and entry[0] > time.monotonic() and secrets.compare_digest(entry[1], key))


confirmations = Confirmations()


def _date(value: str | None, name: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ToolError(f"Invalid {name} {value!r}; use YYYY-MM-DD") from exc


def _supports_form_elicitation(ctx: Context) -> bool:
    try:
        caps = ctx.client_capabilities
    except Exception:  # noqa: BLE001
        return False
    el = caps.elicitation if caps else None
    return bool(el is not None and (el.form is not None or el.url is None))


def register_write_tools(mcp: MCPServer, run: Callable[[Callable[[Any], Awaitable[Any]]], Awaitable[Any]]) -> None:
    """Add the write tools to `mcp`. `run` executes a service callback with error translation."""

    async def flow(
        ctx: Context, tool: str, args: dict[str, Any], code: str | None, plan: Callable[[Writer], Awaitable[Plan]]
    ) -> dict:
        key = Confirmations.key(tool, args)
        if not code:
            p: Plan = await run(lambda s: plan(Writer(s)))
            return {
                "status": "preview",
                "action": p.action,
                "details": p.details,
                "confirmation_code": confirmations.issue(key),
                "expires_in_seconds": int(confirmations.ttl),
                "next_step": (
                    "Nothing has been changed yet. Show this preview to the user and ask them to approve it. "
                    "Only if they agree, call this tool again with exactly the same arguments plus confirmation_code."
                ),
            }
        if not confirmations.consume(code, key):
            raise ToolError(
                "Invalid or expired confirmation code, or the arguments differ from the preview. "
                "Call again without confirmation_code to get a fresh preview."
            )

        async def execute(s: Any) -> dict:
            writer = Writer(s)
            p = await plan(writer)
            if _supports_form_elicitation(ctx):
                answer = await ctx.elicit(f"ManageBac: {p.action}\n{json.dumps(p.details, default=str)}", Approve)
                if answer.action != "accept" or not getattr(answer.data, "approve", False):
                    return {"done": False, "status": "cancelled", "message": "The user did not approve the change."}
            return await writer.execute(p)

        return await run(execute)

    # -- notifications ----------------------------------------------------------

    @mcp.tool(annotations=NOTIFY)
    async def update_notification(
        ctx: Context,
        notification_id: Annotated[str, Field(description="Notification id from list_notifications")],
        action: Literal["read", "unread", "star", "unstar"],
        confirmation_code: Code = None,
    ) -> dict:
        """Mark one notification as read or unread, or star/unstar it. Two steps: preview, then confirm."""
        args = {"notification_id": notification_id, "action": action}
        return await flow(
            ctx, "update_notification", args, confirmation_code, lambda w: w.plan_notification(notification_id, action)
        )

    @mcp.tool(annotations=NOTIFY)
    async def mark_all_notifications_read(ctx: Context, confirmation_code: Code = None) -> dict:
        """Mark every notification as read. Two steps: preview (shows the unread count), then confirm."""
        return await flow(ctx, "mark_all_notifications_read", {}, confirmation_code, lambda w: w.plan_mark_all_read())

    # -- personal calendar events -------------------------------------------------

    @mcp.tool(annotations=CREATE)
    async def create_calendar_event(
        ctx: Context,
        name: str,
        date: Annotated[str, Field(description="YYYY-MM-DD")],
        time: Annotated[str | None, Field(description="Start time HH:MM (24h, 5-minute steps); default 09:00")] = None,
        duration_minutes: Annotated[
            int | None, Field(description="30-minute steps for timed events; multiples of 1440 for all-day events")
        ] = None,
        all_day: bool = False,
        location: str | None = None,
        notes: Annotated[str | None, Field(description="Plain text or HTML")] = None,
        confirmation_code: Code = None,
    ) -> dict:
        """Add a private event to your personal ManageBac calendar (only you can see it). Preview, then confirm."""
        day = _date(date, "date")
        args = dict(
            name=name,
            date=date,
            time=time,
            duration_minutes=duration_minutes,
            all_day=all_day,
            location=location,
            notes=notes,
        )
        return await flow(
            ctx,
            "create_calendar_event",
            args,
            confirmation_code,
            lambda w: w.plan_create_event(name, day, time, duration_minutes, all_day, location, notes),
        )

    @mcp.tool(annotations=UPDATE)
    async def update_calendar_event(
        ctx: Context,
        event_id: Annotated[str, Field(description="Personal event id (from get_calendar or create_calendar_event)")],
        name: str | None = None,
        date: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        time: Annotated[str | None, Field(description="HH:MM (24h, 5-minute steps)")] = None,
        duration_minutes: int | None = None,
        all_day: bool | None = None,
        location: str | None = None,
        notes: str | None = None,
        confirmation_code: Code = None,
    ) -> dict:
        """Change fields of one of your personal calendar events. Only the fields you pass are changed."""
        day = _date(date, "date")
        args = dict(
            event_id=event_id,
            name=name,
            date=date,
            time=time,
            duration_minutes=duration_minutes,
            all_day=all_day,
            location=location,
            notes=notes,
        )
        return await flow(
            ctx,
            "update_calendar_event",
            args,
            confirmation_code,
            lambda w: w.plan_update_event(
                event_id,
                name=name,
                day=day,
                time=time,
                duration_minutes=duration_minutes,
                all_day=all_day,
                location=location,
                notes=notes,
            ),
        )

    @mcp.tool(annotations=DELETE)
    async def delete_calendar_event(ctx: Context, event_id: str, confirmation_code: Code = None) -> dict:
        """Delete one of your personal calendar events (school events cannot be deleted). Preview, then confirm."""
        return await flow(
            ctx,
            "delete_calendar_event",
            {"event_id": event_id},
            confirmation_code,
            lambda w: w.plan_delete_event(event_id),
        )

    # -- CAS experiences ----------------------------------------------------------

    def cas_args(
        name, description, start_date, end_date, strands, creativity_hours, activity_hours, service_hours,
        cas_project, approaches, service_type, learning_outcomes, supervisor_name, supervisor_title,
        supervisor_email, supervisor_phone,
    ) -> dict[str, Any]:  # fmt: skip
        return {
            "name": name,
            "description": description,
            "start_date": _date(start_date, "start_date"),
            "end_date": _date(end_date, "end_date"),
            "strands": strands,
            "creativity_hours": creativity_hours,
            "activity_hours": activity_hours,
            "service_hours": service_hours,
            "cas_project": cas_project,
            "approaches": approaches,
            "service_type": service_type,
            "learning_outcomes": learning_outcomes,
            "supervisor_name": supervisor_name,
            "supervisor_title": supervisor_title,
            "supervisor_email": supervisor_email,
            "supervisor_contact_number": supervisor_phone,
        }

    @mcp.tool(annotations=CREATE)
    async def create_cas_experience(
        ctx: Context,
        name: str,
        strands: Annotated[list[Strand], Field(min_length=1)],
        start_date: Annotated[str | None, Field(description="YYYY-MM-DD (default today)")] = None,
        end_date: Annotated[str | None, Field(description="YYYY-MM-DD (default today)")] = None,
        description: Annotated[str | None, Field(description="Description and goals (plain text or HTML)")] = None,
        creativity_hours: Hours = None,
        activity_hours: Hours = None,
        service_hours: Hours = None,
        cas_project: bool | None = None,
        approaches: list[Approach] | None = None,
        service_type: Literal["direct", "indirect", "advocacy", "research"] | None = None,
        learning_outcomes: Outcomes = None,
        supervisor_name: str | None = None,
        supervisor_title: str | None = None,
        supervisor_email: str | None = None,
        supervisor_phone: str | None = None,
        confirmation_code: Code = None,
    ) -> dict:
        """Create a new CAS experience (your CAS coordinator/advisor will see it). Preview, then confirm."""
        values = cas_args(
            name, description, start_date, end_date, strands, creativity_hours, activity_hours, service_hours,
            cas_project, approaches, service_type, learning_outcomes, supervisor_name, supervisor_title,
            supervisor_email, supervisor_phone,
        )  # fmt: skip
        return await flow(
            ctx, "create_cas_experience", values, confirmation_code, lambda w: w.plan_create_cas(**values)
        )

    @mcp.tool(annotations=UPDATE)
    async def update_cas_experience(
        ctx: Context,
        experience_id: ExperienceId,
        name: str | None = None,
        strands: list[Strand] | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        description: str | None = None,
        creativity_hours: Hours = None,
        activity_hours: Hours = None,
        service_hours: Hours = None,
        cas_project: bool | None = None,
        approaches: list[Approach] | None = None,
        service_type: Literal["direct", "indirect", "advocacy", "research"] | None = None,
        learning_outcomes: Outcomes = None,
        supervisor_name: str | None = None,
        supervisor_title: str | None = None,
        supervisor_email: str | None = None,
        supervisor_phone: str | None = None,
        confirmation_code: Code = None,
    ) -> dict:
        """Change fields of a CAS experience. Only the fields you pass are changed; lists replace the current selection."""
        values = cas_args(
            name, description, start_date, end_date, strands, creativity_hours, activity_hours, service_hours,
            cas_project, approaches, service_type, learning_outcomes, supervisor_name, supervisor_title,
            supervisor_email, supervisor_phone,
        )  # fmt: skip
        return await flow(
            ctx,
            "update_cas_experience",
            {"experience_id": experience_id, **values},
            confirmation_code,
            lambda w: w.plan_update_cas(experience_id, **values),
        )

    @mcp.tool(annotations=DELETE)
    async def delete_cas_experience(ctx: Context, experience_id: ExperienceId, confirmation_code: Code = None) -> dict:
        """Delete a CAS experience together with all its reflections and comments. Preview, then confirm."""
        return await flow(
            ctx,
            "delete_cas_experience",
            {"experience_id": experience_id},
            confirmation_code,
            lambda w: w.plan_delete_cas(experience_id),
        )

    # -- CAS reflections and comments ---------------------------------------------------

    @mcp.tool(annotations=CREATE)
    async def add_cas_reflection(
        ctx: Context,
        experience_id: ExperienceId,
        kind: Literal["journal", "website", "video", "file", "photos"] = "journal",
        text: Annotated[
            str | None,
            Field(description="Reflection text for kind=journal (plain text with links auto-linked, or HTML)"),
        ] = None,
        url: Annotated[
            str | None, Field(description="Link for kind=website, or a YouTube/Vimeo/Dailymotion link for kind=video")
        ] = None,
        file_path: Annotated[
            str | None, Field(description="Local file of any type to upload for kind=file (max 100 MB)")
        ] = None,
        photos: Annotated[
            list[Photo] | None,
            Field(description="For kind=photos: up to 20 local JPEG/PNG/GIF files, each with an optional caption"),
        ] = None,
        learning_outcomes: Outcomes = None,
        confirmation_code: Code = None,
    ) -> dict:
        """Add a reflection or evidence entry to a CAS experience: journal text, website link, video link,
        an uploaded file, or a photo album. Preview, then confirm."""
        photo_list = [p.model_dump() for p in photos] if photos else None
        args = dict(
            experience_id=experience_id,
            kind=kind,
            text=text,
            url=url,
            file_path=file_path,
            photos=photo_list,
            learning_outcomes=learning_outcomes,
        )
        return await flow(
            ctx,
            "add_cas_reflection",
            args,
            confirmation_code,
            lambda w: w.plan_add_reflection(
                experience_id, kind, text, url, file_path, learning_outcomes, photos=photo_list
            ),
        )

    @mcp.tool(annotations=UPDATE)
    async def update_cas_reflection(
        ctx: Context,
        experience_id: ExperienceId,
        reflection_id: str,
        text: str | None = None,
        learning_outcomes: Outcomes = None,
        confirmation_code: Code = None,
    ) -> dict:
        """Edit the text and/or learning outcomes of a CAS reflection. Preview, then confirm."""
        args = dict(
            experience_id=experience_id, reflection_id=reflection_id, text=text, learning_outcomes=learning_outcomes
        )
        return await flow(
            ctx,
            "update_cas_reflection",
            args,
            confirmation_code,
            lambda w: w.plan_update_reflection(experience_id, reflection_id, text, learning_outcomes),
        )

    @mcp.tool(annotations=DELETE)
    async def delete_cas_reflection(
        ctx: Context, experience_id: ExperienceId, reflection_id: str, confirmation_code: Code = None
    ) -> dict:
        """Delete a reflection or evidence entry from a CAS experience. Preview, then confirm."""
        args = {"experience_id": experience_id, "reflection_id": reflection_id}
        return await flow(
            ctx,
            "delete_cas_reflection",
            args,
            confirmation_code,
            lambda w: w.plan_delete_reflection(experience_id, reflection_id),
        )

    @mcp.tool(annotations=CREATE)
    async def add_cas_comment(
        ctx: Context,
        experience_id: ExperienceId,
        text: Annotated[str, Field(min_length=1, description="Comment text (plain text or HTML)")],
        confirmation_code: Code = None,
    ) -> dict:
        """Post a comment on a CAS experience; your CAS advisor/coordinator can see it. Preview, then confirm."""
        args = {"experience_id": experience_id, "text": text}
        return await flow(
            ctx, "add_cas_comment", args, confirmation_code, lambda w: w.plan_add_cas_comment(experience_id, text)
        )

    @mcp.tool(annotations=DELETE)
    async def delete_cas_comment(
        ctx: Context, experience_id: ExperienceId, comment_id: str, confirmation_code: Code = None
    ) -> dict:
        """Delete one of your own comments on a CAS experience. Preview, then confirm."""
        args = {"experience_id": experience_id, "comment_id": comment_id}
        return await flow(
            ctx,
            "delete_cas_comment",
            args,
            confirmation_code,
            lambda w: w.plan_delete_cas_comment(experience_id, comment_id),
        )
