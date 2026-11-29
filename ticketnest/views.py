import logging
import re

import discord

from .db import UserError, event, first
from .permissions import support


log = logging.getLogger(__name__)


async def respond(interaction, message):
    kwargs = {"ephemeral": True, "allowed_mentions": discord.AllowedMentions.none()}
    if isinstance(message, discord.Embed):
        kwargs["embed"] = message
    else:
        kwargs["content"] = message
    if interaction.response.is_done():
        return await interaction.followup.send(**kwargs)
    return await interaction.response.send_message(**kwargs)


async def fail(interaction, error):
    if isinstance(error, UserError):
        return await respond(interaction, str(error))
    log.warning("interaction_failed error=%s guild=%s", type(error).__name__, interaction.guild_id)
    return await respond(interaction, "Discord or storage could not complete that action. Check with staff before retrying.")


class SafeView(discord.ui.View):
    async def on_error(self, interaction, error, item):
        await fail(interaction, error)


class SafeModal(discord.ui.Modal):
    async def on_error(self, interaction, error):
        await fail(interaction, error)


async def panel_categories(bot, guild_id):
    return await bot.db.all(
        "SELECT * FROM categories WHERE guild_id=? AND enabled=1 AND archived=0 ORDER BY id LIMIT 25",
        (guild_id,),
    )


async def check_panel(bot, interaction):
    if not interaction.guild_id or not interaction.message:
        raise UserError("Open the ticket panel in your server.")
    config = await bot.tickets.config(interaction.guild_id)
    if (interaction.channel_id != config["panel_channel_id"]
            or interaction.message.id != config["panel_message_id"]):
        raise UserError("This panel has been replaced. Use your server’s current panel.")
    return config


class PanelSelect(discord.ui.Select):
    def __init__(self, bot, categories):
        self.bot = bot
        options = [
            discord.SelectOption(label=row["label"], value=str(row["id"]),
                                 description=row["description"], emoji=row["emoji"])
            for row in categories
        ]
        super().__init__(custom_id="ticketnest:category:v1", placeholder="Choose a support category",
                         options=options or [discord.SelectOption(label="No categories available", value="0")],
                         disabled=not options)

    async def callback(self, interaction):
        config = await check_panel(self.bot, interaction)
        value = self.values[0]
        if not re.fullmatch(r"[0-9]{1,18}", value):
            raise UserError("This category is unavailable.")
        category = await self.bot.db.one(
            "SELECT * FROM categories WHERE guild_id=? AND id=? AND enabled=1 AND archived=0",
            (interaction.guild_id, int(value)),
        )
        if not category:
            raise UserError("This category is unavailable. Ask staff to refresh the panel.")
        await interaction.response.send_modal(Intake(self.bot, category, interaction.user.id, config["panel_message_id"]))


class PanelView(SafeView):
    def __init__(self, bot, categories=()):
        super().__init__(timeout=None)
        self.add_item(PanelSelect(bot, categories))


def panel_embed(config):
    retention = (
        f'Ticket channels are kept for {config["retention_days"]} days after successful archival.'
        if config["retention_days"] else "Closed ticket channels have no automatic cleanup."
    )
    return discord.Embed(
        title="How can we help?",
        description=("Choose a category to open a private support ticket. Share only what the team needs. "
                     "Keep passwords and payment card details out of the form.\n\n"
                     f"Staff archive conversation history. {retention} "
                     "Server administrators can access private ticket channels."),
        color=0x168A83,
    )


class Intake(SafeModal, title="Create a ticket"):
    subject = discord.ui.TextInput(label="Subject", max_length=80)
    description = discord.ui.TextInput(label="How can we help?", style=discord.TextStyle.paragraph, max_length=1800,
                                      placeholder="Keep passwords and payment card details private.")

    def __init__(self, bot, category, user_id, panel_message_id):
        super().__init__(timeout=300)
        self.bot, self.category = bot, category
        self.user_id, self.panel_message_id = user_id, panel_message_id
        self.question = category["intake_question"] or ""
        if self.question:
            self.answer = discord.ui.TextInput(label=self.question, max_length=500)
            self.add_item(self.answer)

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        if interaction.user.id != self.user_id or interaction.guild_id != self.category["guild_id"]:
            raise UserError("This form belongs to a different user or server.")
        config = await self.bot.tickets.config(interaction.guild_id)
        if config["panel_message_id"] != self.panel_message_id:
            raise UserError("The panel has changed. Open the form again.")
        channel = await self.bot.tickets.create(
            interaction, self.category["id"], self.subject.value, self.description.value,
            self.answer.value if self.question else "", self.question,
            self.custom_id,
        )
        await respond(interaction, f"Your ticket is ready in {channel.mention}.")


