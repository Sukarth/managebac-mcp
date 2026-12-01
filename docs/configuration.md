# Configuration

## Credentials

The server looks for credentials in this order:

1. **Environment variables**: all three of `MANAGEBAC_URL`, `MANAGEBAC_EMAIL` and `MANAGEBAC_PASSWORD`.
2. **System keychain**: saved with `managebac-mcp login` or the `managebac_setup` tool.

`MANAGEBAC_URL` accepts `yourschool`, `yourschool.managebac.com` or a full URL (`.managebac.cn` works too).

### Option A: keychain (recommended)

```bash
uvx managebac-mcp login      # prompts for school, email and password (hidden)
uvx managebac-mcp status     # checks the saved login
uvx managebac-mcp logout     # deletes it
```

| OS | Where it's stored |
|---|---|
| macOS | Keychain (`managebac-mcp` entries) |
| Windows | Credential Manager → Windows Credentials |
| Linux | Secret Service (GNOME Keyring, KWallet). A desktop session with an unlocked keyring is required |

On headless Linux machines without a keyring, use environment variables instead.

### Option B: sign in from the assistant

Ask the assistant to "connect ManageBac". It calls `managebac_setup`, which starts a one-time page at `http://127.0.0.1:<random port>/setup/<random token>`. Clients that support MCP URL elicitation open it for you; otherwise the assistant shows the link. The page verifies the login with ManageBac and saves it to the keychain. The password never passes through the MCP connection.

### Option C: environment variables

```json
{
  "mcpServers": {
    "managebac": {
      "command": "uvx",
      "args": ["managebac-mcp"],
      "env": {
        "MANAGEBAC_URL": "yourschool.managebac.com",
        "MANAGEBAC_EMAIL": "you@school.org",
        "MANAGEBAC_PASSWORD": "your-password"
      }
    }
  }
}
```

The password then sits in plain text in the client's config file, so prefer the keychain where possible.

## Other settings

| Variable | Default | Purpose |
|---|---|---|
| `MANAGEBAC_DOWNLOAD_DIR` | `~/Downloads/ManageBac` | Where `download_file` saves files |
| `MANAGEBAC_ALLOW_WRITES` | off | `1` enables the [write tools](tools.md#write-tools-opt-in) |

## Write tools

The server is read-only unless you opt in. To let the assistant mark notifications, manage personal calendar events and work on CAS entries, start it with `--allow-writes`:

```json
{
  "mcpServers": {
    "managebac": {
      "command": "uvx",
      "args": ["managebac-mcp", "--allow-writes"]
    }
  }
}
```

or set `"env": {"MANAGEBAC_ALLOW_WRITES": "1"}`. Even then, nothing changes until you approve the preview the assistant shows you. See [how confirmations work](tools.md#write-tools-opt-in).

## Client setup

The server speaks MCP over stdio. Every client needs the same two things: the command `uvx` and the argument `managebac-mcp`.

| Client | Config |
|---|---|
| Claude Desktop | `claude_desktop_config.json` → `mcpServers` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`) |
| Claude Code | `claude mcp add managebac -- uvx managebac-mcp` |
| Cursor | `~/.cursor/mcp.json` → `mcpServers` |
| VS Code | `.vscode/mcp.json` → `servers` |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` → `mcpServers` |

### Without uv

```bash
pip install managebac-mcp
managebac-mcp login
```

Then use `"command": "managebac-mcp"` with no args.

### From source (before a PyPI release)

```json
{ "command": "uvx", "args": ["--from", "git+https://github.com/Sukarth/managebac-mcp", "managebac-mcp"] }
```
