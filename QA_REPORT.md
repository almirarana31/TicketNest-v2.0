# TicketNest QA report

## v0.2.0 records update

**26 automated tests passed, 0 failed** on Windows with CPython 3.12.10. The 19 existing regression tests ran with the upgraded schema. All seven new records tests passed. Byte compilation passed. discord.py emitted one deprecation warning for the standard-library `audioop` module.

The 32-file v0.2.0 ZIP was built twice with identical hashes, passed integrity and manifest checks, and was extracted and tested independently using the installed pinned dependencies.

| Test ID | Observed result | Status |
|---|---|---|
| `test_migration_preserves_v1_ticket_event_and_settings` | A real schema-1 file upgraded to schema 2, preserved its ticket and event, and passed the foreign-key check. | PASS |
| `test_structured_events_colour_routes_and_panel_updates` | Verified actor snapshots, before/after values, no duplicate priority event, context-aware header updates, separate closure routing, colour values and one audit delivery in normal retry-free processing. | PASS |
| `test_transcript_survives_deletion_and_reopens_private_channel` | Viewed a retained conversation after deleting its channel, reopened a replacement with private permissions, and captured both conversations under the same ticket number. | PASS |
| `test_viewer_search_navigation_formats_and_authorization` | Verified length-based paging, role filters, search, reply references, missing attachment URLs, HTML escaping, credential redaction, all four formats, mention suppression, revoked access and foreign-guild denial. | PASS |
| `test_audit_search_csv_retention_and_transcript_failure_recovery` | Verified audit filters and CSV, retry after inaccessible history, retention sequencing, and cascading transcript deletion. | PASS |
| `test_audit_csv_neutralizes_spreadsheet_formulas` | Spreadsheet formula and leading control-character cells were escaped. | PASS |
| `test_new_audit_and_management_components_reconstruct_after_restart` | A second bot instance reconstructed dynamic controls and executed a scoped view and claim against the saved database. | PASS |

**Live Discord validation is pending.** This update was tested against mocked Discord network operations. A dedicated test guild and separate test accounts were unavailable, so desktop/mobile rendering, real latency, live uploads, command sync and Discord gateway dispatch remain unverified. Use the v0.1.0 checklist below, then add these steps.

1. Back up a copy of a v0.1.0 test database, start v0.2.0 against the copy, and sync only to the test guild. Verify old panel and ticket messages, old data, and new slash groups.
2. Configure private routes, open a ticket, claim it, transfer it, change priority and participants, and verify one header updates and each audit embed lands in its route. Test one shared restricted channel and one alternate support role.
3. Close after sending long and multiline messages, a reply, a file and ordinary mention text. Verify the archive contains no executed HTML, audit embeds contain no message bodies, and the closed summary opens an ephemeral viewer. Exercise all viewer controls on desktop and mobile.
4. Remove the test requester from staff permissions and try an old viewer control and an export again. Repeat with administrators-only policy and another guild with the same ticket number. Verify audit logs capture opening the transcript and exporting it.
5. Delete only the disposable closed ticket channel after verifying the stored snapshot. Open its transcript by ticket number, reopen it from the closed card, and verify its replacement is private and preserves the original history.
6. Deny history or upload access, verify the original channel is retained, restore access and retry. Confirm retention expires a disposable record without deleting unrelated Discord files or backups.

Known v0.2.0 limits include inaccessible v1 conversations, Discord upload limits, and potential duplicate Discord posts after a crash between sending and recording acknowledgement. Audit and transcript retention control the bot's database. Previously downloaded or posted files have separate access and deletion policies.

## v0.1.0 baseline archive

Audit date 29 November 2026. Windows PowerShell, CPython 3.12.10, SQLite 3.49.1, discord.py 2.5.2, pytest 8.3.5. Tests use temporary SQLite files, a deterministic clock, real discord.py permission resolution and mocked Discord API calls. Slash callback coverage invokes callback functions directly. Discord transport, client rendering and real server permissions are listed separately.

## Automated tests

Command `python -m pytest -q`. **19 passed, 0 failed.** The Windows portable runtime needed the project root added to its import path. The suite emitted a discord.py dependency deprecation warning for `audioop` on Python 3.12.

