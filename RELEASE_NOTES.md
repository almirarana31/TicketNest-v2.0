# TicketNest v2.0

Public distribution of the records update previously built as v0.2.0. Includes the Windows setup and launch scripts and a shorter landing README. SQLite schema version 2 stays the same.

- Structured ticket activity with actor snapshots and changes, server audit search and CSV export, five configurable private log routes, and retryable audit delivery.
- One live management embed per ticket, with state-aware controls and persistent historical summary buttons.
- Private transcript viewer with paging, search, speaker filters, reply and attachment references, and HTML, TXT, JSON and CSV exports.
- Versioned SQLite upgrade preserves v0.1.0 records. Conversation snapshots survive channel retention, and historical closed tickets can reopen in a replacement private channel.
- Configurable transcript access and record retention. Older Discord HTML exports and downloaded copies remain subject to their own access and deletion policies.

## v0.1.0 functionality retained

- Multi-server Discord installation with per-server settings, category administration, panel publishing and private ticket intake.
- Ticket assignment, transfers, priorities, explicit participants, closure confirmations, reopen limits and staff exports.
- Safe HTML transcripts with private delivery, retryable closing, retention cleanup and an admin command to purge stored intake and archive references.
- Restart-persistent panels, buttons and rating interactions. Optional rating DMs, inactivity reminders, staff queue and lifetime statistics.
- SQLite migration, backup tooling, setup documentation, mocked integration tests and deterministic ZIP packaging.

Live Discord sign-off and Linux execution are pending. Automatic inactivity closure, requester archive copies, a web dashboard and a Docker image are outside this release. The owner has yet to select a license.
