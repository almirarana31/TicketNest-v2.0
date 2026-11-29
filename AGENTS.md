# TicketNest development guide

## Architecture

- Use Python 3.12, discord.py, aiosqlite and the pinned requirements.
- `bot.py` owns startup and shutdown, command sync, gateway intents and view registration. `commands.py` and `views.py` handle Discord interaction entry points. `tickets.py` owns lifecycle operations, `permissions.py` owns access checks and overwrites, `transcripts.py` renders escaped HTML, and `maintenance.py` handles reconciliation, inactivity and retention.
- One active process per SQLite database. SQLite WAL, foreign keys, bound values and short transactions are required. Use integer Unix seconds in UTC and inject the clock in tests. Add versioned migrations for future schema changes.
- Keep ticket events, server-wide audit queries and conversation snapshots distinct. `records.py` owns capture, formatting and scoped lookup. `record_views.py` and `record_commands.py` own viewer navigation and command entry points. `audit.py` delivers structured records from a persisted outbox.
- Use schema migrations for upgrades from existing installations. Record snapshot verification before archive upload and retain any original ticket channel on capture or export failure. Apply privacy retention via the maintenance job, with cascades for snapshot messages and participants.
- Use a transaction for reservations, numbers, limits and lifecycle events. Use a per-ticket async lock around Discord side effects. Never hold a transaction open across a Discord request. Mark or report ambiguous outcomes for recovery. Guild-facing identifiers and queries must remain scoped to the interaction’s guild.
- A ticket snapshots its support role. Role edits apply to future tickets. Support-role listings and statistics respect those snapshots. Startup reconciles permissions and reports missing or ambiguous channels. Archived data stays private independently of ticket retention.

## Security

- Require explicit access checks in handlers, including component callbacks and modal submissions. Validate guild, channel topic, ticket state, actor and confirmation ownership or closure cycle. Preserve stable component IDs across releases.
- Deny @everyone view on ticket channels. Grant access to the requester, designated support role, bot and explicit participants. Discord administrators bypass channel restrictions. Deny thread usage and Manage Channels to ordinary ticket actors. Leave Manage Roles out of creation overwrites because Discord reserves that bit for administrators. Treat guild roles with Manage Roles as trusted operators.
- Never write tokens or user message content to logs. Use AllowedMentions.none and parameterized SQL. Do not request passwords or payment card details.
- Check archive permissions immediately before upload. An archive exposed to one support role cannot receive another team’s transcripts. Administrators can keep the shared destination bot-and-admin-only for all categories. Never upload publicly, download attachments automatically, or render raw HTML. Never delete retained history after transcript failure.
- Recheck the guild and role or administrator for each viewer button, filter, search, export and history lookup. Escape spreadsheet formulas in CSV and redact recognisable credentials. Never include conversation message content in audit routes.
- Keep real credentials, databases, transcripts, archives, caches and development environments outside release contents.

## Development and verification

- Run `python -m pytest -q` and `python -m compileall -q bot.py ticketnest scripts`. Tests use real discord.py domain models, mocked network boundaries, temporary SQLite and a fake clock.
- Test permission changes in both directions and include two-guild isolation, competing writes, API failures and restart recovery when modifying lifecycle logic.
- Run live tests in a dedicated Discord guild using separate requester and staff accounts. Record actual results in QA_REPORT.md.
- Run `python scripts/build_release.py` after updating QA and release notes. Keep the explicit manifest current and verify a clean extraction. Never create an additional current archive.
