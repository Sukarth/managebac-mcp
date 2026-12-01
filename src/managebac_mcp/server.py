"""MCP server exposing ManageBac tools (read-only unless writes are explicitly enabled)."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import webbrowser
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import __version__
from .client import Credentials, ManageBacClient
from .credentials import resolve_credentials
from .errors import AuthenticationError, ConfigurationError, CredentialsRejected, ManageBacError
from .service import ManageBac
from .setup_page import SetupSession

log = logging.getLogger(__name__)
# Request URLs can carry signed links and one-time login tokens; keep them out of client logs.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

INSTRUCTIONS = """\
Access to the user's ManageBac account (classes, tasks and deadlines, calendar, notifications,
files, units, discussions, grades, CAS, Extended Essay / TOK, timetable, profile). Read-only unless the
user enabled the write tools.

Tips:
- Start with `list_classes` or `list_tasks`; most tools take a class_id from there.
- Dates are in the school's timezone. `get_calendar` accepts ISO dates (YYYY-MM-DD).
- Use `read_file` to read class files as text, `get_task` for full task details and submissions.
- If credentials are missing, call `managebac_setup`; it opens a local sign-in page so the password
  never passes through the conversation.
- `read_page` returns the text of any ManageBac student page when no dedicated tool covers it.
- Write tools (only present when the user enabled them) never change anything on the first call: they
  return a preview and a confirmation_code. Show the preview to the user and only repeat the call with
  the code after the user explicitly approves.
"""

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
LOCAL_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True)

AUTH_COOLDOWN = 600.0


class State:
    """Lazily builds the ManageBac service so the server starts even without credentials."""

    def __init__(self) -> None:
        self._service: ManageBac | None = None
        self._creds: Credentials | None = None
        self._lock = asyncio.Lock()
        self._auth_failure: tuple[float, Credentials, str] | None = None
        self.setup: SetupSession | None = None
        dl = os.environ.get("MANAGEBAC_DOWNLOAD_DIR")
        self.download_dir = Path(dl).expanduser() if dl else None

    async def service(self) -> ManageBac:
        async with self._lock:
            creds, _ = resolve_credentials()
            if self._auth_failure:
                when, failed, message = self._auth_failure
                if failed == creds and time.monotonic() - when < AUTH_COOLDOWN:
                    raise AuthenticationError(
                        f"{message} Paused retries for a few minutes to avoid locking the account. "
                        "Fix the credentials with `managebac_setup` or `managebac-mcp login`."
                    )
                self._auth_failure = None
            if self._service is None or creds != self._creds:
                if self._service is not None:
                    await self._service.client.aclose()
                self._creds = creds
                self._service = ManageBac(ManageBacClient(creds), download_dir=self.download_dir)
            return self._service

    def record_auth_failure(self, message: str) -> None:
        if self._creds is not None:
            self._auth_failure = (time.monotonic(), self._creds, message)

    async def close(self) -> None:
        if self._service is not None:
            await self._service.client.aclose()


state = State()
mcp = MCPServer(
    name="managebac",
    title="ManageBac",
    description="ManageBac access for AI assistants (read-only unless writes are enabled)",
    instructions=INSTRUCTIONS,
    website_url="https://github.com/Sukarth/managebac-mcp",
    version=__version__,
)


async def run(op):
    """Run a service call and translate errors into tool errors with actionable messages."""
    try:
        svc = await state.service()
        return await op(svc)
    except CredentialsRejected as exc:
        # Only a refused password starts the cooldown; an expired session just needs a retry.
        state.record_auth_failure(str(exc))
        raise ToolError(str(exc)) from exc
    except (ConfigurationError, ManageBacError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def _parse_date(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ToolError(f"Invalid date {value!r}; use YYYY-MM-DD") from exc


ClassId = Annotated[str, Field(description="Class id from list_classes")]


# -- account ----------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def managebac_status() -> dict:
    """Check the ManageBac connection: signs in and reports school, role, timezone and which account is used."""
    try:
        _, source = resolve_credentials()
    except ConfigurationError as exc:
        return {"signed_in": False, "problem": str(exc)}
    result = await run(lambda s: s.status())
    return {**result, "credentials_source": source}


@mcp.tool(annotations=LOCAL_WRITE)
async def managebac_setup(ctx: Context) -> dict:
    """Connect or change the ManageBac account.

    Opens a one-time sign-in page on this computer (127.0.0.1). The password is entered there,
    verified with ManageBac and stored in the OS keychain; it never passes through this conversation.
    """
    if state.setup is None or not state.setup.active:
        state.setup = SetupSession().start()
    session = state.setup
    caps = ctx.client_capabilities
    supports_url = bool(caps and caps.elicitation and caps.elicitation.url)
    if supports_url:
        result = await ctx.elicit_url(
            message="Sign in to ManageBac on a local page. Your password stays on this computer.",
            url=session.url,
            elicitation_id=session.token,
        )
        if result.action != "accept":
            return {"connected": False, "message": "Sign-in was cancelled."}
        await asyncio.to_thread(session.done.wait, 600)
        if session.saved:
            try:
                await ctx.session.send_elicit_complete(session.token)
            except Exception:  # noqa: BLE001
                pass
            return {"connected": True, "account": session.saved.email, "school_url": session.saved.base_url}
        return {"connected": False, "message": "The sign-in page timed out. Call managebac_setup again."}

    opened = False
    try:
        opened = webbrowser.open(session.url)
    except Exception:  # noqa: BLE001
        pass
    return {
        "connected": False,
        "setup_url": session.url,
        "browser_opened": opened,
        "message": (
            "Ask the user to open the setup URL in their browser (on this computer) and sign in. "
            "Then call managebac_status to confirm. Alternatively they can run `managebac-mcp login` in a terminal."
        ),
    }


@mcp.tool(annotations=READ)
async def get_profile() -> dict:
    """The signed-in student's profile details, portfolio counts and IB core project links."""
    return await run(lambda s: s.profile())


