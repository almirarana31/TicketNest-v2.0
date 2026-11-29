# TicketNest setup and reference

TicketNest is a Discord-native support bot for multiple servers. It creates private ticket channels, routes requests to support teams, archives conversations, and tracks response times and optional requester ratings.

## Set up the Discord application

1. Open the Discord Developer Portal, choose **New Application**, name it TicketNest, and open it.
2. Under **Bot**, select **Reset Token** to obtain a bot token. Put it in your local `.env` or secret manager. Reset it immediately if exposed. Keep **Requires OAuth2 Code Grant** off for a bot-only installation. Turn **Public Bot** on only if you want other authorized server managers to install it.
3. On **Bot → Privileged Gateway Intents**, enable **Server Members Intent** for participant and permission recovery and **Message Content Intent** for transcripts. Keep Presence Intent off. Discord may require an application for privileged-intent access as the bot grows. Check the intent controls in the portal for your app.
4. Under **Installation**, enable **Guild Install**. Select **Discord Provided Link** and add the `bot` and `applications.commands` scopes to the guild install settings. TicketNest uses the Gateway and does not require an Interactions Endpoint URL.
5. Select **View Channel**, **Send Messages**, **Embed Links**, **Attach Files**, **Read Message History**, **Manage Channels**, **Manage Roles**, **Create Public Threads**, **Create Private Threads**, and **Send Messages in Threads** for the bot. Manage Roles lets the bot update overwrites. Discord requires the three thread permissions so the bot can explicitly deny them on ticket creation and keep conversations in the channel transcript. Leave **Administrator** off.
6. Copy the installation link, open it as a Discord user who can manage the target server, choose **Add to Server**, select your test server, and authorize. Alternatively, replace `APPLICATION_ID` with the ID under **General Information** in this URL:

   ```text
   https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&scope=bot%20applications.commands&permissions=378225675280&integration_type=0
   ```

7. In **Server Settings → Roles**, move the bot role above your support roles. Make sure the bot retains the permissions above in the parent category and the required posting permissions in your panel, log and transcript channels.

[Discord Developer Portal](https://discord.com/developers/applications) · [Discord quick start](https://docs.discord.com/developers/quick-start/getting-started) · [Discord channel creation permissions](https://docs.discord.com/developers/resources/guild#create-guild-channel) · [Privileged intent access](https://support-dev.discord.com/hc/en-us/articles/40281523410967-Changes-to-Privileged-Intent-Access-for-Discord-Apps)

## Install and run

Extract the ZIP and open a terminal in its root. Use Python 3.12 and a writable local disk for SQLite.

### Windows PowerShell

After installing Python 3.12, run `powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1` in the extracted folder. This execution-policy setting applies to that PowerShell process. Setup installs the pinned dependencies and creates `.env` only if it is missing. Add your token locally, then double-click `start.cmd` or run `.\start.cmd` from PowerShell.

To set up manually, use the following commands.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) {
    Copy-Item -LiteralPath .env.example -Destination .env
}
```

Open `.env` with `notepad .env` and save your settings. From the folder containing `bot.py` and `.env`, use this command for every launch.

```powershell
.\.venv\Scripts\python.exe bot.py
```

### Linux

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
umask 077
if [ ! -e .env ]; then cp .env.example .env; fi
chmod 600 .env
```

Edit `.env` locally and then run `.venv/bin/python bot.py`. Some Linux distributions package Python’s venv module separately.

| Environment setting | Value |
|---|---|
| `DISCORD_TOKEN` | Required secret from the Bot tab. |
| `DEV_GUILD_ID` | Optional dedicated test server ID. In Discord, enable **User Settings → Advanced → Developer Mode**, then right-click the server and use **Copy Server ID**. Guild commands sync once per process start when this is set. |
| `SYNC_GLOBAL` | Set `true` for a deliberate global command sync on process start, then return it to `false` for the next start. Clear `DEV_GUILD_ID` in production. Previously registered commands remain on Discord. |
| `DATA_DIR` | Persistent directory for `ticketnest.sqlite3`, default `./data`. |

For 24/7 service, run one process under a service supervisor such as systemd or Windows Task Scheduler with the project directory as its working directory, a dedicated account, and restart-on-failure. Give the account exclusive access to the secret and data directory. Linux hosting instructions are provided for deployment, with Windows used for the release audit. A locally hosted bot stops responding while the PC sleeps or is off. No inbound HTTP port, dashboard or paid API is required.

## Configure your server

