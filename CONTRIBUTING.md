# Contributing

Thanks for helping! Bug reports, parser fixes for other schools and programmes, and new tools are all welcome.

## Reporting a problem

Open an issue with:

- the tool name and arguments,
- what you expected and what you got,
- your programme (IB DP, MYP, …) and account type (student),
- `managebac-mcp --version`.

**Never paste personal data** (names, emails, grades, school subdomain, cookies or HTML copied from your account). If markup matters, describe the structure or replace every value with placeholders.

## Making a change

1. Fork and create a branch.
2. `uv sync --group dev`
3. Make the change and add a test. Parser tests use synthetic fixtures in `tests/fixtures/`.
4. `uv run pytest && uv run ruff check src tests && uv run ruff format src tests`
5. Open a pull request describing what changed and why.

See [DEVELOPMENT.md](DEVELOPMENT.md) for the architecture, data sources and parsing guidelines.

## Ground rules

- Keep read tools **read-only**. New write tools belong in `write_tools.py`, must go through the preview/confirmation flow, and need an issue discussing them first.
- Prefer JSON endpoints, then stable HTML hooks (`href` patterns, ids, `data-*` attributes).
- Code comments explain *what the code does*, briefly.
- Commit messages are one short line; user-facing changes go in `CHANGELOG.md`.

By contributing you agree that your contributions are licensed under the MIT License.