# -- classes -------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def list_classes() -> list[dict]:
    """All classes the student is enrolled in, with ids, programme, levels (HL/SL) and unit/task counts."""
    return await run(lambda s: s.list_classes())


@mcp.tool(annotations=READ)
async def get_class(class_id: ClassId) -> dict:
    """Class overview: subject, levels, available tabs, teachers (with email) and latest activity."""
    return await run(lambda s: s.get_class(class_id))


@mcp.tool(annotations=READ)
async def get_class_activity(class_id: ClassId, page: Annotated[int, Field(ge=1, le=50)] = 1) -> dict:
    """Recent activity feed of a class (new files, tasks, units, posts), newest first."""
    return await run(lambda s: s.class_activity(class_id, page))


@mcp.tool(annotations=READ)
async def get_class_members(class_id: ClassId) -> dict:
    """Teachers and the student roster of a class."""
    return await run(lambda s: s.class_members(class_id))


# -- tasks ---------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def list_tasks(
    view: Annotated[Literal["upcoming", "past", "overdue"], Field(description="Which list to show")] = "upcoming",
    class_id: Annotated[str | None, Field(description="Only tasks of this class")] = None,
    limit: Annotated[int, Field(ge=1, le=200)] = 50,
) -> dict:
    """Tasks and deadlines across all classes with due date, class, labels and submission status."""
    return await run(lambda s: s.list_tasks(view, class_id=class_id, limit=limit))


@mcp.tool(annotations=READ)
async def get_class_tasks(
    class_id: ClassId,
    term_id: Annotated[str | None, Field(description="Term id from a previous result; defaults to current")] = None,
) -> dict:
    """Every task in one class with status/assessment, completion stats and task category weights."""
    return await run(lambda s: s.class_tasks(class_id, term_id))


