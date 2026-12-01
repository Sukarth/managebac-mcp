"""High-level read-only operations combining JSON endpoints with HTML fallbacks."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from bs4 import BeautifulSoup

from . import convert
from .client import ManageBacClient
from .errors import NotFoundError, UpstreamError
from .parsing import classes as p_classes
from .parsing import files as p_files
from .parsing import ib as p_ib
from .parsing import misc as p_misc
from .parsing import tasks as p_tasks
from .parsing.util import html_to_text, main_content, query_param

log = logging.getLogger(__name__)

XHR = {"X-Requested-With": "XMLHttpRequest", "Accept": "text/html, */*; q=0.01"}
HUB_HOST_SUFFIXES = (".faria.co", ".faria.com", ".faria.org", ".faria.cn")
DOWNLOAD_HOST_SUFFIXES = (".managebac.com", ".managebac.cn", ".faria.co", ".faria.com", ".faria.org", ".faria.cn")
VIEWS = ("upcoming", "past", "overdue")


class _TTLCache:
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        hit = self._data.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        return None

    def set(self, key: str, value: Any, ttl: float) -> Any:
        self._data[key] = (time.monotonic() + ttl, value)
        return value


class ManageBac:
    def __init__(self, client: ManageBacClient, *, download_dir: Path | None = None) -> None:
        self.client = client
        self.cache = _TTLCache()
        self.download_dir = download_dir
        self._file_urls: dict[str, tuple[str, str]] = {}
        self._event_index: dict[str, dict] = {}
        self._tz: ZoneInfo | None = None

    # -- context ---------------------------------------------------------------

    async def _hub(self) -> dict:
        cached = self.cache.get("hub")
        if cached:
            return cached
        soup = await self.client.get_soup("/student/notifications")
        cfg = p_misc.parse_hub_config(soup)
        if cfg is None:
            raise UpstreamError("Could not find the notifications service configuration on ManageBac.")
        host = urlparse(cfg["endpoint"]).hostname or ""
        if not host.endswith(HUB_HOST_SUFFIXES):
            raise UpstreamError(f"Unexpected notifications host: {host}")
        if cfg.get("timezone"):
            try:
                self._tz = ZoneInfo(cfg["timezone"])
            except ZoneInfoNotFoundError:
                pass
        return self.cache.set("hub", cfg, 600)

    async def timezone(self) -> ZoneInfo | None:
        if self._tz is None:
            try:
                await self._hub()
            except Exception as exc:  # noqa: BLE001
                log.debug("timezone lookup failed: %s", exc)
        return self._tz

    async def today(self) -> date:
        tz = await self.timezone()
        return datetime.now(tz).date() if tz else date.today()

    async def status(self) -> dict:
        await self.client.login()
        hub = await self._hub()
        return {
            "signed_in": True,
            "school_url": self.client.base_url,
            "school": hub.get("school"),
            "role": self.client.role or hub.get("role"),
            "timezone": hub.get("timezone"),
            "account": self.client.credentials.email,
        }

    # -- classes -----------------------------------------------------------------

    async def list_classes(self) -> list[dict]:
        cached = self.cache.get("classes")
        if cached is not None:
            return cached
        soup = await self.client.get_soup("/student/classes/my")
        items = p_classes.parse_class_list(soup) or p_classes.parse_class_menu(soup)
        return self.cache.set("classes", items, 600)

    async def class_name(self, class_id: str) -> str | None:
        for c in await self.list_classes():
            if c["id"] == str(class_id):
                return c["name"]
        return None

    async def get_class(self, class_id: str) -> dict:
        soup = await self.client.get_soup(f"/student/classes/{class_id}")
        return p_classes.parse_class_overview(soup, str(class_id))

    async def class_activity(self, class_id: str, page: int = 1) -> dict:
        params: dict[str, Any] = {"use_ui_core": "true"}
        if page > 1:
            params["page"] = page
        html = await self.client.get_html(f"/student/classes/{class_id}/activity_log", params)
        soup = BeautifulSoup(html, "html.parser")
        more = soup.select_one("a[href*='activity_log'][href*='page=']")
        return {"class_id": str(class_id), "items": p_classes.parse_activity_items(soup), "has_more": more is not None}

    async def class_members(self, class_id: str) -> dict:
        overview, roster = await asyncio.gather(
            self.client.get_soup(f"/student/classes/{class_id}"),
            self.client.get_soup(f"/student/classes/{class_id}/students"),
        )
        return {
            "class_id": str(class_id),
            "teachers": p_classes.parse_members_sidebar(overview)["teachers"],
            **p_classes.parse_students(roster),
        }

    # -- calendar (JSON) -----------------------------------------------------------

    async def events(self, start: date, end: date, class_id: str | None = None) -> list[dict]:
        tz = await self.timezone()
        path = f"/student/classes/{class_id}/events.json" if class_id else "/student/events.json"
        params: dict[str, Any] = {"start": f"{start.isoformat()}T00:00:00", "end": f"{end.isoformat()}T00:00:00"}
        if tz is not None:
            params["timeZone"] = tz.key
        raw = await self.client.get_json(path, params)
        if not isinstance(raw, list):
            raise UpstreamError("Unexpected calendar response")
        if not class_id:
            # Year-group (programme) calendar; only exists for some programmes.
            try:
                extra = await self.client.get_json("/student/ib/events.json", params)
                if isinstance(extra, list):
                    raw = raw + extra
            except (NotFoundError, UpstreamError):
                pass
        out, seen = [], set()
        for ev in raw:
            item = p_misc.simplify_event(ev)
            if item["id"] in seen:
                continue
            seen.add(item["id"])
            if ev.get("hint_url"):
                self._event_index[item["id"]] = {
                    "hint_url": ev["hint_url"],
                    "url": ev.get("url"),
                    "start": ev.get("start"),
                }
            out.append(item)
        out.sort(key=lambda e: e.get("start") or "")
        return out

    # -- tasks -------------------------------------------------------------------

    async def _overview_tasks(self, view: str, *, max_pages: int, today: date) -> list[dict]:
        items: list[dict] = []
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            params: dict[str, Any] = {"view": view}
            if page > 1:
                params["page"] = page
            soup = await self.client.get_soup("/student/tasks_and_deadlines", params)
            batch = p_tasks.parse_overview_tasks(soup, today=today, view=view)
            fresh = [t for t in batch if t["id"] and t["id"] not in seen]
            if not fresh:
                break
            for t in fresh:
                seen.add(t["id"])
            items.extend(fresh)
        return items

    async def list_tasks(
        self,
        view: str = "upcoming",
        *,
        class_id: str | None = None,
        limit: int = 50,
        max_pages: int = 5,
    ) -> dict:
        if view not in VIEWS:
            raise ValueError(f"view must be one of {', '.join(VIEWS)}")
        today = await self.today()
        tasks = await self._overview_tasks(view, max_pages=max_pages, today=today)
        # Exact timestamps (with offset) and type come from the calendar JSON feed.
        try:
            if view == "upcoming":
                window = (today - timedelta(days=1), today + timedelta(days=400))
            else:
                window = (today - timedelta(days=400), today + timedelta(days=1))
            by_id = {e["id"]: e for e in await self.events(*window)}
            for t in tasks:
                ev = by_id.get(t.get("id"))
                if ev:
                    t["due"] = ev["start"] or t.get("due")
                    t["type"] = ev.get("type")
                    t["category"] = ev.get("category")
        except Exception as exc:  # noqa: BLE001
            log.debug("calendar enrichment failed: %s", exc)
        if class_id:
            tasks = [t for t in tasks if t.get("class_id") == str(class_id)]
        return {"view": view, "count": len(tasks[:limit]), "tasks": tasks[:limit], "truncated": len(tasks) > limit}

    async def class_tasks(self, class_id: str, term_id: str | None = None) -> dict:
        params = {"term": term_id} if term_id else None
        soup = await self.client.get_soup(f"/student/classes/{class_id}/core_tasks", params)
        today = await self.today()
        data = p_tasks.parse_class_tasks(soup, today=today)
        return {"class_id": str(class_id), **data}

    def _task_paths(self, task_id: str, class_id: str | None) -> list[str]:
        known = self._event_index.get(str(task_id))
        paths = []
        if known and known.get("hint_url"):
            paths.append(known["hint_url"])
        if class_id:
            paths.append(f"/student/classes/{class_id}/events/{task_id}/hint")
        else:
            paths.append(f"/student/ib/events/{task_id}/hint")
        return list(dict.fromkeys(paths))

    async def get_task(self, task_id: str, class_id: str | None = None, *, full: bool = True) -> dict:
        today = await self.today()
        task_id = str(task_id)
        hint: dict | None = None
        last_exc: Exception | None = None
        for path in self._task_paths(task_id, class_id):
            try:
                soup = await self.client.get_soup(path, None)
            except NotFoundError as exc:
                last_exc = exc
                continue
            hint = p_tasks.parse_hint(soup, today=today, url=path)
            break
        if hint is None:
            raise NotFoundError(
                f"Task {task_id} not found. Pass class_id for class tasks, or find it with list_tasks first."
            ) from last_exc
        known = self._event_index.get(task_id)
        if known and known.get("start"):
            hint["due"] = known["start"]
        if not full or not hint.get("url"):
            return hint
        detail_soup = await self.client.get_soup(hint["url"])
        detail = p_tasks.parse_task_detail(detail_soup, today=today, url=hint["url"])
        merged = {**detail, **{k: v for k, v in hint.items() if v not in (None, [], {})}}
        for key in ("submissions", "attachments", "teacher_comments", "rubric", "dropbox_open", "dropbox_note"):
            if key in detail:
                merged[key] = detail[key]
        if detail.get("description") and len(detail["description"]) > len(merged.get("description") or ""):
            merged["description"] = detail["description"]
        return merged

    async def grades(self, class_id: str, term_id: str | None = None) -> dict:
        data = await self.class_tasks(class_id, term_id)
        assessed = [
            {
                k: t.get(k)
                for k in (
                    "id",
                    "title",
                    "due",
                    "labels",
                    "submission",
                    "grade",
                    "points",
                    "assessment_text",
                    "criteria",
                )
                if t.get(k)
            }
            for t in data["tasks"]
        ]
        return {
            "class_id": str(class_id),
            "categories": data["categories"],
            "completion": data["completion"],
            "terms": data["terms"],
            "tasks": assessed,
            "note": "Grades appear only for tasks your teachers have assessed and published.",
        }

    # -- notifications (JSON) -----------------------------------------------------

    async def _hub_get(self, path: str, params: dict | None = None) -> Any:
        cfg = await self._hub()
        async with httpx.AsyncClient(
            base_url=cfg["endpoint"],
            timeout=20.0,
            headers={"Authorization": f"Bearer {cfg['token']}", "Accept": "application/json"},
        ) as hub:
            resp = await hub.get(path, params=params)
            if resp.status_code == 401:
                self.cache.set("hub", None, 0)
                cfg = await self._hub()
                hub.headers["Authorization"] = f"Bearer {cfg['token']}"
                resp = await hub.get(path, params=params)
            if resp.status_code >= 400:
                raise UpstreamError(f"Notifications service returned HTTP {resp.status_code}")
            return resp.json()

    async def notifications(self, kind: str = "all", page: int = 1, per_page: int = 20, *, full: bool = False) -> dict:
        params: dict[str, Any] = {"page": page, "per_page": max(1, min(per_page, 100))}
        if kind != "all":
            params["kind"] = kind
        data = await self._hub_get("/api/frontend/v2/notifications", params)
        items = data.get("items", []) if isinstance(data, dict) else []
        stats = await self._hub_get("/api/frontend/v2/notifications/stats")
        return {
            "kind": kind,
            "page": page,
            "unread_count": (stats or {}).get("stats", {}).get("unread_messages"),
            "items": [p_misc.simplify_notification(n, full=full) for n in items],
            "has_more": len(items) >= params["per_page"],
        }

    async def get_notification(self, notification_id: str) -> dict:
        for kind in ("unread", "starred", "read"):
            for page in range(1, 6):
                data = await self._hub_get(
                    "/api/frontend/v2/notifications", {"page": page, "per_page": 100, "kind": kind}
                )
                items = data.get("items", []) if isinstance(data, dict) else []
                for n in items:
                    if str(n.get("id")) == str(notification_id):
                        return p_misc.simplify_notification(n, full=True)
                if len(items) < 100:
                    break
        raise NotFoundError(f"Notification {notification_id} not found")

    # -- files -------------------------------------------------------------------

    async def list_files(
        self, class_id: str, folder_id: str | None = None, page: int = 1, *, group: bool = False
    ) -> dict:
        base = f"/student/{'groups' if group else 'classes'}/{class_id}/files"
        path = f"{base}/folder/{folder_id}" if folder_id else base
        if page > 1:
            path += f"/page/{page}"
        soup = await self.client.get_soup(path)
        data = p_files.parse_file_listing(soup)
        for f in data["files"]:
            url = f.pop("_url")
            self._file_urls[f["id"]] = (url, f["name"])
        return {"class_id": str(class_id), "folder_id": folder_id, "page": page, **data}

    async def _resolve_file(self, class_id: str, file_id: str, folder_id: str | None) -> tuple[str, str]:
        file_id = str(file_id)
        if file_id in self._file_urls:
            return self._file_urls[file_id]
        # Signed CDN links expire, so refresh by walking the listing.
        queue: list[str | None] = [folder_id] if folder_id else [None]
        visited: set[str | None] = set()
        while queue and len(visited) < 40:
            folder = queue.pop(0)
            if folder in visited:
                continue
            visited.add(folder)
            page = 1
            while page and page <= 10:
                listing = await self.list_files(class_id, folder, page)
                if file_id in self._file_urls:
                    return self._file_urls[file_id]
                queue.extend(f["id"] for f in listing["folders"])
                page = listing["next_page"]
        raise NotFoundError(f"File {file_id} not found in class {class_id}")

    async def _download(self, url: str, max_bytes: int) -> tuple[bytes, str | None]:
        host = urlparse(url).hostname or ""
        if url.startswith("/") or host == urlparse(self.client.base_url).hostname:
            data, headers, _ = await self.client.get_bytes(url, max_bytes=max_bytes)
            return data, headers.get("content-type")
        if not host.endswith(DOWNLOAD_HOST_SUFFIXES):
            raise UpstreamError(f"Refusing to download from unexpected host {host}")
        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as http, http.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise UpstreamError(f"Download failed with HTTP {resp.status_code}")
            chunks, total = [], 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise UpstreamError(f"File is larger than {max_bytes // 1_000_000} MB")
                chunks.append(chunk)
            return b"".join(chunks), resp.headers.get("content-type")

    async def read_file(
        self, class_id: str, file_id: str, folder_id: str | None = None, *, max_chars: int = 40_000, offset: int = 0
    ) -> dict:
        url, name = await self._resolve_file(class_id, file_id, folder_id)
        try:
            data, ctype = await self._download(url, 50_000_000)
        except UpstreamError:
            self._file_urls.pop(str(file_id), None)
            url, name = await self._resolve_file(class_id, file_id, folder_id)
            data, ctype = await self._download(url, 50_000_000)
        text, method = convert.to_text(data, name, ctype)
        out: dict[str, Any] = {"file_id": str(file_id), "name": name, "bytes": len(data), "content_type": ctype}
        if text is None:
            out["text"] = None
            out["note"] = f"Could not extract text ({method}). Use download_file to save it locally instead."
            return out
        out["format"] = method
        out["total_chars"] = len(text)
        out["offset"] = offset
        out["text"] = text[offset : offset + max_chars]
        if offset + max_chars < len(text):
            out["next_offset"] = offset + max_chars
        return out

    async def download_file(
        self, class_id: str, file_id: str, folder_id: str | None = None, directory: str | None = None
    ) -> dict:
        target_dir = Path(directory).expanduser() if directory else self.download_dir
        if target_dir is None:
            target_dir = Path.home() / "Downloads" / "ManageBac"
        # File names and contents come from the school; never let them land outside the user's own folders.
        resolved = target_dir.resolve()
        allowed = [(Path.home() / name).resolve() for name in ("Downloads", "Documents", "Desktop")]
        if self.download_dir is not None:
            allowed.append(self.download_dir.resolve())
        if not any(resolved == root or root in resolved.parents for root in allowed):
            raise ValueError(
                "directory must be inside your Downloads, Documents or Desktop folder, or MANAGEBAC_DOWNLOAD_DIR"
            )
        url, name = await self._resolve_file(class_id, file_id, folder_id)
        data, _ = await self._download(url, 200_000_000)
        target_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", name).strip(". ") or f"file_{file_id}"
        dest = target_dir / safe
        stem, suffix, n = dest.stem, dest.suffix, 1
        while dest.exists():
            dest = target_dir / f"{stem} ({n}){suffix}"
            n += 1
        dest.write_bytes(data)
        return {"file_id": str(file_id), "name": name, "saved_to": str(dest), "bytes": len(data)}

    # -- units, discussions, groups --------------------------------------------------

    async def units(self, class_id: str) -> dict:
        soup = await self.client.get_soup(f"/student/classes/{class_id}/units")
        return {"class_id": str(class_id), "units": p_misc.parse_units(soup)}

    async def unit(self, class_id: str, unit_id: str) -> dict:
        soup = await self.client.get_soup(f"/student/classes/{class_id}/units/{unit_id}")
        return {"class_id": str(class_id), **p_misc.parse_unit_detail(soup, str(unit_id))}

    async def discussions(self, class_id: str, *, group: bool = False) -> dict:
        kind = "groups" if group else "classes"
        soup = await self.client.get_soup(f"/student/{kind}/{class_id}/discussions")
        return {"id": str(class_id), "discussions": p_misc.parse_discussion_list(soup)}

    async def discussion(self, class_id: str, discussion_id: str, *, group: bool = False) -> dict:
        kind = "groups" if group else "classes"
        soup = await self.client.get_soup(f"/student/{kind}/{class_id}/discussions/{discussion_id}")
        return p_misc.parse_discussion(soup, str(discussion_id))

    async def groups(self) -> dict:
        mine, everything = await asyncio.gather(
            self.client.get_soup("/student/groups/my"), self.client.get_soup("/student/groups/all")
        )
        my_groups = p_misc.parse_groups(mine)
        for g in my_groups:
            g["joined"] = True
        my_ids = {g["id"] for g in my_groups}
        others = [g for g in p_misc.parse_groups(everything) if g["id"] not in my_ids]
        return {"my_groups": my_groups, "other_groups": others}

    # -- IB ------------------------------------------------------------------------

    async def cas(self) -> dict:
        soup = await self.client.get_soup("/student/ib/activity/cas")
        return p_ib.parse_cas_overview(soup)

    async def cas_experience(self, experience_id: str) -> dict:
        soup = await self.client.get_soup(f"/student/ib/activity/cas/{experience_id}")
        data = p_ib.parse_cas_experience(soup, str(experience_id))
        if not data.get("title"):
            for e in (await self.cas())["experiences"]:
                if e["id"] == str(experience_id):
                    data["title"] = e["title"]
                    break
        return data

    async def ib_core(self) -> dict:
        profile = await self.client.get_soup("/student/profile")
        projects = p_ib.parse_core_projects(profile)
        details = await asyncio.gather(*(self.ib_project(p["id"]) for p in projects), return_exceptions=True)
        out = []
        for p, d in zip(projects, details, strict=True):
            out.append(d if isinstance(d, dict) else {**p, "error": str(d)})
        return {"projects": out}

    async def ib_project(self, project_id: str) -> dict:
        soup = await self.client.get_soup(f"/student/ib/pbl/{project_id}")
        return p_ib.parse_core_project(soup, str(project_id))

    # -- misc ----------------------------------------------------------------------

    async def timetable(self, start_date: date | None = None) -> dict:
        params = {"start_date": start_date.isoformat()} if start_date else None
        soup = await self.client.get_soup("/student/timetables/weekly", params)
        return p_misc.parse_timetable(soup)

    async def profile(self) -> dict:
        soup = await self.client.get_soup("/student/profile")
        data = p_misc.parse_profile(soup)
        data["core_projects"] = p_ib.parse_core_projects(soup)
        return data

    async def search(self, query: str, scope: str = "all") -> dict:
        filters = {
            "all": None,
            "classes": "classes",
            "groups": "groups",
            "files": "files_and_resources",
            "guides": "guides",
        }
        params: dict[str, Any] = {"modal": "true", "global_search[q]": query}
        if filters.get(scope):
            params["global_search[predefined_filter]"] = filters[scope]
        resp = await self.client.request(
            "GET",
            "/student/search",
            params=params,
            headers={"X-Requested-With": "XMLHttpRequest", "Accept": "text/javascript, */*; q=0.01"},
        )
        body = resp.text
        m = re.search(r"results:\s*'(.*)'\s*}\s*}\s*\)\s*\)", body, re.S)
        html = m.group(1) if m else body
        html = (
            html.encode("utf-8")
            .decode("unicode_escape", "ignore")
            .encode("latin-1", "ignore")
            .decode("utf-8", "ignore")
            if m
            else html
        )
        soup = BeautifulSoup(html.replace("\\/", "/").replace("\\'", "'"), "html.parser")
        results = []
        for row in soup.select(".js-search-result") or soup.select("tr"):
            link = row.select_one("a[href]")
            title = (link.get_text(" ", strip=True) if link else "") or row.get_text(" ", strip=True)
            if not title:
                continue
            href = link["href"] if link else None
            if href and "/navigate?" in href:
                href = query_param(href, "target") or href
            context = row.get_text(" ", strip=True).replace(title, "", 1)
            context = re.sub(r"\s*Jump to \w+\s*↵?\s*$", "", context).strip()
            results.append({"title": title[:200], "url": href, "context": context[:300] or None})
        return {"query": query, "scope": scope, "results": results}

    async def read_page(self, path: str, *, max_chars: int = 20_000) -> dict:
        parsed = urlparse(path)
        if parsed.scheme or parsed.netloc:
            if parsed.hostname != urlparse(self.client.base_url).hostname:
                raise ValueError("Only pages on your ManageBac school site can be read.")
            path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        if not path.startswith("/"):
            path = "/" + path
        if not path.startswith(("/student", "/parent", "/teacher")) or re.search(
            r"/(logout|destroy|delete|leave|join)\b", path
        ):
            raise ValueError("Path must be a read-only ManageBac page under /student.")
        soup = await self.client.get_soup(path)
        content = main_content(soup)
        text = html_to_text(content)
        links = []
        for a in content.select("a[href^='/student']"):
            label = a.get_text(" ", strip=True)
            if label and not re.search(r"/(new|edit|leave|join|destroy|delete)\b", a["href"]):
                links.append({"text": label[:120], "href": a["href"]})
        title = soup.title.get_text(strip=True) if soup.title else None
        return {
            "path": path,
            "title": title,
            "text": text[:max_chars],
            "truncated": len(text) > max_chars,
            "links": links[:150],
        }
