import json
import logging

import discord
from discord.ext import tasks

from .db import UserError
from .permissions import validate_destination
from .record_views import summary_view
from .records import COLORS, event_text, label, safe, saved, summary
from .transcripts import redact


ROUTES = {"closed": "closed", "feedback": "feedback", "creation_failed": "diagnostics",
          "transcript_failed": "diagnostics", "creation_rolled_back": "diagnostics", "diagnostic": "diagnostics"}


async def administrative(bot, interaction, action, metadata):
    await bot.db.execute("""
        INSERT INTO server_events(guild_id,actor_id,actor_name,event_type,timestamp,metadata_json)
        VALUES (?,?,?,?,?,?)
    """, (interaction.guild_id, interaction.user.id, interaction.user.display_name,
          action, bot.db.now(), json.dumps(metadata)))


class Audit:
    def __init__(self, bot):
        self.bot = bot

    @tasks.loop(seconds=15)
    async def run(self):
        try:
            await self.bot.maintenance.refresh_headers()
            await self.flush()
        except Exception as error:
            logging.getLogger(__name__).warning("audit_flush_failed error=%s", type(error).__name__)

    async def flush(self):
        for table in ("events", "server_events"):
            rows = await self.bot.db.all(f"""
                SELECT * FROM {table} WHERE delivery='pending'
                AND guild_id IN (SELECT guild_id FROM guild_config) ORDER BY id LIMIT 100
            """)
            for row in rows:
                guild = self.bot.get_guild(row["guild_id"])
                if not guild or guild.unavailable:
                    continue
                try:
                    await self.publish(guild, dict(row), table)
                except (discord.HTTPException, discord.RateLimited, OSError, UserError):
                    # Rotate failures so an unavailable destination can't starve newer events.
                    await self.bot.db.execute(f"UPDATE {table} SET delivery='retry' WHERE id=?", (row["id"],))
                else:
                    await self.bot.db.execute(f"UPDATE {table} SET delivery='sent' WHERE id=?", (row["id"],))

    async def retry(self):
        for table in ("events", "server_events"):
            await self.bot.db.execute(f"UPDATE {table} SET delivery='pending' WHERE delivery='retry'")

    async def publish(self, guild, row, table):
        db = self.bot.db
        config = await self.bot.tickets.config(guild.id)
        action = row["event_type"]
        kind = ROUTES.get(action, "activity")
        route = await db.one("SELECT channel_id FROM log_routes WHERE guild_id=? AND kind=?", (guild.id, kind))
        destination = await guild.fetch_channel(route[0] if route else config["log_channel_id"])
        ticket = None
        role_id = config["support_role_id"]
        if table == "events":
            ticket = await db.one("SELECT * FROM tickets WHERE guild_id=? AND id=?", (guild.id, row["ticket_id"]))
            role_id = ticket["staff_role_id"]
        role = guild.get_role(role_id)
        if kind == "closed" and config["archive_access"] == "admins":
            role = None
        validate_destination(guild, destination, role)
        card = discord.Embed(title=label(action), colour=COLORS.get(action, 0x69717D))
        card.description = f'{safe(redact(event_text(row, details=False), self.bot.settings.token))}\n<t:{row["timestamp"]}:F>'
        view = None
        if table == "server_events":
            detail = json.loads(row["metadata_json"])
            if detail:
                card.add_field(name="Details", value=safe(redact(
                    "\n".join(f"{key.replace('_', ' ').title()} · {value}" for key, value in detail.items()),
                    self.bot.settings.token,
                ))[:1000], inline=False)
        if ticket:
            closed = action == "closed"
            card.title = f'{label(action)} · Ticket #{ticket["number"]}'
            card.add_field(name="Ticket", value=f'{ticket["status"].title()} · {ticket["priority"].title()}'
                           + (f' · <#{ticket["channel_id"]}>' if ticket["channel_id"] else ""), inline=False)
            detail = event_text(row)
            if detail != event_text(row, details=False):
                card.add_field(name="Change", value=safe(redact(detail, self.bot.settings.token))[:1000], inline=False)
            if closed:
                try:
                    blob = await saved(self.bot, ticket, json.loads(row["metadata_json"]).get("cycle"))
                except UserError:
                    pass
                else:
                    meta = blob["metadata"]
                    details = summary(blob)
                    card.add_field(name=safe(meta["subject"])[:240], inline=False,
                                   value=f'Opened <t:{meta["created_at"]}:F>\nClosed <t:{row["timestamp"]}:F>\n'
                                   + safe("\n".join(details[:1] + details[3:-2]))[:900])
            view = summary_view(self.bot, ticket["number"], closed=closed, reopen=closed and ticket["status"] == "closed")
        await destination.send(embed=card, view=view, allowed_mentions=discord.AllowedMentions.none())