@mcp.tool(annotations=READ)
async def get_task(
    task_id: Annotated[str, Field(description="Task or deadline id")],
    class_id: Annotated[str | None, Field(description="Class id (omit for programme deadlines like EE/TOK)")] = None,
) -> dict:
    """Full details of a task or deadline: description, teacher, status, grade/comments, attachments and your submitted files."""
    return await run(lambda s: s.get_task(task_id, class_id))


@mcp.tool(annotations=READ)
async def get_grades(class_id: ClassId, term_id: str | None = None) -> dict:
    """Assessment results for a class: per-task grades/points where published, category weights and completion."""
    return await run(lambda s: s.grades(class_id, term_id))


# -- calendar ------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def get_calendar(
    start: Annotated[str | None, Field(description="Start date YYYY-MM-DD (default today)")] = None,
    end: Annotated[str | None, Field(description="End date YYYY-MM-DD, exclusive (default start + 14 days)")] = None,
    class_id: Annotated[str | None, Field(description="Only this class's calendar")] = None,
) -> dict:
    """Calendar items (tasks, deadlines, events) in a date range, with exact times and types."""

    async def op(s: ManageBac):
        today = await s.today()
        d0 = _parse_date(start, today)
        d1 = _parse_date(end, d0 + timedelta(days=14))
        if d1 <= d0:
            raise ValueError("end must be after start")
        if (d1 - d0).days > 400:
            raise ValueError("Range is limited to 400 days")
        items = await s.events(d0, d1, class_id)
        return {"start": d0.isoformat(), "end": d1.isoformat(), "count": len(items), "events": items}

    return await run(op)


@mcp.tool(annotations=READ)
async def get_timetable(
    week_start: Annotated[str | None, Field(description="Any date in the week, YYYY-MM-DD (default this week)")] = None,
) -> dict:
    """Weekly lesson timetable (period, time, class, teacher, room) if the school publishes timetables."""
    return await run(lambda s: s.timetable(_parse_date(week_start, date.today()) if week_start else None))


# -- notifications -------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def list_notifications(
    kind: Literal["all", "unread", "read", "starred"] = "all",
    page: Annotated[int, Field(ge=1, le=100)] = 1,
    per_page: Annotated[int, Field(ge=1, le=100)] = 20,
    include_body: Annotated[bool, Field(description="Include the full message text")] = False,
) -> dict:
    """Notifications and messages (new files, task updates, digests, comments) with unread count."""
    return await run(lambda s: s.notifications(kind, page, per_page, full=include_body))


@mcp.tool(annotations=READ)
async def get_notification(notification_id: str) -> dict:
    """One notification with its full message text."""
    return await run(lambda s: s.get_notification(notification_id))


# -- files ---------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def list_files(
    class_id: ClassId,
    folder_id: Annotated[str | None, Field(description="Folder id from a previous listing; omit for the root")] = None,
    page: Annotated[int, Field(ge=1, le=100)] = 1,
) -> dict:
    """Files and folders in a class's Files tab (name, size, date, uploader)."""
    return await run(lambda s: s.list_files(class_id, folder_id, page))


@mcp.tool(annotations=READ)
async def read_file(
    class_id: ClassId,
    file_id: Annotated[str, Field(description="File id from list_files")],
    folder_id: Annotated[str | None, Field(description="Folder containing the file (speeds up lookup)")] = None,
    offset: Annotated[int, Field(ge=0, description="Character offset for long files")] = 0,
    max_chars: Annotated[int, Field(ge=1000, le=200_000)] = 40_000,
) -> dict:
    """Download a class file and return its text (PDF, Word, PowerPoint, Excel, text/code). Long files are paged with offset."""
    return await run(lambda s: s.read_file(class_id, file_id, folder_id, max_chars=max_chars, offset=offset))


