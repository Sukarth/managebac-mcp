# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-05

### Added
- Opt-in write tools, enabled with `--allow-writes` or `MANAGEBAC_ALLOW_WRITES=1`: notification read/star state, mark all as read, personal calendar events (create, update, delete), CAS experiences, reflections (journal, website, video, file upload, photo album with captions) and comments. Links in plain-text journal entries become clickable.
- Two-step confirmation for every write: a preview with a one-time code bound to the exact arguments, plus an approval prompt on clients that support MCP form elicitation.
- Write requests are sent once, never retried or redirected automatically, and report ManageBac's validation errors.

### Changed
- `download_file` only writes inside Downloads, Documents, Desktop or `MANAGEBAC_DOWNLOAD_DIR`.
- Write tools accept numeric ids only, and upload previews show the full local path of each file.

### Fixed
- `get_cas_experience` now reads the experience's own status badge instead of guessing from page text.
- An expired session no longer starts the 10-minute pause; only a rejected password does.
- A saved change is no longer reported as failed if looking up its new id fails afterwards.
- The release workflow checks that the tag is on `main` and matches the package version, and runs lint before publishing.

### Security
- Requires Python 3.11.5 or newer, so that the patched `soupsieve` 4.x is always used.
- `SECURITY.md` documents how write tools are approved and what to check in previews.
- README and `SECURITY.md` warn that ManageBac's terms may restrict automated access.

## [0.1.0] - 2026-11-28

### Added
- MCP server (stdio) with 28 read-only tools covering classes, tasks and deadlines, calendar, notifications, files, units, discussions, groups, grades, CAS, Extended Essay / TOK, timetable, profile, global search and a generic page reader.
- Calendar and notifications read from ManageBac's JSON feeds; task due times come from the calendar feed.
- `read_file` extracts text from PDF, Word, PowerPoint, Excel, HTML and text files; `download_file` saves files locally.
- Credentials from environment variables or the OS keychain; `managebac-mcp login`, `logout` and `status` commands.
- `managebac_setup` tool with a one-time local sign-in page (uses MCP URL elicitation when the client supports it).
- Automatic re-login on session expiry and a 10-minute pause after a rejected password.

[0.2.0]: https://github.com/Sukarth/managebac-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Sukarth/managebac-mcp/releases/tag/v0.1.0
