# Security

## How credentials are handled

- Credentials come from environment variables or the OS keychain (`keyring`: macOS Keychain, Windows Credential Manager, Linux Secret Service).
- The password is only sent to your school's ManageBac site over HTTPS, during sign-in.
- The `managebac_setup` page binds to `127.0.0.1` only, uses a random port and an unguessable path, rejects other `Host` headers, and sends `no-store`, `DENY` framing and a strict CSP. It shuts down after a successful sign-in or 15 minutes.
- The password is never returned by any tool, written to logs, or sent through the MCP connection.
- Session cookies live in memory only.

## What the AI client sees

Tool results contain your ManageBac data (tasks, files, grades, messages). That data goes to whichever AI client and model provider you use. Choose a client you trust with school data.

## Reporting a vulnerability

Please report security issues privately through [GitHub security advisories](https://github.com/Sukarth/managebac-mcp/security/advisories/new) rather than public issues. Include steps to reproduce. Expect a reply within a week.
