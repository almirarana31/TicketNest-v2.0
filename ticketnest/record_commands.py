from datetime import date, datetime, time, timezone

import discord
from discord import app_commands

from .audit import administrative
from .db import UserError
from .permissions import validate_destination
from .record_views import export_to_staff, prepare, show
from .records import csv_bytes, event_text, find_ticket, safe, stamp
from .views import respond
from .transcripts import redact


def bounds(value, *, end=False):
    try:
        start = datetime.combine(date.fromisoformat(value), time.min, tzinfo=timezone.utc)
    except ValueError:
        raise UserError("Enter UTC dates as YYYY-MM-DD.") from None
    return int(start.timestamp()) + (86400 if end else 0)


async def query(bot, interaction, *, limit, offset=0, number=None, user=None, staff=None,
                category=None, status=None, event_type=None, since=None, until=None):
    from .commands import staff_roles

    roles = await staff_roles(bot, interaction)
    conditions = ["e.guild_id=?"]
    args = [interaction.guild_id]
    if roles is not None:
        conditions.append(f't.staff_role_id IN ({",".join("?" for _ in roles)})')
        args.extend(roles)
    for column, value in (("t.number", number), ("t.category_id", category),
                          ("t.status", status), ("e.event_type", event_type)):
        if value is not None:
            conditions.append(f"{column}=?")
            args.append(value)
    if user:
        conditions.append("(t.requester_id=? OR e.actor_id=?)")
        args.extend((user.id, user.id))
    if staff:
        conditions.append("(t.claimed_by=? OR e.actor_id=?)")
        args.extend((staff.id, staff.id))
    if since:
        conditions.append("e.timestamp>=?")
        args.append(bounds(since))
    if until:
        conditions.append("e.timestamp<?")
        args.append(bounds(until, end=True))
    where = " AND ".join(conditions)
    ticket_sql = f"""
        SELECT e.id,e.timestamp,e.actor_id,e.actor_name,e.event_type,e.previous_json,e.new_json,
               e.reason,t.number FROM events e JOIN tickets t ON t.id=e.ticket_id AND t.guild_id=e.guild_id
        WHERE {where}
    """
    include_server = roles is None and all(value is None for value in (number, user, staff, category, status))
    if include_server:
        server_where = " AND ".join(clause for clause in conditions if not clause.startswith("t."))
        ticket_sql += f"""
            UNION ALL SELECT e.id,e.timestamp,e.actor_id,e.actor_name,e.event_type,NULL,NULL,NULL,NULL
            FROM server_events e WHERE {server_where}
        """
        args += args.copy()
    return list(map(dict, await bot.db.all(
        f"SELECT * FROM ({ticket_sql}) ORDER BY timestamp DESC,id DESC LIMIT ? OFFSET ?", (*args, limit, offset),
    )))