| Test ID | Expected and observed result | Status |
|---|---|---|
| `test_setup_validates_admin_role_private_destinations_and_bot_permissions` | Reject non-admin, default role, public destination and missing parent permission. Valid setup persists five seed categories, and admin config display/update works. | PASS |
| `test_panel_intake_category_crud_stale_disabled_and_duplicate` | Add, list, edit and archive categories, publish and refresh the panel, and open the selector-driven modal. Reject blank, disabled, stale and duplicate submissions. Route specialist intake to the correct role. | PASS |
| `test_ticket_slash_callbacks_and_persistent_controls` | Invoke all ticket slash callbacks plus help. Register stable ticket controls. Deny requester Claim and Transcript and permit both to staff. | PASS |
| `test_statistics_queue_and_admin_purge` | Deny non-staff, avoid fabricated empty metrics, report measured 2-minute/5-minute medians and the rating sample, scope the queue, and enforce admin purge confirmation. | PASS |
| `test_archive_permissions_rechecked_before_delivery` | Reject a destination that becomes public before upload. No transcript message sent. | PASS |
| `test_creation_private_permissions_and_cross_server` | Requester and designated staff have access. Unrelated members and specialist role are denied. Admin bypass and forged cross-guild rejection observed. | PASS |
| `test_reservations_limits_race_cooldown_and_numbering` | One competing form accepted. Cooldown and open limit enforced. Guild numbers start independently at 1 and a foreign category ID is rejected. | PASS |
| `test_creation_send_failure_rolls_back` | A failed intake send deletes the partial channel and transitions the reservation to failed. | PASS |
| `test_startup_recovery_preserves_channel_and_reports_ambiguity` | A single topic match is kept for staff review. An ambiguous reservation is reported and retained. | PASS |
| `test_staff_mutations_and_claim_race` | Exactly one claim wins. Invalid transfer, non-claimant unclaim and requester staff actions are rejected. Priority, rename, participant grant/revoke and header updates work. | PASS |
| `test_close_button_confirmation_retry_reopen_rating_and_retention` | Modal checks owner and cycle. Missing intent leaves closing. Staff retry delivers, reopen limits hold, one rating per cycle is recorded, and retention removes only the archived channel. | PASS |
| `test_hidden_close_private_export_and_disabled_dms` | Staff export and closure delivery stay in the archive. Hidden mode removes requester access and a forbidden DM leaves closure successful. | PASS |
| `test_reminders_ignore_bots_track_staff_and_reset` | One reminder per interval. Bot activity leaves state unchanged. A human staff message resets reminders and records a first reply. | PASS |
| `test_maintenance_retries_rate_limits_and_pending_permission_revocation` | Failed permission revocation remains queued through backoff. Discord rate-limit rejection does not consume the reminder, and a later run sends once. | PASS |
| `test_transcript_api_failure_blocks_cleanup_and_competing_close_is_single_delivery` | Upload failure retains the channel past its usual retention interval. Competing staff retries deliver once and preserve the original reason. | PASS |
| `test_malformed_config_and_redacted_repr` | Missing token and malformed guild ID fail validation. Settings representation redacts the secret. | PASS |
| `test_sqlite_migration_backup_persistence_and_foreign_keys` | Migration sets schema version, WAL and FKs. Backup survives reopen, contains ticket data and refuses an existing target. | PASS |
| `test_restart_reads_existing_panel_ticket_and_rating_dispatch` | A second instance reads persisted panel/ticket state and accepts a reconstructed rating component. | PASS |
| `test_html_transcript_escaping_unicode_history_attachments_and_size` | 101 mocked history messages retain Unicode and UTC timestamps. Text is escaped, unsafe URLs are excluded and an oversize transcript errors. | PASS |

## Release checks

| Check | Status |
|---|---|
| Deterministic archive build, manifest and extraction | PASS. Two consecutive builds produced the same SHA-256. The build checks ZIP integrity, extracts all members and compares them to the 25-file source manifest. |
| Fresh Windows extraction, pinned dependency install and offline startup checks | PASS. Installed into a separate portable Python 3.12 runtime. The extracted suite passed 19 tests. Byte compilation and `pip check` passed, the backup CLI verified an SQLite backup, and `python bot.py` exited with the expected missing-token message and code 2. |
| Linux installation / hosting | NOT TESTED |

## Live Discord integration

**BLOCKED.** No bot token or dedicated test guild was configured for this audit. No Gateway connection, live command sync, live transcript upload or mobile UI verification was performed. Execute these checks in dedicated guilds using an administrator, two staff accounts, a requester, an unrelated member and a specialist role.

1. Follow Developer Portal, invitation and installation steps in [README.md](README.md). Enable both required intents and set `DEV_GUILD_ID`. Start the bot, verify the ready log and check that all slash commands appear. Verify that the bot has no Administrator permission.
2. Try `/setup` as a requester and with a public archive, bad role and missing bot permission. Restore valid settings as admin. Exercise config/category commands, publish the panel and refresh it after a category change. Try the previous panel and a disabled option.
3. Use the panel on desktop and mobile. Check text wrapping and dropdown, modal, ticket header and button readability. Submit normal and specialist tickets. Try simultaneous submissions, the cooldown and the open limit. Confirm that role-specific routing works and the unrelated account cannot see or find either ticket.
4. With two staff accounts, race Claim, then test unclaim, transfer, four priorities, add/remove participant, rename and staff-only export. Check that the header updates and requester privilege escalation fails. Check scoped queue pagination and stats.
5. Restart the bot. Use the original panel and existing ticket buttons. Confirm the closure with a reason, then check HTML history, Unicode, edits, attachment links and no unsolicited mentions. Verify the requester cannot reply after a read-only close, and repeat with hidden mode. Confirm the rating DM persists across restart, ignores duplicate/old-cycle responses and tolerates disabled DMs.
6. Temporarily deny the bot Attach Files at the archive. Close a ticket, verify it remains in closing and that the channel is preserved, restore the permission, and retry. Reopen and close another cycle. Verify age-based deletion with a dedicated test database or by waiting through the configured retention.
7. Set inactivity to one hour. After an hour plus one scheduler interval, expect one reminder. A bot message should not reset it. A new human message should reset it. Test archive purge using a disposable closed ticket and manually remove the Discord copies afterward.
8. Repeat setup in a second test guild using the same bot. Compare independent numbering, category settings, archive targets, queue visibility and statistics. Review any missing-channel warnings after intentionally deleting a disposable test ticket.

## Known limitations

- Large transcripts beyond Discord’s upload limit require manual handling. Deleted messages cannot be recovered, and attachment links may expire. A process crash after successful Discord upload and before recording its message ID can lead to a duplicate private archive on retry.
- Discord administrators can bypass ticket channel restrictions. Use a bot-and-admin-only archive whenever specialist teams need isolation from one another.
- Ambiguous interrupted channel creation requires staff review. If Discord cannot confirm an overwrite change, the job retries with backoff. Revocation is effective when Discord applies it.
- Joined-member and Message Content access must be available to the bot application. Run a single bot process against each SQLite database. Linux hosting and live Discord behaviour remain pending verification.