class CloseForm(SafeModal, title="Confirm ticket closure"):
    reason = discord.ui.TextInput(label="Reason for closing", style=discord.TextStyle.paragraph, max_length=500)

    def __init__(self, bot, owner, ticket):
        super().__init__(timeout=300)
        self.bot, self.owner, self.ticket = bot, owner, ticket

    async def on_submit(self, interaction):
        if interaction.user.id != self.owner:
            raise UserError("This confirmation belongs to another user.")
        current = await self.bot.tickets.lookup(interaction)
        if current["id"] != self.ticket["id"] or current["closure_cycle"] != self.ticket["closure_cycle"]:
            raise UserError("This confirmation expired. Start the close action again.")
        await apply_action(self.bot, interaction, "close", self.reason.value,
                           expected_cycle=self.ticket["closure_cycle"])


async def apply_action(bot, interaction, action, value=None, *, expected_cycle=None):
    await interaction.response.defer(ephemeral=True, thinking=True)
    result = await bot.tickets.apply(interaction, action, value, expected_cycle=expected_cycle)
    await respond(interaction, result)


async def begin_close(bot, interaction):
    ticket = await bot.tickets.lookup(interaction)
    await bot.tickets.authorize(interaction, ticket, staff=False)
    if ticket["status"] not in {"open", "claimed", "closing"}:
        raise UserError("This ticket is already closed or unavailable.")
    if ticket["status"] == "closing" and not support(interaction.user, ticket):
        raise UserError("Ask staff to retry this closure.")
    await interaction.response.send_modal(CloseForm(bot, interaction.user.id, ticket))


class TicketView(SafeView):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.primary, custom_id="ticketnest:claim:v1")
    async def claim(self, interaction, button):
        await apply_action(self.bot, interaction, "claim")

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="ticketnest:close:v1")
    async def close(self, interaction, button):
        await begin_close(self.bot, interaction)

    @discord.ui.button(label="Transcript", style=discord.ButtonStyle.secondary, custom_id="ticketnest:export:v1")
    async def transcript(self, interaction, button):
        from .record_views import show

        await show(self.bot, interaction)


class RatingButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"ticketnest:rate:v1:(?P<ticket>[0-9]{1,19}):(?P<cycle>[0-9]{1,10}):(?P<score>[1-5])"):
    def __init__(self, bot, ticket_id, cycle, score):
        self.bot, self.ticket_id, self.cycle, self.score = bot, ticket_id, cycle, score
        super().__init__(discord.ui.Button(
            label=str(score), style=discord.ButtonStyle.secondary,
            custom_id=f"ticketnest:rate:v1:{ticket_id}:{cycle}:{score}",
        ))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(interaction.client, *(int(match[name]) for name in ("ticket", "cycle", "score")))

    async def callback(self, interaction):
        try:
            if interaction.guild_id is not None or self.ticket_id >= 2**63:
                raise UserError("Use the rating buttons in your original DM.")
            async with self.bot.db.transaction() as conn:
                row = await first(conn, """
                INSERT INTO ratings(ticket_id,closure_cycle,requester_id,score,created_at)
                SELECT id,closure_cycle,requester_id,?,? FROM tickets
                WHERE id=? AND closure_cycle=? AND requester_id=? AND status='closed'
                ON CONFLICT(ticket_id,closure_cycle) DO NOTHING
                RETURNING ticket_id
                """, (self.score, self.bot.db.now(), self.ticket_id, self.cycle, interaction.user.id))
                if row:
                    ticket = await first(conn, "SELECT * FROM tickets WHERE id=?", (self.ticket_id,))
                    await event(conn, ticket, interaction.user, "feedback", self.bot.db.now(),
                                new=self.score, metadata={"cycle": self.cycle})
            await respond(interaction, "Thanks for rating your support experience." if row
                          else "This rating is unavailable or has already been recorded.")
        except Exception as error:
            await fail(interaction, error)


class RatingView(SafeView):
    def __init__(self, bot, ticket_id, cycle):
        super().__init__(timeout=None)
        for score in range(1, 6):
            self.add_item(RatingButton(bot, ticket_id, cycle, score))