1. Create a regular support role, a ticket parent category, a public support-panel channel, and separate private text channels for logs and transcripts.
2. In both staff destinations deny **View Channel** for `@everyone`. Allow the bot or its managed role to view and post. Give the bot Read Message History and Embed Links in the log, and Read Message History and Attach Files in the transcript channel.
3. You may allow the configured support role to view logs. For transcripts across multiple support roles, restrict the shared transcript channel to the bot and server administrators. A channel readable by the default team can only archive tickets whose assigned role is that team. TicketNest checks this again at export.
4. Run `/setup` with your role, parent, log and transcript channels. Add or edit categories as needed. Run `/panel publish` and choose the public support channel.
5. Use a non-staff test account to choose a category, fill out the intake form and open a ticket. Verify that an unrelated member cannot see it. Claim and close it as staff and check private archive delivery. Use [QA_REPORT.md](QA_REPORT.md) for the full live checklist.

Defaults are two active tickets per requester, a 30-second cooldown, a 24-hour reminder, seven-day retained ticket channels, read-only requester access after closure and optional rating DMs enabled. Retention of zero disables automatic channel cleanup. Inactivity of zero disables reminders. Re-run `/setup` to change the configured roles and channels. Existing tickets retain their assigned support role. Refresh the panel whenever category or retention settings change.

### Upgrade from v0.1.0

Stop the running bot and back up its database before switching versions. Extract v2.0 into a separate folder, install the pinned requirements, and point `DATA_DIR` at the same absolute data-directory path. Copy your local `.env` privately or use the same service environment. Startup migrates the existing SQLite database from schema 1 to schema 2. Keep both the database and its backup private. Set `DEV_GUILD_ID` for a test-guild sync or use one deliberate `SYNC_GLOBAL=true` start to publish the new commands. Existing ticket numbers and component IDs continue to work. The running path must point at the newly extracted `bot.py`.

Old activity records remain accessible. Closed v1 tickets with an accessible channel can be captured on demand or before automatic channel cleanup. Where the original channel is already gone, any old Discord HTML copy remains usable, but the bot cannot recreate the missing conversation from the v1 database.

## Commands and access

| Commands | Who can use them |
|---|---|
| `/help` | Server members |
| `/setup`, `/config show`, `/config update`, `/config purge` | Server administrators |
| `/category add`, `/category edit`, `/category remove`, `/category list` | Server administrators |
| `/panel publish`, `/panel refresh` | Server administrators |
| `/ticket info`, `/ticket close` | Ticket requester or designated staff. Closure requires a confirmation form and reason. Staff alone can retry a pending close. |
| `/ticket claim`, `/ticket transfer`, `/ticket priority`, `/ticket add`, `/ticket remove`, `/ticket rename`, `/ticket reopen`, `/ticket transcript` | Ticket’s designated staff or server administrators. Only an administrator can override a requester’s open limit on reopen. |
| `/ticket unclaim` | Current claimant or administrator |
| `/tickets list`, `/stats` | Staff for their assigned roles and administrators for the whole server |
| `/ticket activity`, `/ticket history`, `/ticket category` | Assigned staff or administrators. Category changes preserve the existing staff boundary. |
| `/transcript view`, `/transcript search`, `/transcript export` | Assigned staff or administrators, subject to the server’s transcript policy |
| `/logs recent`, `/logs search`, `/logs export` | Staff for their assigned roles and administrators across the server |
| `/logs configure`, `/logs retention` | Server administrators |

The panel selector opens the intake form. The ticket header changes in place and shows controls appropriate to the current state, including transfer and priority selectors. Staff open activity or transcripts privately. The requester alone can rate the currently closed cycle using the 1–5 DM buttons. Statistics cover lifetime records in the caller’s scope. Response time is from opening to the first human staff message. Resolution time is from creation to the most recent successful closure. Medians exclude missing measurements.

### Review records inside Discord

- Use `/ticket history number:42` to review a ticket’s management history. Use `/transcript view number:42` to read the messages, filter by speaker, search and export HTML, TXT, JSON or a CSV ticket summary. `/transcript search` opens at the first page of matches. Searches are limited to the selected ticket.
- Use `/logs search` to find audit events by ticket number, actor or requester, staff member, current ticket category/status, event key, and UTC date range. Dates use `YYYY-MM-DD` and are inclusive. `/logs export` returns up to 1,000 matches as a private CSV.
- Administrators can use `/logs configure` for separate `activity`, `closed`, `transcript`, `feedback` and `diagnostics` destinations. Destinations may share a channel. Routes default to the original staff log except for transcript files, which default to the original transcript destination. Restrict shared destinations to the bot and administrators when teams have different roles. For administrators-only transcript access, also restrict the transcript and closed-summary channels before changing the policy.
- Use `/ticket reopen number:42` or a closed-summary button to reopen a historical ticket. If its original channel was deleted, TicketNest creates a private replacement and keeps the same ticket number and previous history.
- Set local retention with `/logs retention`. Zero keeps records indefinitely. Active ticket transcripts can be captured on demand, and those preview snapshots expire after 24 hours. Closed transcript expiry waits until the ticket channel is gone. Audit events have their own timer. Discord posts, files, backups and downloaded copies have separate deletion requirements.

