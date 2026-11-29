import re

import discord

from .db import UserError
from .records import capture, clip, entries, event_text, find_ticket, history, make_file, pages, record_access, safe, saved, summary
from .views import SafeModal, SafeView, respond


async def export_to_staff(bot, interaction, ticket, format):
    blob = await saved(bot, ticket)
    file = make_file(blob, format, interaction.guild.filesize_limit)
    try:
        await record_access(bot, interaction, ticket, "transcript_exported", format)
        await interaction.followup.send(
            "Private export. Downloaded files can be shared outside Discord’s permissions.",
            file=file, ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
        )
    finally:
        file.close()
        file.fp.close()


class SearchForm(SafeModal, title="Search transcript"):
    keyword = discord.ui.TextInput(label="Keyword", max_length=100, required=False)

    def __init__(self, viewer):
        super().__init__(timeout=120)
        self.viewer = viewer

    async def on_submit(self, interaction):
        viewer = self.viewer
        await viewer.update(interaction, keyword=self.keyword.value.strip(), page=0)


class RecordViewer(SafeView):
    def __init__(self, bot, interaction, ticket, *, mode="transcript", keyword=""):
        super().__init__(timeout=900)
        self.bot, self.guild_id, self.owner, self.number = bot, ticket["guild_id"], interaction.user.id, ticket["number"]
        self.mode, self.keyword, self.kind, self.page = mode, keyword, "all", 0
        if mode == "activity":
            for item in (self.filter, self.search, self.formats):
                self.remove_item(item)

    async def authorised(self, interaction):
        if interaction.guild_id != self.guild_id or interaction.user.id != self.owner:
            raise UserError("Open your own record viewer.")
        return await find_ticket(self.bot, interaction, self.number, transcript=self.mode == "transcript")

    async def card(self, ticket):
        if self.mode == "activity":
            rows = [(row["timestamp"], row["id"], event_text(row, details=False), event_text(row))
                    for row in await history(self.bot.db, ticket)]
            detail = "Chronological ticket management history."
        else:
            blob = await saved(self.bot, ticket)
            rows = entries(blob, self.kind, self.keyword)
            detail = "\n".join(summary(blob))
        output = pages(rows)
        self.page = (len(output) - 1 if self.page == -1 else max(0, min(self.page, len(output) - 1)))
        self.first.disabled = self.previous.disabled = self.page == 0
        self.next.disabled = self.last.disabled = self.page == len(output) - 1
        card = discord.Embed(title=f'Ticket #{self.number} · {self.mode.title()}',
                             description=output[self.page], colour=0x168A83)
        card.add_field(name="Record details", value=clip(safe(detail), 1000), inline=False)
        search = f" · {self.kind.title()}" + (" · Search active" if self.keyword else "") if self.mode == "transcript" else ""
        card.set_footer(text=f"Page {self.page + 1} of {len(output)}{search}")
        return card

    async def update(self, interaction, *, page, kind=None, keyword=None):
        ticket = await self.authorised(interaction)
        await interaction.response.defer()
        self.page = page
        if kind:
            self.kind = kind
        if keyword is not None:
            self.keyword = keyword
        card = await self.card(ticket)
        await interaction.edit_original_response(embed=card, view=self, allowed_mentions=discord.AllowedMentions.none())

    @discord.ui.button(label="First", row=0)
    async def first(self, interaction, button):
        await self.update(interaction, page=0)

    @discord.ui.button(label="Previous", row=0)
    async def previous(self, interaction, button):
        await self.update(interaction, page=self.page - 1 if self.page else 0)

    @discord.ui.button(label="Next", row=0)
    async def next(self, interaction, button):
        await self.update(interaction, page=self.page + 1)

    @discord.ui.button(label="Last", row=0)
    async def last(self, interaction, button):
        await self.update(interaction, page=-1)

    @discord.ui.button(label="Search", row=0)
    async def search(self, interaction, button):
        await self.authorised(interaction)
        await interaction.response.send_modal(SearchForm(self))

    @discord.ui.select(placeholder="Filter conversation", row=1, options=[
        discord.SelectOption(label=name.title(), value=name) for name in ("all", "staff", "customer", "system")
    ])
    async def filter(self, interaction, select):
        await self.update(interaction, page=0, kind=select.values[0])

    @discord.ui.select(placeholder="Export transcript", row=2, options=[
        discord.SelectOption(label=name.upper(), value=name) for name in ("html", "txt", "json", "csv")
    ])
    async def formats(self, interaction, select):
        await interaction.response.defer(ephemeral=True, thinking=True)
        ticket = await self.authorised(interaction)
        await export_to_staff(self.bot, interaction, ticket, select.values[0])


async def show(bot, interaction, number=None, *, mode="transcript", keyword=""):
    await interaction.response.defer(ephemeral=True, thinking=True)
    ticket = await find_ticket(bot, interaction, number, transcript=mode == "transcript")
    if mode == "transcript":
        await prepare(bot, interaction, ticket)
    viewer = RecordViewer(bot, interaction, ticket, mode=mode, keyword=keyword)
    card = await viewer.card(ticket)
    if mode == "transcript":
        await record_access(bot, interaction, ticket, "transcript_accessed")
    await interaction.followup.send(embed=card, view=viewer, ephemeral=True,
                                    allowed_mentions=discord.AllowedMentions.none())


