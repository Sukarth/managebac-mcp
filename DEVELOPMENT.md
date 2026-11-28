# Development

## Setup

```bash
git clone https://github.com/Sukarth/managebac-mcp
cd managebac-mcp
uv sync --group dev
uv run pytest
uv run ruff check src tests && uv run ruff format --check src tests
```

Run the server against your own account:

```bash
uv run managebac-mcp login
uv run managebac-mcp            # stdio server
npx @modelcontextprotocol/inspector uv run managebac-mcp   # interactive inspector
```

## Architecture

```
src/managebac_mcp/
├── cli.py           # `managebac-mcp [serve|login|logout|status]`
├── server.py        # MCP tool definitions (MCPServer, stdio)
├── service.py       # high-level operations; picks JSON or HTML source, caching, file resolution
├── client.py        # async httpx session: login, lazy re-login on expiry, concurrency limit, size-capped downloads
├── credentials.py   # env vars → OS keychain (keyring)
├── setup_page.py    # one-time 127.0.0.1 sign-in page used by `managebac_setup`
├── convert.py       # PDF/DOCX/PPTX/XLSX/HTML → text
├── errors.py
└── parsing/         # pure functions: HTML/JSON → dicts (no I/O)
    ├── util.py      # text, dates, year inference
    ├── classes.py   tasks.py   files.py   misc.py   ib.py
```

### Data sources

ManageBac has no student API. The server uses what the web app itself requests:

| Data | Endpoint | Format |
|---|---|---|
| Calendar items (tasks, deadlines, events) | `GET /student/events.json?start&end&timeZone`, `/student/classes/{id}/events.json`, `/student/ib/events.json` | JSON |
| Notifications | `GET {hub}/api/frontend/v2/notifications[?page&per_page&kind]`, `/notifications/stats`. Hub host and bearer token come from `[data-mnn-hub-endpoint][data-token]` on any page | JSON |
| Task popover | `GET /student/classes/{cid}/events/{id}/hint`, `/student/ib/events/{id}/hint` | HTML fragment (`dt`/`dd` list) |
| Class activity | `GET /student/classes/{cid}/activity_log?use_ui_core=true` | HTML fragment |
| Global search | `GET /student/search?modal=true&global_search[q]=…` | JS-wrapped HTML |
| Task lists, task detail, files, units, CAS, EE/TOK, profile, groups, timetable | regular pages under `/student/…` | HTML |
| IB documents | `data-ec3-info` attributes on project pages | JSON in HTML |

Rules of thumb:

- **Prefer JSON.** `list_tasks` reads statuses from the task list page but takes exact timestamps and types from `events.json`.
- **Parse stable hooks.** Use hrefs (`/classes/{id}/core_tasks/{id}`), ids (`asset_123`), `data-*` attributes and semantic lists (`dt`/`dd`) over layout classes.
- **Fail soft.** Missing optional fields become `null` or are omitted. Never raise from a parser because one field changed.
- **Dates.** Pages often show `Dec 11, 11:55 PM` without a year. `infer_year` picks the year using the weekday (when shown) and whether the list is upcoming or past. JSON timestamps win whenever available.

### Authentication

`client.ManageBacClient.login()`:

1. `GET /login`, read `authenticity_token` from the form.
2. `POST /sessions` (`login`, `password`, `remember_me=1`). It redirects through `accounts.faria.org` back to `/{role}/home`.
3. Any later response that lands on `/login` marks the session expired. The client logs in again once and retries.

After a rejected password, `server.State` refuses to retry for 10 minutes with the same credentials, so the account isn't locked.

### Safety constraints

- Tools are read-only on ManageBac. Only `GET` is sent after login. `read_page` rejects paths containing `logout`, `delete`, `destroy`, `leave` or `join`.
- Downloads are capped (50 MB for `read_file`, 200 MB for `download_file`) and only follow ManageBac/Faria hosts.
- The `httpx` logger is silenced: signed URLs and one-time login tokens appear in request URLs.

## Tests

- `tests/fixtures/*.html` are **synthetic**, hand-written to mirror ManageBac's markup with made-up data. Never commit HTML captured from a real account. It contains names, emails and grades.
- To add a parser test, copy the relevant structure from your browser's DevTools, replace every real value, and keep only the elements the parser reads.
- `tests/test_client.py` uses `respx` to mock the login flow.

## Releasing

1. Update `CHANGELOG.md` and bump `version` in `pyproject.toml` and `src/managebac_mcp/__init__.py`.
2. Commit, tag `vX.Y.Z`, push the tag.
3. The `release` workflow builds and publishes to PyPI (trusted publishing) and creates a GitHub release.
