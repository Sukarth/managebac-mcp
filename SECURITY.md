# Security

## How credentials are handled

- Credentials come from environment variables or the OS keychain (`keyring`: macOS Keychain, Windows Credential Manager, Linux Secret Service).
- The password is only sent to your school's ManageBac site over HTTPS, during sign-in.
- The `managebac_setup` page binds to `127.0.0.1` only, uses a random port and an unguessable path, rejects other `Host` headers, and sends `no-store`, `DENY` framing and a strict CSP. It shuts down after a successful sign-in or 15 minutes.
- The password is never returned by any tool, written to logs, or sent through the MCP connection.
- Session cookies live in memory only.

## Write tools

Write tools are off unless you start the server with `--allow-writes` (or `MANAGEBAC_ALLOW_WRITES=1`). When enabled:

- Every change is previewed first and only sent after a second call with a one-time confirmation code bound to the exact arguments. Requests are sent once and never retried.
- The confirmation code is returned to the AI, so it is **not** proof that you approved. Real approval comes from your client: either MCP form elicitation (the client asks you yes/no before the change is sent) or the client's own per-tool permission prompt. Keep tool approval on for write tools, and don't auto-approve them.
- Text in messages, class files or web pages the assistant reads can contain instructions aimed at the AI (prompt injection). Read each preview before approving.
- Upload tools read local files you point them at (`add_cas_reflection` with `file_path` or `photos`) and the preview shows the full resolved path. Check it before approving.
- `download_file` only writes inside Downloads, Documents, Desktop or `MANAGEBAC_DOWNLOAD_DIR`.
- Submitting work to a task dropbox is not implemented.

## Terms of service

This project accesses ManageBac through its web interface, which is not a public API. ManageBac's terms may prohibit automated access, and your account or your school's account could be restricted as a result. You are responsible for reading ManageBac's terms and your school's policy before using it.

## What the AI client sees

Tool results contain your ManageBac data (tasks, files, grades, messages). That data goes to whichever AI client and model provider you use. Choose a client you trust with school data.

## Reporting a vulnerability

Please report security issues privately through [GitHub security advisories](https://github.com/Sukarth/managebac-mcp/security/advisories/new) rather than public issues. Include steps to reproduce. Expect a reply within a week.