def install_records(bot, ticket_group):
    from .commands import require_admin

    transcript = app_commands.Group(name="transcript", description="Review stored ticket conversations", guild_only=True)
    logs = app_commands.Group(name="logs", description="Search or configure TicketNest audit logs", guild_only=True)
    bot.tree.add_command(transcript)
    bot.tree.add_command(logs)

    @ticket_group.command(description="Show the chronological activity for a ticket")
    async def activity(interaction: discord.Interaction, number: app_commands.Range[int, 1] = None):
        await show(bot, interaction, number, mode="activity")

    @ticket_group.command(description="Review historical ticket management events")
    async def history(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        await show(bot, interaction, number, mode="activity")

    @ticket_group.command(name="transcript", description="View the ticket transcript privately inside Discord")
    async def ticket_transcript(interaction: discord.Interaction, number: app_commands.Range[int, 1] = None):
        await show(bot, interaction, number)

    @transcript.command(description="Open a transcript by the server ticket number")
    async def view(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        await show(bot, interaction, number)

    @transcript.command(description="Find matching text within an authorised transcript")
    async def search(interaction: discord.Interaction, number: app_commands.Range[int, 1],
                     keyword: app_commands.Range[str, 1, 100]):
        await show(bot, interaction, number, keyword=keyword.strip())

    @transcript.command(description="Download a private transcript or CSV ticket summary")
    @app_commands.choices(format=[app_commands.Choice(name=item.upper(), value=item)
                                  for item in ("html", "txt", "json", "csv")])
    async def export(interaction: discord.Interaction, number: app_commands.Range[int, 1], format: str):
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket = await find_ticket(bot, interaction, number, transcript=True)
        await prepare(bot, interaction, ticket)
        await export_to_staff(bot, interaction, ticket, format)

    async def show_logs(interaction, page=1, **filters):
        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await query(bot, interaction, limit=11, offset=(page - 1) * 10, **filters)
        card = discord.Embed(title=f"Audit log · Page {page}", colour=0x307ACC)
        card.description = "\n".join(
            f'<t:{row["timestamp"]}:f> · ' + (f'#{row["number"]} · ' if row["number"] else "Server · ") +
            safe(event_text(row, details=False))[:190] for row in rows[:10]
        ) or "No matching audit events."
        if len(rows) > 10:
            card.set_footer(text=f"Use page {page + 1} for older events.")
        await respond(interaction, card)

    @logs.command(name="recent", description="Show recent audit events in your staff scope")
    async def recent(interaction: discord.Interaction, page: app_commands.Range[int, 1, 10000] = 1):
        await show_logs(interaction, page)

    @logs.command(name="search", description="Filter audit events by ticket, people, state, category or dates")
    async def logs_search(interaction: discord.Interaction, page: app_commands.Range[int, 1, 10000] = 1,
                          number: app_commands.Range[int, 1] = None, user: discord.Member = None,
                          staff: discord.Member = None, category: app_commands.Range[int, 1] = None,
                          status: str = None, event_type: str = None, since: str = None, until: str = None):
        await show_logs(interaction, page, number=number, user=user, staff=staff, category=category,
                        status=status, event_type=event_type, since=since, until=until)

    @logs.command(name="export", description="Download a private CSV of up to 1,000 matching audit events")
    async def logs_export(interaction: discord.Interaction, number: app_commands.Range[int, 1] = None,
                          user: discord.Member = None, staff: discord.Member = None,
                          category: app_commands.Range[int, 1] = None, status: str = None,
                          event_type: str = None, since: str = None, until: str = None):
        import io

        await interaction.response.defer(ephemeral=True, thinking=True)
        rows = await query(bot, interaction, limit=1001, number=number, user=user, staff=staff, category=category,
                           status=status, event_type=event_type, since=since, until=until)
        raw = csv_bytes(("event_id", "ticket", "utc", "event", "actor_id", "actor", "previous", "new", "reason"),
                        [(row["id"], row["number"], stamp(row["timestamp"]), row["event_type"], row["actor_id"],
                          *(redact(row[key], bot.settings.token) if row[key] else None
                            for key in ("actor_name", "previous_json", "new_json", "reason"))) for row in rows[:1000]])
        if len(raw) > interaction.guild.filesize_limit:
            raise UserError("This CSV is too large. Narrow the date range.")
        file = discord.File(io.BytesIO(raw), filename="ticketnest-audit.csv")
        try:
            await interaction.followup.send(
                "Private audit export. " + ("Results capped at the latest 1,000 events." if len(rows) > 1000 else
                                           "Keep downloaded files private."),
                file=file, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
            )
        finally:
            file.close()
            file.fp.close()

    @logs.command(description="Set a private destination or transcript access policy")
    @app_commands.default_permissions(administrator=True)
    @app_commands.choices(kind=[app_commands.Choice(name=item.title(), value=item)
                                for item in ("activity", "closed", "transcript", "feedback", "diagnostics")],
                          transcript_access=[app_commands.Choice(name="Assigned staff and admins", value="staff"),
                                             app_commands.Choice(name="Administrators only", value="admins")])
    async def configure(interaction: discord.Interaction, kind: str = None, channel: discord.TextChannel = None,
                        transcript_access: str = None):
        guild = require_admin(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        config = await bot.tickets.config(guild.id)
        if (kind is None) != (channel is None) or not (kind or transcript_access):
            raise UserError("Provide a destination and its type, or choose a transcript access policy.")
        access = transcript_access or config["archive_access"]
        if channel:
            role = None if kind in ("transcript", "closed") and access == "admins" else guild.get_role(config["support_role_id"])
            validate_destination(guild, channel, role, upload=kind == "transcript")
        async with bot.db.transaction() as conn:
            if channel:
                await conn.execute("INSERT INTO log_routes VALUES (?,?,?) ON CONFLICT(guild_id,kind) "
                                   "DO UPDATE SET channel_id=excluded.channel_id", (guild.id, kind, channel.id))
            if transcript_access:
                await conn.execute("UPDATE guild_config SET archive_access=? WHERE guild_id=?", (access, guild.id))
        await administrative(bot, interaction, "log_configuration_changed",
                             {"kind": kind, "channel": channel.id if channel else None, "access": access})
        await respond(interaction, "Logging settings updated. Prior Discord posts and downloads retain their existing access.")

    @logs.command(description="Set automatic retention in days for stored transcripts and audit events")
    @app_commands.default_permissions(administrator=True)
    async def retention(interaction: discord.Interaction, transcript_days: app_commands.Range[int, 0, 3650],
                        event_days: app_commands.Range[int, 0, 3650]):
        guild = require_admin(interaction)
        await bot.tickets.config(guild.id)
        await bot.db.execute("UPDATE guild_config SET transcript_days=?,event_days=? WHERE guild_id=?",
                             (transcript_days, event_days, guild.id))
        await administrative(bot, interaction, "retention_changed", {"transcripts": transcript_days, "events": event_days})
        await respond(interaction, "Retention updated. Zero keeps records indefinitely. Discord files and backups are managed separately.")