async def prepare(bot, interaction, ticket):
    from .tickets import marker

    async with bot.tickets.lock(ticket["id"]):
        ticket = await find_ticket(bot, interaction, ticket["number"], transcript=True)
        if ticket["status"] in ("open", "claimed") or ticket["status"] == "closed" and ticket["transcript_status"] == "delivered":
            active = ticket["status"] in ("open", "claimed")
            if not active:
                try:
                    await saved(bot, ticket)
                    return
                except UserError:
                    pass
            if ticket["channel_id"]:
                channel = await interaction.guild.fetch_channel(ticket["channel_id"])
                if isinstance(channel, discord.TextChannel) and channel.topic == marker(ticket):
                    await capture(bot, channel, ticket, preview=active)


class RecordButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"tn:record:(?P<number>[0-9]{1,16}):(?P<action>view|activity|html|txt|reopen)"):
    def __init__(self, bot, number, action):
        self.bot, self.number, self.action = bot, number, action
        labels = {"view": "View transcript", "activity": "View activity", "html": "Export HTML",
                  "txt": "Export TXT", "reopen": "Reopen ticket"}
        super().__init__(discord.ui.Button(label=labels[action], custom_id=f"tn:record:{number}:{action}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(interaction.client, int(match["number"]), match["action"])

    async def callback(self, interaction):
        from .views import fail

        try:
            if self.action in ("view", "activity"):
                await show(self.bot, interaction, self.number,
                           mode="transcript" if self.action == "view" else "activity")
            else:
                await interaction.response.defer(ephemeral=True, thinking=True)
                ticket = await find_ticket(self.bot, interaction, self.number, transcript=self.action != "reopen")
                if self.action == "reopen":
                    await respond(interaction, await self.bot.tickets.reopen_record(interaction, ticket))
                else:
                    await prepare(self.bot, interaction, ticket)
                    await export_to_staff(self.bot, interaction, ticket, self.action)
        except Exception as error:
            await fail(interaction, error)


def summary_view(bot, number, *, closed=False, reopen=False):
    view = discord.ui.View(timeout=None)
    actions = ["activity"]
    if closed:
        actions += ["view", "html", "txt"]
    if reopen:
        actions.append("reopen")
    for action in actions:
        view.add_item(RecordButton(bot, number, action))
    return view


class ManageSelect(SafeView):
    def __init__(self, bot, owner, ticket, action):
        super().__init__(timeout=120)
        self.bot, self.owner, self.ticket, self.action = bot, owner, ticket, action
        if action == "transfer":
            item = discord.ui.UserSelect(placeholder="Select a staff member")
        else:
            item = discord.ui.Select(placeholder="Select priority", options=[
                discord.SelectOption(label=level.title(), value=level)
                for level in ("low", "normal", "high", "urgent")
            ])
        item.callback = self.selected
        self.add_item(item)

    async def selected(self, interaction):
        from .views import apply_action

        if interaction.user.id != self.owner or interaction.channel_id != self.ticket["channel_id"]:
            raise UserError("Open your own ticket management control.")
        value = self.children[0].values[0]
        await apply_action(self.bot, interaction, self.action, value)
        self.stop()


class ManageButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"tn:manage:(?P<action>claim|unclaim|transfer|priority|close|retry)"):
    def __init__(self, bot, action):
        self.bot, self.action = bot, action
        label = {"priority": "Change priority", "retry": "Retry close"}.get(action, action.title())
        style = discord.ButtonStyle.danger if action in {"close", "retry"} else discord.ButtonStyle.secondary
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"tn:manage:{action}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(interaction.client, match["action"])

    async def callback(self, interaction):
        from .views import apply_action, begin_close, fail

        try:
            if self.action in ("close", "retry"):
                await begin_close(self.bot, interaction)
            elif self.action in ("claim", "unclaim"):
                await apply_action(self.bot, interaction, self.action)
            else:
                ticket = await find_ticket(self.bot, interaction)
                if ticket["status"] not in ("open", "claimed"):
                    raise UserError("This action requires an open ticket.")
                await interaction.response.send_message(
                    "Choose an option.", ephemeral=True,
                    view=ManageSelect(self.bot, interaction.user.id, ticket, self.action),
                )
        except Exception as error:
            await fail(interaction, error)


def management_view(bot, ticket):
    state = ticket["status"]
    view = summary_view(bot, ticket["number"], closed=state == "closed", reopen=state == "closed")
    if state in ("open", "claimed"):
        actions = ["claim" if state == "open" else "unclaim", "transfer", "priority", "close"]
        view.add_item(RecordButton(bot, ticket["number"], "view"))
    else:
        actions = ["retry"] if state == "closing" else []
    for action in actions:
        view.add_item(ManageButton(bot, action))
    return view