@mcp.tool(annotations=LOCAL_WRITE)
async def download_file(
    class_id: ClassId,
    file_id: str,
    folder_id: str | None = None,
    directory: Annotated[
        str | None, Field(description="Local folder (default: MANAGEBAC_DOWNLOAD_DIR or ~/Downloads/ManageBac)")
    ] = None,
) -> dict:
    """Save a class file to this computer and return the saved path. Does not change anything on ManageBac."""
    return await run(lambda s: s.download_file(class_id, file_id, folder_id, directory))


# -- units & discussions ----------------------------------------------------------------


@mcp.tool(annotations=READ)
async def list_units(class_id: ClassId) -> dict:
    """Units of study in a class (title, start week, duration, current/completed, lesson and task counts)."""
    return await run(lambda s: s.units(class_id))


@mcp.tool(annotations=READ)
async def get_unit(class_id: ClassId, unit_id: str) -> dict:
    """A unit's plan (inquiry, objectives, content) when the teacher has published it."""
    return await run(lambda s: s.unit(class_id, unit_id))


@mcp.tool(annotations=READ)
async def list_discussions(
    class_id: Annotated[str, Field(description="Class id (or group id with group=true)")],
    group: bool = False,
) -> dict:
    """Discussion threads in a class or group."""
    return await run(lambda s: s.discussions(class_id, group=group))


@mcp.tool(annotations=READ)
async def get_discussion(class_id: str, discussion_id: str, group: bool = False) -> dict:
    """A discussion thread with its posts and replies."""
    return await run(lambda s: s.discussion(class_id, discussion_id, group=group))


@mcp.tool(annotations=READ)
async def list_groups() -> dict:
    """Groups the student belongs to, plus other groups visible at the school."""
    return await run(lambda s: s.groups())


# -- IB ----------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def get_cas() -> dict:
    """CAS overview: overall progress and every experience with status, strands, dates, hours and reflection count."""
    return await run(lambda s: s.cas())


@mcp.tool(annotations=READ)
async def get_cas_experience(experience_id: Annotated[str, Field(description="Experience id from get_cas")]) -> dict:
    """One CAS experience: description and goals, learning outcomes, dates, hours, approval."""
    return await run(lambda s: s.cas_experience(experience_id))


@mcp.tool(annotations=READ)
async def get_ib_core() -> dict:
    """IB core projects (Extended Essay, TOK Exhibition, TOK Essay): status, prompt/research question and uploaded documents."""
    return await run(lambda s: s.ib_core())


# -- search & fallback ----------------------------------------------------------------


@mcp.tool(annotations=READ)
async def search(
    query: Annotated[str, Field(min_length=3, description="At least 3 characters")],
    scope: Literal["all", "classes", "groups", "files", "guides"] = "all",
) -> dict:
    """ManageBac's global search across classes, groups, files and resources."""
    return await run(lambda s: s.search(query, scope))


@mcp.tool(annotations=READ)
async def read_page(
    path: Annotated[
        str, Field(description="ManageBac path such as /student/classes/123/units or a full URL on the school site")
    ],
    max_chars: Annotated[int, Field(ge=1000, le=100_000)] = 20_000,
) -> dict:
    """Read any ManageBac student page as plain text with its links. Use when no dedicated tool covers the page."""
    return await run(lambda s: s.read_page(path, max_chars=max_chars))


_writes_enabled = False


def writes_requested() -> bool:
    return os.environ.get("MANAGEBAC_ALLOW_WRITES", "").strip().lower() in ("1", "true", "yes", "on")


def enable_writes() -> None:
    """Register the opt-in write tools (each change still needs a preview and confirmation)."""
    global _writes_enabled
    if _writes_enabled:
        return
    from .write_tools import register_write_tools

    register_write_tools(mcp, run)
    _writes_enabled = True


def main_stdio(allow_writes: bool = False) -> None:
    if allow_writes or writes_requested():
        enable_writes()
    mcp.run("stdio")
