import asyncio
import json
import logging
import re
from types import SimpleNamespace
from weakref import WeakValueDictionary

import discord

from .db import UserError, active_count, event, first
from .permissions import manager, overwrites, support, valid_role, validate_destination, validate_parent
from .transcripts import export
from .records import capture, history, label, make_file, safe, saved


log = logging.getLogger(__name__)
OPEN = ("open", "claimed")


def marker(ticket):
    return f'TicketNest:{ticket["guild_id"]}:{ticket["id"]}'


def embed(ticket, category=None):
    state = ticket["status"]
    colors = {"open": 0x168A83, "claimed": 0xC88722, "closed": 0x69717D}
    next_action = {
        "open": "A member of the support team will assist you shortly.",
        "claimed": "Your assigned support staff can help with the next step.",
        "closing": "Staff can use /ticket close to resume archival if interrupted.",
        "closed": "Staff can reopen this ticket while the channel is retained.",
    }
    card = discord.Embed(
        title=f'Ticket #{ticket["number"]} · {ticket["subject"]}',
        description=next_action.get(state, "Ask the support team for help."),
        color=0xBB3939 if ticket["priority"] == "urgent" else colors.get(state, 0x69717D),
    )
    values = {
        "Status": state.title(),
        "Priority": ticket["priority"].title(),
        "Requester": f'<@{ticket["requester_id"]}>',
        "Assigned": f'<@{ticket["claimed_by"]}>' if ticket["claimed_by"] else "Unassigned",
        "Created": f'<t:{ticket["created_at"]}:f>',
    }
    if category:
        values["Category"] = category
    values["Last activity"] = f'<t:{ticket["last_activity_at"]}:R>'
    values["First staff reply"] = (f'{max(0, ticket["first_staff_response_at"] - ticket["created_at"])}s'
                                    if ticket["first_staff_response_at"] is not None else "Awaiting reply")
    for key, value in values.items():
        card.add_field(name=key, value=value)
    card.set_footer(text="Staff archive conversation history when tickets close.")
    return card