## Privacy, recovery and retention

- Discord administrators bypass channel restrictions. Reserve server-level Manage Roles for trusted operators who can change access. Explicit participants can read and reply while the channel is open. Keep passwords and payment card data out of ticket messages. The bot suppresses unsolicited mentions in its own messages.
- Archives contain the available text history, timestamps, author names and IDs, replies, and attachment metadata with Discord CDN links that can expire. SQLite stores the viewer snapshot and Discord receives the configured HTML export. Deleted messages cannot be recovered. Recognisable credentials are redacted on capture, but arbitrary secrets may be indistinguishable from ordinary text. Keep downloads private because they can be redistributed outside Discord access controls. Closing keeps the ticket read-only or hides it from requesters and participants, according to server settings.
- On transcript upload failure, the channel stays in `closing` and is excluded from automatic cleanup. Correct channel access, intents or upload limits and have staff run `/ticket close` again. Oversized archives require operator intervention. Export never posts fallback copies in public or sends them to requesters.
- The channel cleanup timer starts after successful closure and archival. `/config purge` removes locally stored intake, snapshots and archive references for a closed ticket and stops automatic cleanup of its channel. SQLite secure deletion applies to deleted records in the database. Discord archive messages, downloads, and old copies in backups or filesystem/WAL history require separate management. Ticket records and aggregate measurements remain.
- Startup checks known ticket IDs and channel topic markers. Interrupted creation with one match is retained in a closed recovery state for administrator review and possible reopening. Ambiguous or missing records are reported without deleting or matching channels by name. Keep the bot-authored ticket topic unchanged.

### Backup and restore

```text
python scripts/backup.py data/ticketnest.sqlite3 /path/to/new-backup.sqlite3
```

Use a new destination on protected storage. The script uses SQLite’s backup API and verifies integrity. To restore, stop the bot and move its existing database, WAL and SHM files together to a secure rollback location. Copy the backup to `DATA_DIR/ticketnest.sqlite3`, then start the bot and review reconciliation. Discord messages and channels are separate from the database backup.

### Troubleshooting and uninstall

If commands are missing, check guild installation scopes, the test guild ID, and the command sync settings. If login fails, check the token and privileged intent switches. If creation fails, check role order, the bot’s category permissions and available channel space. If archive delivery fails, verify the destination has no unrelated View Channel allows. Review bot logs and the private staff log together.

To uninstall, remove the app under **Server Settings → Integrations**, stop the process, then handle leftover ticket channels, archive messages and database backups according to your retention policy. Reset the token if you are retiring the application.

## Project structure

```text
bot.py                 Discord gateway and command/view registration
ticketnest/            Commands, views, lifecycle, permissions, storage, transcripts and jobs
migrations/            Versioned SQLite schema
tests/                 Mocked Discord integration and storage tests
scripts/               Backup and deterministic release packaging
AGENTS.md              Architecture, security and development instructions
QA_REPORT.md           Executed audit and remaining live checks
RELEASE_NOTES.md       v2.0 scope
VISUAL_GUIDE.md        Embed and component design reference
```

Run `python -m pytest -q` from the project root. Build the release with `python scripts/build_release.py`. The script writes and verifies `release/TicketNest-v2.0.zip` from a fixed manifest. License selection is pending owner approval.

### Publish on GitHub

Publish the source in a public repository named `TicketNest-v2.0`. Stage the project files explicitly and review `git diff --cached --name-only` before committing. Keep your local `.env`, data directory and extracted installations out of Git. The only environment file in source should be `.env.example`.

After pushing, create a GitHub Release tagged `v2.0` and attach the verified `TicketNest-v2.0.zip` under release assets. Direct users to that ZIP and the Windows setup steps above. Each self-hosting user creates their own Discord application and token. Hosting the source on GitHub does not start a Discord bot.

[Publish existing source](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github?platform=windows) · [Create a release](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)
