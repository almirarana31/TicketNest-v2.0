import logging

import discord
from discord.ext import tasks

from .db import UserError, event, first
from .permissions import overwrites, support
from .tickets import OPEN, marker
from .records import capture, saved


log = logging.getLogger(__name__)


class Maintenance:
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.headers_due = {}

    async def record_message(self, message):
        if not message.guild or message.author.bot or message.webhook_id or message.is_system():
            return
        ticket = await self.db.one(
            "SELECT * FROM tickets WHERE guild_id=? AND channel_id=?",
            (message.guild.id, message.channel.id),
        )
        if not ticket or ticket["status"] not in OPEN or getattr(message.channel, "topic", None) != marker(ticket):
            return
        timestamp = int(message.created_at.timestamp())
        staff = support(message.author, ticket) and message.author.id != ticket["requester_id"]
        await self.db.execute("""
            UPDATE tickets SET last_activity_at=max(last_activity_at,?),
                 reminder_sent_at=CASE WHEN ?>=last_activity_at THEN NULL ELSE reminder_sent_at END,
                 first_staff_response_at=CASE WHEN ? THEN coalesce(first_staff_response_at,?) ELSE first_staff_response_at END
            WHERE id=? AND status IN ('open','claimed') AND ?>=created_at
        """, (timestamp, timestamp, staff, timestamp, ticket["id"], timestamp))
        self.headers_due[ticket["id"]] = message.channel

    async def reconcile(self):
        for guild in self.bot.guilds:
            if guild.unavailable:
                continue
            config = await self.db.one("SELECT * FROM guild_config WHERE guild_id=?", (guild.id,))
            if not config:
                continue
            pending = await self.db.all("""
                SELECT * FROM tickets WHERE guild_id=? AND
                (status IN ('creating','closing','open','claimed') OR (status='closed' AND channel_id IS NOT NULL))
            """, (guild.id,))
            if not pending:
                continue
            try:
                channels = await guild.fetch_channels()
            except (discord.HTTPException, discord.RateLimited, OSError):
                log.warning("reconciliation_unavailable guild=%s", guild.id)
                continue
            by_id = {channel.id: channel for channel in channels}
            by_marker = {}
            for channel in channels:
                if isinstance(channel, discord.TextChannel) and (channel.topic or "").startswith("TicketNest:"):
                    by_marker.setdefault(channel.topic, []).append(channel)
            for ticket in pending:
                try:
                    await self.reconcile_ticket(guild, config, ticket, by_id, by_marker)
                except (discord.HTTPException, discord.RateLimited, OSError, UserError):
                    log.warning("reconciliation_failed guild=%s ticket=%s", guild.id, ticket["id"])

    async def reconcile_ticket(self, guild, config, ticket, by_id, by_marker):
        channel = by_id.get(ticket["channel_id"])
        ticket_number = ticket["number"]
        if ticket["status"] == "creating":
            matches = by_marker.get(marker(ticket), [])
            if len(matches) == 1 and (not channel or channel.id == matches[0].id):
                channel = matches[0]
                await channel.edit(overwrites=overwrites(
                    guild, ticket["staff_role_id"], ticket["requester_id"], access="readonly"
                ))
                ticket = await self.bot.tickets.change(ticket, None, "creation_recovered",
                                                       "channel_id=?,status='closed',closed_at=?,transcript_status='failed'",
                                                       (channel.id, self.db.now()))
                note = f"Ticket #{ticket_number} was interrupted during creation. Review its retained channel and reopen if appropriate."
            else:
                note = f"Ticket #{ticket_number} has an ambiguous channel creation. Review channel topics and the database before recovery."
        elif channel and isinstance(channel, discord.TextChannel) and channel.topic == marker(ticket):
            participants = await self.bot.tickets.participants(ticket)
            access = "open" if ticket["status"] in OPEN else config["close_access"]
            desired = overwrites(guild, ticket["staff_role_id"], ticket["requester_id"], participants, access)
            if channel.overwrites != desired:
                await channel.edit(overwrites=desired)
            if ticket["permissions_dirty"]:
                await self.db.execute("UPDATE tickets SET permissions_dirty=0 WHERE id=?", (ticket["id"],))
            await self.bot.tickets.refresh_header(channel, ticket["id"])
            if ticket["status"] != "closing":
                return
            note = f"Ticket #{ticket_number} needs a staff closure retry with /ticket close."
        elif not channel and ticket["status"] == "closed":
            note = f"Closed ticket #{ticket_number} is missing or inaccessible. Review before recovery."
        else:
            note = f"Ticket #{ticket_number} has a missing channel or mismatched topic. Review before recovery."
        await self.bot.tickets.audit(guild, config, note)

    @tasks.loop(minutes=5)
    async def run(self):
        try:
            await self.run_once()
            await self.bot.audit.retry()
        except Exception as error:
            log.error("maintenance_failed error=%s", type(error).__name__)

    async def run_once(self):
        now = self.db.now()
        await self.refresh_headers()
        due = await self.db.all("""
            SELECT tickets.*, inactivity_hours, retention_days FROM tickets JOIN guild_config USING(guild_id)
            WHERE channel_id IS NOT NULL AND maintenance_retry_at<=? AND (
                (permissions_dirty=1 AND status IN ('open','claimed','closing','closed'))
                OR (status IN ('open','claimed') AND inactivity_hours>0 AND reminder_sent_at IS NULL
                 AND last_activity_at+inactivity_hours*3600<=?)
                OR (status='closed' AND transcript_status='delivered' AND retention_days>0
                    AND closed_at+retention_days*86400<=?)
            ) ORDER BY id
        """, (now, now, now))
        for ticket in due:
            async with self.bot.tickets.lock(ticket["id"]):
                try:
                    await self.process(ticket["id"])
                except (discord.HTTPException, discord.RateLimited, OSError, UserError) as error:
                    attempts = min(ticket["maintenance_attempts"] + 1, 5)
                    delay = min(300 * 2 ** (attempts - 1), 3600)
                    await self.db.execute("UPDATE tickets SET maintenance_retry_at=?,maintenance_attempts=? WHERE id=?",
                                          (self.db.now() + delay, attempts, ticket["id"]))
                    log.warning("maintenance_action_failed ticket=%s error=%s", ticket["id"], type(error).__name__)
                else:
                    await self.db.execute("UPDATE tickets SET maintenance_retry_at=0,maintenance_attempts=0 WHERE id=?",
                                          (ticket["id"],))
        await self.expire_records(now)

    async def refresh_headers(self):
        headers, self.headers_due = self.headers_due, {}
        for ticket_id, channel in headers.items():
            async with self.bot.tickets.lock(ticket_id):
                await self.bot.tickets.refresh_header(channel, ticket_id)

    async def expire_records(self, now):
        async with self.db.transaction() as conn:
            await conn.execute("""
                UPDATE tickets AS t SET intake=NULL,close_reason=NULL WHERE t.channel_id IS NULL
                AND t.status IN ('closed','failed') AND EXISTS (
                    SELECT 1 FROM guild_config g WHERE g.guild_id=t.guild_id AND g.transcript_days>0
                    AND coalesce(t.closed_at,t.created_at)+g.transcript_days*86400<=?)
            """, (now,))
            await conn.execute("""
                DELETE FROM transcript_records AS r WHERE EXISTS (
                    SELECT 1 FROM guild_config g JOIN tickets t USING(guild_id)
                    WHERE g.guild_id=r.guild_id AND t.id=r.ticket_id
                    AND ((r.cycle<0 AND r.captured_at+86400<=?) OR
                    (t.status IN ('closed','failed') AND t.channel_id IS NULL AND g.transcript_days>0
                    AND r.captured_at+g.transcript_days*86400<=?)))
            """, (now, now))
            for table in ("events", "server_events"):
                await conn.execute(f"""
                    DELETE FROM {table} AS e WHERE EXISTS (
                        SELECT 1 FROM guild_config g WHERE g.guild_id=e.guild_id AND g.event_days>0
                        AND e.timestamp+g.event_days*86400<=?)
                """, (now,))

    async def channel_deleted(self, channel):
        ticket = await self.db.one("SELECT * FROM tickets WHERE guild_id=? AND channel_id=?",
                                   (channel.guild.id, channel.id))
        if ticket and channel.topic == marker(ticket):
            async with self.bot.tickets.lock(ticket["id"]):
                await self.record_deletion(ticket)

    async def record_deletion(self, ticket, *, archived=False):
        async with self.db.transaction() as conn:
            row = await first(conn, """
                UPDATE tickets SET channel_id=NULL,header_message_id=NULL,
                status=CASE WHEN status='closed' THEN status ELSE 'failed' END
                WHERE guild_id=? AND id=? AND channel_id=? RETURNING *
            """, (ticket["guild_id"], ticket["id"], ticket["channel_id"]))
            if row:
                if archived:
                    await event(conn, row, None, "archived", self.db.now())
                await event(conn, row, None, "deleted", self.db.now(), previous=ticket["channel_id"],
                            metadata={"retention": archived})

    async def process(self, ticket_id):
        ticket = await self.db.one("""
            SELECT tickets.*, inactivity_hours, retention_days, close_access FROM tickets JOIN guild_config USING(guild_id)
            WHERE tickets.id=?
        """, (ticket_id,))
        if not ticket or not ticket["channel_id"]:
            return
        guild = self.bot.get_guild(ticket["guild_id"])
        if not guild or guild.unavailable:
            return
        now = self.db.now()
        if ticket["permissions_dirty"] and ticket["status"] in (*OPEN, "closing", "closed"):
            channel = await guild.fetch_channel(ticket["channel_id"])
            if not isinstance(channel, discord.TextChannel) or channel.topic != marker(ticket):
                raise UserError("Cannot repair permissions for a mismatched channel.")
            access = "open" if ticket["status"] in OPEN else ticket["close_access"]
            await channel.edit(overwrites=overwrites(
                guild, ticket["staff_role_id"], ticket["requester_id"],
                await self.bot.tickets.participants(ticket), access,
            ))
            await self.db.execute("UPDATE tickets SET permissions_dirty=0 WHERE id=?", (ticket_id,))
        if ticket["status"] in OPEN and ticket["inactivity_hours"] and ticket["reminder_sent_at"] is None:
            if now - ticket["last_activity_at"] < ticket["inactivity_hours"] * 3600:
                return
            channel = await guild.fetch_channel(ticket["channel_id"])
            if not isinstance(channel, discord.TextChannel) or channel.topic != marker(ticket):
                return
            if await self.db.execute("""
                UPDATE tickets SET reminder_sent_at=? WHERE id=? AND last_activity_at=? AND reminder_sent_at IS NULL
            """, (now, ticket_id, ticket["last_activity_at"])):
                try:
                    await channel.send("This ticket has been quiet. Share an update if you still need help.")
                except (discord.HTTPException, discord.RateLimited) as error:
                    if isinstance(error, discord.RateLimited) or 400 <= error.status < 500:
                        await self.db.execute("UPDATE tickets SET reminder_sent_at=NULL WHERE id=? AND reminder_sent_at=?",
                                              (ticket_id, now))
                    raise
                else:
                    async with self.db.transaction() as conn:
                        await event(conn, ticket, None, "reminder", now)
                    await self.bot.tickets.refresh_header(channel, ticket_id)
        elif (ticket["status"] == "closed" and ticket["transcript_status"] == "delivered"
              and ticket["retention_days"] and now - ticket["closed_at"] >= ticket["retention_days"] * 86400):
            try:
                channel = await guild.fetch_channel(ticket["channel_id"])
            except discord.NotFound:
                await self.record_deletion(ticket)
                return
            if not isinstance(channel, discord.TextChannel) or channel.topic != marker(ticket):
                return
            try:
                await saved(self.bot, ticket, ticket["closure_cycle"])
            except UserError:
                await capture(self.bot, channel, ticket)
            await channel.delete(reason="TicketNest transcript-delivered retention cleanup")
            await self.record_deletion(ticket, archived=True)