class Tickets:
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.locks = WeakValueDictionary()

    def lock(self, ticket_id):
        lock = self.locks.get(ticket_id)
        if lock is None:
            lock = self.locks[ticket_id] = asyncio.Lock()
        return lock

    async def config(self, guild_id):
        row = await self.db.one("SELECT * FROM guild_config WHERE guild_id=?", (guild_id,))
        if not row:
            raise UserError("Ask an administrator to run /setup first.")
        return row

    async def lookup(self, interaction):
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            raise UserError("Use this action inside a TicketNest ticket channel.")
        row = await self.db.one(
            "SELECT * FROM tickets WHERE guild_id=? AND channel_id=?",
            (interaction.guild.id, interaction.channel_id),
        )
        if not row or interaction.channel.topic != marker(row):
            raise UserError("This channel is not an active TicketNest record.")
        return row

    async def participants(self, ticket):
        return [row[0] for row in await self.db.all(
            "SELECT user_id FROM participants WHERE ticket_id=?", (ticket["id"],)
        )]

    async def authorize(self, interaction, ticket, *, staff=True):
        if support(interaction.user, ticket):
            return
        if not staff and interaction.user.id == ticket["requester_id"]:
            return
        raise UserError("You do not have permission for this ticket action.")

    async def create(self, interaction, category_id, subject, description, answer, question, submission_key=None):
        from .record_views import management_view

        subject, description, answer = subject.strip(), description.strip(), answer.strip()
        if not 1 <= len(subject) <= 80 or not 1 <= len(description) <= 1800 or len(answer) > 500:
            raise UserError("Enter a subject and description within the form limits.")
        guild = interaction.guild
        if not guild or not isinstance(interaction.user, discord.Member) or interaction.user.pending:
            raise UserError("Complete server membership screening before opening a ticket.")
        ticket, config, category = await self.db.reserve(
            guild.id, interaction.user.id, category_id, subject, description, submission_key
        )
        channel = None
        attempted = False
        try:
            if (category["intake_question"] or "") != question or question and not answer:
                raise UserError("The intake form changed. Open it again from the ticket panel.")
            role = valid_role(guild, guild.get_role(ticket["staff_role_id"]))
            parent = guild.get_channel(config["parent_category_id"])
            validate_parent(guild, parent)
            slug = re.sub(r"[^a-z0-9]+", "-", subject.lower()).strip("-")[:64].rstrip("-")
            attempted = True
            channel = await guild.create_text_channel(
                f'ticket-{ticket["number"]}-{slug or "support"}', category=parent,
                topic=marker(ticket),
                overwrites=overwrites(guild, role.id, interaction.user.id),
                reason="TicketNest ticket creation",
            )
            await self.db.execute("UPDATE tickets SET channel_id=? WHERE id=?", (channel.id, ticket["id"]))
            opened = dict(ticket, status="open")
            card = embed(opened, category["label"])
            card.add_field(name="Description", value="See the intake message below.", inline=False)
            message = await channel.send(embed=card, view=management_view(self.bot, opened))
            await self.db.execute("UPDATE tickets SET header_message_id=? WHERE id=?",
                                  (message.id, ticket["id"]))
            await channel.send(description, suppress_embeds=True)
            if question:
                await channel.send(f"{question}\n{answer}", suppress_embeds=True)
            await self.change(ticket, interaction.user, "opened", "status='open'")
            await self.refresh_header(channel, ticket["id"])
        except Exception as error:
            if channel:
                try:
                    await channel.delete(reason="TicketNest failed creation rollback")
                except (discord.HTTPException, discord.RateLimited, OSError):
                    log.warning("ticket_creation_pending guild=%s ticket=%s", guild.id, ticket["id"])
                    await self.audit(guild, config, f'Ticket #{ticket["number"]} needs creation recovery.')
                    raise
                await self.change(ticket, interaction.user.id, "creation_rolled_back",
                                  "status='failed',channel_id=NULL")
            elif not attempted or isinstance(error, (discord.Forbidden, discord.NotFound)) or (
                isinstance(error, discord.HTTPException) and error.status == 400
            ):
                await self.change(ticket, interaction.user.id, "creation_failed", "status='failed'")
            else:
                await self.audit(guild, config, f'Ticket #{ticket["number"]} has an unconfirmed channel creation.')
            raise
        return channel

    async def change(self, ticket, actor, action, assignments, args=()):
        async with self.db.transaction() as conn:
            row = await first(conn, f"""
                UPDATE tickets SET {assignments} WHERE guild_id=? AND id=? AND status=? RETURNING *
            """, (*args, ticket["guild_id"], ticket["id"], ticket["status"]))
            if not row:
                raise UserError("The ticket state changed. Try again.")
            field = {"claim": "claimed_by", "unclaim": "claimed_by", "transfer": "claimed_by",
                     "assigned": "claimed_by", "priority": "priority", "rename": "subject",
                     "category": "category_id"}.get(action, "status")
            if field != "status" and ticket[field] == row[field]:
                return row
            await event(conn, row, actor, action, self.db.now(), previous=ticket[field], new=row[field],
                        reason=row["close_reason"] if action == "closed" else None,
                        metadata={"cycle": row["closure_cycle"]})
            return row

    async def apply(self, interaction, action, value=None, *, expected_cycle=None):
        initial = await self.lookup(interaction)
        async with self.lock(initial["id"]):
            ticket = await self.lookup(interaction)
            if expected_cycle is not None and expected_cycle != ticket["closure_cycle"] and not (
                ticket["status"] == "closing" and expected_cycle + 1 == ticket["closure_cycle"]
            ):
                raise UserError("This confirmation expired. Start the close action again.")
            await self.authorize(interaction, ticket, staff=action not in {"info", "close"})
            guild, channel, user = interaction.guild, interaction.channel, interaction.user
            if action == "info":
                category = await self.db.one("SELECT label FROM categories WHERE id=?", (ticket["category_id"],))
                return embed(ticket, category["label"])
            if action == "close" and ticket["status"] in (*OPEN, "closing"):
                try:
                    return await self.close(interaction, ticket, value)
                finally:
                    await self.refresh_header(channel, ticket["id"])
            if action == "reopen" and ticket["status"] == "closed":
                result = await self.reopen(interaction, ticket, value)
                await self.refresh_header(channel, ticket["id"])
                return result
            if action == "transcript" and ticket["status"] in (*OPEN, "closed", "closing"):
                from .records import find_ticket, record_access

                await find_ticket(self.bot, interaction, transcript=True)
                await self.deliver(guild, channel, ticket)
                await record_access(self.bot, interaction, ticket, "transcript_exported", "html")
                return "Transcript exported to the restricted transcript channel."
            if ticket["status"] not in OPEN:
                raise UserError("This action requires an open ticket.")
            if action == "claim":
                if ticket["claimed_by"]:
                    raise UserError("This ticket is already claimed.")
                await self.change(ticket, user, action, "status='claimed',claimed_by=?", (user.id,))
            elif action == "unclaim":
                if not ticket["claimed_by"] or (ticket["claimed_by"] != user.id and not manager(user)):
                    raise UserError("Only the claimant or an administrator can unclaim this ticket.")
                await self.change(ticket, user, action, "status='open',claimed_by=NULL")
            elif action == "transfer":
                if not support(value, ticket) or value.bot:
                    raise UserError("Choose a member of the ticket’s support team.")
                await self.change(ticket, user, "transfer" if ticket["claimed_by"] else "assigned",
                                  "status='claimed',claimed_by=?", (value.id,))
            elif action == "priority":
                if value not in {"low", "normal", "high", "urgent"}:
                    raise UserError("Choose a valid priority.")
                await self.change(ticket, user, action, "priority=?", (value,))
            elif action == "category":
                category = await self.db.one(
                    "SELECT * FROM categories WHERE guild_id=? AND id=? AND enabled=1 AND archived=0",
                    (guild.id, value),
                )
                config = await self.config(guild.id)
                if not category or (category["support_role_id"] or config["support_role_id"]) != ticket["staff_role_id"]:
                    raise UserError("Choose an enabled category assigned to this ticket’s existing staff role.")
                await self.change(ticket, user, action, "category_id=?", (value,))
            elif action in {"add", "remove"}:
                await self.participant(interaction, ticket, action, value)
            elif action == "rename":
                slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:70]
                if not slug:
                    raise UserError("Enter a name containing letters or numbers.")
                await channel.edit(name=f'ticket-{ticket["number"]}-{slug}')
                await self.change(ticket, user, action, "subject=?", (value,))
            await self.refresh_header(channel, ticket["id"])
            return {
                "claim": "Ticket claimed.", "unclaim": "Ticket unclaimed.",
                "transfer": "Ticket transferred.", "priority": "Priority updated.",
                "add": "Participant added.", "remove": "Participant removed.",
                "rename": "Ticket renamed.",
                "category": "Category updated.",
            }[action]

    async def refresh_header(self, channel, ticket_id):
        from .record_views import management_view

        row = await self.db.one(
            "SELECT tickets.*,categories.label FROM tickets JOIN categories ON category_id=categories.id "
            "WHERE tickets.id=?", (ticket_id,)
        )
        if row["channel_id"] == channel.id and row["header_message_id"]:
            try:
                message = await channel.fetch_message(row["header_message_id"])
                card = embed(row, row["label"])
                card.add_field(name="Added participants", value=str(len(await self.participants(row))))
                recent = await history(self.db, row, limit=5)
                card.add_field(name="Recent activity", inline=False, value="\n".join(
                    f'<t:{item["timestamp"]}:R> · {label(item["event_type"])}'
                    for item in recent if item["event_type"] not in {"transcript_accessed", "transcript_exported", "feedback"}
                ) or "Ticket opened")
                await message.edit(embed=card, view=management_view(self.bot, row))
            except (discord.HTTPException, discord.RateLimited, OSError):
                log.warning("ticket_header_update_failed ticket=%s", ticket_id)

    async def participant(self, interaction, ticket, action, member):
        if (member.guild.id != ticket["guild_id"] or member.id == ticket["requester_id"]
                or member.bot or support(member, ticket)):
            raise UserError("Choose a server member without inherent ticket access.")
        previous = set(await self.participants(ticket))
        if (action == "add") == (member.id in previous):
            raise UserError("That member’s participation is already in the requested state.")
        guild, channel, user = interaction.guild, interaction.channel, interaction.user
        updated = previous | {member.id} if action == "add" else previous - {member.id}
        async with self.db.transaction() as conn:
            if action == "remove":
                await conn.execute("DELETE FROM participants WHERE ticket_id=? AND user_id=?", (ticket["id"], member.id))
            else:
                await conn.execute("INSERT INTO participants VALUES (?,?,?)", (ticket["id"], member.id, user.id))
            await conn.execute("UPDATE tickets SET permissions_dirty=1,maintenance_retry_at=0 WHERE id=?",
                               (ticket["id"],))
            await event(conn, ticket, user, action, self.db.now(),
                        previous=member.id if action == "remove" else None,
                        new=member.id if action == "add" else None)
        try:
            await channel.edit(overwrites=overwrites(
                guild, ticket["staff_role_id"], ticket["requester_id"], updated
            ))
        except (discord.HTTPException, discord.RateLimited, OSError) as error:
            config = await self.config(guild.id)
            await self.audit(guild, config, f'Check participant permissions on ticket #{ticket["number"]}.')
            raise UserError("Discord has not confirmed the access change. TicketNest will retry it.") from error
        await self.db.execute("UPDATE tickets SET permissions_dirty=0 WHERE id=?", (ticket["id"],))

    async def deliver(self, guild, channel, ticket, blob=None):
        config = await self.config(guild.id)
        route = await self.db.one("SELECT channel_id FROM log_routes WHERE guild_id=? AND kind='transcript'", (guild.id,))
        destination = await guild.fetch_channel(route[0] if route else config["transcript_channel_id"])
        ticket_role = guild.get_role(ticket["staff_role_id"]) if config["archive_access"] == "staff" else None
        validate_destination(guild, destination, ticket_role, upload=True)
        if destination.id == channel.id:
            raise UserError("The transcript destination must be separate from the ticket channel.")
        if not channel.permissions_for(guild.me).read_message_history:
            raise UserError("The bot needs Read Message History in the ticket channel.")
        file = make_file(blob, "html", guild.filesize_limit) if blob is not None else await export(
            self.bot, channel, ticket, guild.filesize_limit
        )
        try:
            destination = await guild.fetch_channel(destination.id)
            validate_destination(guild, destination, ticket_role, upload=True)
            message = await destination.send(f'Ticket #{ticket["number"]} transcript · Keep downloaded copies private.',
                                             file=file, allowed_mentions=discord.AllowedMentions.none())
        finally:
            file.close()
            file.fp.close()
        return destination.id, message.id

    async def close(self, interaction, ticket, reason):
        from .views import RatingView

        user, guild, channel = interaction.user, interaction.guild, interaction.channel
        if ticket["status"] == "closing" and not support(user, ticket):
            raise UserError("Ask staff to retry this closure.")
        if ticket["status"] != "closing":
            if not reason or not reason.strip():
                raise UserError("Enter a closure reason.")
            ticket = await self.change(ticket, user, "closing",
                                       "status='closing',close_reason=?,closed_at=NULL,closure_cycle=closure_cycle+1,"
                                       "transcript_status='pending',transcript_message_id=NULL,transcript_channel_id=NULL,"
                                       "permissions_dirty=1,maintenance_retry_at=0",
                                       (reason.strip(),))
        config = await self.config(guild.id)
        participants = await self.participants(ticket)
        try:
            await channel.edit(overwrites=overwrites(
                guild, ticket["staff_role_id"], ticket["requester_id"], participants, config["close_access"]
            ))
            await self.db.execute("UPDATE tickets SET permissions_dirty=0 WHERE id=?", (ticket["id"],))
            if ticket["transcript_status"] != "delivered":
                try:
                    blob = await saved(self.bot, ticket, ticket["closure_cycle"])
                except UserError:
                    blob = await capture(self.bot, channel, ticket)
                destination, message = await self.deliver(guild, channel, ticket, blob)
                ticket = await self.change(ticket, user, "transcript_delivered",
                                           "transcript_status='delivered',transcript_message_id=?,transcript_channel_id=?",
                                           (message, destination))
            ticket = await self.change(ticket, user, "closed", "status='closed',closed_at=?", (self.db.now(),))
        except (UserError, discord.HTTPException, discord.RateLimited, OSError):
            if ticket["transcript_status"] != "delivered":
                if ticket["transcript_status"] != "failed":
                    await self.change(ticket, user, "transcript_failed", "transcript_status='failed'")
            await self.audit(guild, config, f'Ticket #{ticket["number"]} needs a staff closure retry.')
            raise
        requester = guild.get_member(ticket["requester_id"])
        if requester and config["ratings_enabled"]:
            try:
                await requester.send(
                    f'How was your support experience in {guild.name}? Ticket #{ticket["number"]} · Optional feedback',
                    view=RatingView(self.bot, ticket["id"], ticket["closure_cycle"]),
                )
            except (discord.HTTPException, discord.RateLimited, OSError):
                log.info("rating_dm_unavailable ticket=%s", ticket["id"])
        return "Ticket closed and transcript archived."

    async def reopen(self, interaction, ticket, override):
        guild, user = interaction.guild, interaction.user
        valid_role(guild, guild.get_role(ticket["staff_role_id"]))
        participants = await self.participants(ticket)
        async with self.db.transaction() as conn:
            config = await first(conn, "SELECT * FROM guild_config WHERE guild_id=?", (guild.id,))
            count = await active_count(conn, guild.id, ticket["requester_id"])
            if count >= config["open_limit"] and not (override and manager(user)):
                raise UserError("The requester is at the open limit. An administrator can override it.")
            await conn.execute("UPDATE tickets SET status='open',claimed_by=NULL,last_activity_at=?,"
                               "reminder_sent_at=NULL,permissions_dirty=1,maintenance_retry_at=0 WHERE id=?",
                               (self.db.now(), ticket["id"]))
            await event(conn, ticket, user, "reopened", self.db.now(), previous="closed", new="open")
        try:
            await interaction.channel.edit(overwrites=overwrites(
                guild, ticket["staff_role_id"], ticket["requester_id"], participants
            ))
        except (discord.HTTPException, discord.RateLimited, OSError) as error:
            await self.audit(guild, config, f'Check reopened permissions on ticket #{ticket["number"]}.')
            raise UserError("Ticket reopened. Discord has not confirmed access changes. TicketNest will retry them.") from error
        await self.db.execute("UPDATE tickets SET permissions_dirty=0 WHERE id=?", (ticket["id"],))
        if not ticket["header_message_id"]:
            from .record_views import management_view

            msg = await interaction.channel.send(
                embed=embed(dict(ticket, status="open", claimed_by=None)),
                view=management_view(self.bot, dict(ticket, status="open"))
            )
            await self.db.execute("UPDATE tickets SET header_message_id=? WHERE id=?", (msg.id, ticket["id"]))
        return "Ticket reopened."

    async def reopen_record(self, interaction, ticket, override=False):
        guild = interaction.guild
        async with self.lock(ticket["id"]):
            ticket = await self.db.one("SELECT * FROM tickets WHERE guild_id=? AND id=?", (guild.id,ticket["id"]))
            if not ticket or not support(interaction.user, ticket) or ticket["status"] != "closed":
                raise UserError("This ticket cannot be reopened.")
            config = await self.config(guild.id)
            channel = None
            if ticket["channel_id"]:
                try:
                    channel = await guild.fetch_channel(ticket["channel_id"])
                except discord.NotFound:
                    pass
            if channel and (not isinstance(channel, discord.TextChannel) or channel.topic != marker(ticket)):
                raise UserError("The original ticket channel identity does not match.")
            created = channel is None
            if created:
                count = await self.db.one("""
                    SELECT count(*) FROM tickets WHERE guild_id=? AND requester_id=?
                    AND status IN ('creating','open','claimed','closing')
                """, (guild.id, ticket["requester_id"]))
                if count[0] >= config["open_limit"] and not (override and manager(interaction.user)):
                    raise UserError("The requester is at the open limit. An administrator can override it.")
                parent = guild.get_channel(config["parent_category_id"])
                validate_parent(guild, parent)
                role = valid_role(guild, guild.get_role(ticket["staff_role_id"]))
                # Keep the replacement closed until the existing record is bound and reopened.
                channel = await guild.create_text_channel(
                    f'ticket-{ticket["number"]}-reopened', category=parent, topic=marker(ticket),
                    overwrites=overwrites(guild, role.id, ticket["requester_id"], access="hidden"),
                    reason="TicketNest historical ticket reopening",
                )
                try:
                    await self.db.execute("UPDATE tickets SET channel_id=?,header_message_id=NULL WHERE id=?",
                                          (channel.id, ticket["id"]))
                except Exception:
                    await channel.delete(reason="TicketNest replacement channel rollback")
                    raise
                ticket = dict(ticket, channel_id=channel.id, header_message_id=None)
            ctx = SimpleNamespace(guild=guild, user=interaction.user, channel=channel)
            result = await self.reopen(ctx, ticket, override)
            await self.refresh_header(channel, ticket["id"])
            return f"{result} {channel.mention}"

    async def audit(self, guild, config, message):
        await self.db.execute("""
            INSERT INTO server_events(guild_id,event_type,timestamp,metadata_json) VALUES (?,'diagnostic',?,?)
        """, (guild.id, self.db.now(), json.dumps({"message": message})))
