# TicketNest v2.0

TicketNest is a self-hosted Discord support bot. Members open private tickets from a dropdown, and staff manage requests, review conversations, and track support activity inside Discord.

## What it includes

- **Private ticket intake** with category-specific forms, requester limits, and separate settings for each server.
- **Live ticket controls** for claiming, transfer, priority, participants, closure, and reopening.
- **Searchable transcripts** with private paging, staff and customer filters, and HTML, TXT, JSON, and CSV exports.
- **Staff audit logs** with configurable destinations, retention, and private access.
- **Ratings and reminders** with SQLite persistence and built-in backup tooling.

## Quick start

1. Download `TicketNest-v2.0.zip` from the repository’s **Releases** page and extract it. Install **Python 3.12**.
2. Create a Discord application, enable **Server Members Intent** and **Message Content Intent**, and install it in your test server. Follow the [Developer Portal and permissions guide](SETUP.md#set-up-the-discord-application).
3. Open PowerShell in the extracted folder and run:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1
   ```

4. Open `.env` and set `DISCORD_TOKEN` and `DEV_GUILD_ID`. Keep your token private. Double-click `start.cmd` to launch TicketNest.
5. In Discord, run `/setup` with your support role, ticket category, and private log and transcript channels. Run `/panel publish` in your support channel, then open a ticket from the dropdown.

For Linux, hosting, upgrades, and the full command list, see the [setup and operations guide](SETUP.md). GitHub hosts the source and download. Run TicketNest on a machine or server that stays online.

## Common commands

| Task | Command |
|---|---|
| Configure the server | `/setup`, `/config update`, `/logs configure` |
| Publish or update intake | `/panel publish`, `/panel refresh` |
| Manage a ticket | `/ticket claim`, `/ticket transfer`, `/ticket close` |
| Review a past ticket | `/ticket history`, `/transcript view`, `/transcript export` |
| Review support operations | `/tickets list`, `/stats`, `/logs search` |

## Documentation

- [Setup and operations](SETUP.md) covers configuration, permissions, upgrades, and backup.
- [Visual guide](VISUAL_GUIDE.md) describes the native Discord interfaces.
- [QA report](QA_REPORT.md) lists the automated results and remaining live Discord checks.
- [Release notes](RELEASE_NOTES.md) describe the release and its limitations.

## Development

```text
python -m pip install -r requirements.txt
python -m pytest -q
python scripts/build_release.py
```

The release is built from an explicit source manifest. See [AGENTS.md](AGENTS.md) for architecture and testing conventions. License selection is pending.
