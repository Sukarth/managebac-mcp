# Troubleshooting

### "ManageBac credentials are not set up"
Run `uvx managebac-mcp login`, or ask the assistant to connect ManageBac (it calls `managebac_setup`).

### "ManageBac rejected the email or password"
Check that you can sign in at `https://yourschool.managebac.com/login` with the same email and password. After a failed sign-in the server pauses automatic retries for 10 minutes so your account isn't locked. Fixing the login with `managebac-mcp login` clears the pause.

### "This school's login page has no email/password form"
Your school signs in through Google, Microsoft or another single sign-on provider. That isn't supported yet. If your school also lets you set a ManageBac password (Profile → Change Password), that works.

### No system keychain (Linux)
`managebac-mcp login` needs a Secret Service provider such as GNOME Keyring or KWallet, unlocked in a desktop session. On servers, set `MANAGEBAC_URL`, `MANAGEBAC_EMAIL` and `MANAGEBAC_PASSWORD` instead.

### A tool returns empty lists
Many schools don't use every ManageBac feature (timetables, discussions, unit plans). Check the same page in your browser. If it shows data that the tool misses, please open an issue saying which tool and page. Don't include personal data.

### Grades are missing
Grades only appear once teachers publish them, and some schools hide grades from students.

### `read_file` says it can't extract text
Scanned PDFs (images) and some formats (e.g. `.doc`, `.key`) have no extractable text. Use `download_file` and open the file yourself.

### Logs
Run the server with `managebac-mcp -v` to log debug output to stderr. Request URLs and tokens are never logged.
