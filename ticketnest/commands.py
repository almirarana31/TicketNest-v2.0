import statistics
from collections import Counter

import discord
from discord import app_commands
from .audit import administrative

from .db import UserError, event, first
from .permissions import manager, valid_role, validate_destination, validate_parent
from .views import PanelView, SafeView, apply_action, begin_close, fail, panel_categories, panel_embed, respond


def require_admin(interaction):
    if not interaction.guild or not manager(interaction.user):
        raise UserError("Only a server administrator can change TicketNest configuration.")
    return interaction.guild


def settings_embed(config):
    text = (
        f'Support role <@&{config["support_role_id"]}>\n'
        f'Ticket category <#{config["parent_category_id"]}>\n'
        f'Staff log <#{config["log_channel_id"]}>\n'
        f'Transcripts <#{config["transcript_channel_id"]}>\n'
        f'Open limit {config["open_limit"]} · Cooldown {config["cooldown_seconds"]} seconds\n'
        f'Inactivity {config["inactivity_hours"]} hours · Retention {config["retention_days"]} days\n'
        f'Closed ticket access {config["close_access"]} · Rating DMs {"on" if config["ratings_enabled"] else "off"}'
    )
    return discord.Embed(title="TicketNest configuration", description=text, color=0x168A83)


async def staff_roles(bot, interaction):
    config = await bot.tickets.config(interaction.guild_id)
    if manager(interaction.user):
        return None
    roles = {role.id for role in interaction.user.roles} if isinstance(interaction.user, discord.Member) else set()
    overrides = await bot.db.all(
        "SELECT DISTINCT support_role_id FROM categories WHERE guild_id=? AND support_role_id IS NOT NULL "
        "UNION SELECT DISTINCT staff_role_id FROM tickets WHERE guild_id=?",
        (interaction.guild_id, interaction.guild_id),
    )
    matching = sorted(roles & ({row[0] for row in overrides} | {config["support_role_id"]}))
    if not matching:
        raise UserError("This command is restricted to support staff.")
    return matching


def scoped_roles(guild_id, role_ids):
    if role_ids is None:
        return "guild_id=?", (guild_id,)
    return f'guild_id=? AND staff_role_id IN ({",".join("?" for _ in role_ids)})', (guild_id, *role_ids)


async def aggregate(db, scope, args):
    rows = await db.all(f"""
        SELECT tickets.*, categories.label FROM tickets JOIN categories ON category_id=categories.id
        WHERE ({scope.replace("guild_id", "tickets.guild_id")})
        AND status IN ('open','claimed','closed','closing')
    """, args)
    ratings = await db.one(f"""
        SELECT avg(score),count(*) FROM ratings JOIN tickets ON ticket_id=tickets.id WHERE {scope}
    """, args)
    return rows, ratings


class PurgeView(SafeView):
    def __init__(self, bot, interaction, number):
        super().__init__(timeout=120)
        self.bot, self.guild_id, self.user_id, self.number = (
            bot, interaction.guild_id, interaction.user.id, number
        )

    @discord.ui.button(label="Purge stored transcript references", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction, button):
        guild = require_admin(interaction)
        if guild.id != self.guild_id or interaction.user.id != self.user_id:
            raise UserError("This confirmation belongs to another administrator.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        row = await self.bot.db.one("SELECT id FROM tickets WHERE guild_id=? AND number=?",
                                    (guild.id, self.number))
        if not row:
            raise UserError("That ticket number is unavailable.")
        async with self.bot.tickets.lock(row["id"]):
            async with self.bot.db.transaction() as conn:
                cursor = await conn.execute("""
                    UPDATE tickets SET transcript_message_id=NULL,transcript_channel_id=NULL,intake=NULL,
                        transcript_status='purged'
                    WHERE guild_id=? AND number=? AND status='closed'
                """, (guild.id, self.number))
                count = cursor.rowcount
                await cursor.close()
                if count:
                    await conn.execute("DELETE FROM transcript_records WHERE guild_id=? AND ticket_id=?",
                                       (guild.id, row["id"]))
                    ticket = await first(conn, "SELECT * FROM tickets WHERE id=?", (row["id"],))
                    await event(conn, ticket, interaction.user, "transcript_purged", self.bot.db.now())
        if not count:
            raise UserError("Only closed tickets can be purged.")
        self.stop()
        await respond(interaction, "Stored intake and transcript references purged. Delete archived Discord messages, downloaded copies and retained channels separately as needed.")


def install(bot):
    tree = bot.tree

    def group(name, description, admin=False):
        instance = app_commands.Group(name=name, description=description, guild_only=True,
                                      default_permissions=discord.Permissions(administrator=True) if admin else None)
        tree.add_command(instance)
        return instance

    config_group = group("config", "Manage TicketNest settings", True)
    category_group = group("category", "Manage ticket categories", True)
    panel_group = group("panel", "Manage the ticket panel", True)
    ticket_group = group("ticket", "Work with this support ticket")
    tickets_group = group("tickets", "Browse server tickets")

    @tree.command(description="Configure TicketNest for this server")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def setup(interaction: discord.Interaction, support_role: discord.Role, parent: discord.CategoryChannel,
                    log_channel: discord.TextChannel, transcript_channel: discord.TextChannel):
        guild = require_admin(interaction)
        valid_role(guild, support_role)
        validate_parent(guild, parent)
        validate_destination(guild, log_channel, support_role)
        validate_destination(guild, transcript_channel, support_role, upload=True)
        if log_channel.id == transcript_channel.id:
            raise UserError("Use separate staff log and transcript channels.")
        await interaction.response.defer(ephemeral=True, thinking=True)
        await bot.db.setup(guild.id, support_role.id, parent.id, log_channel.id, transcript_channel.id)
        await administrative(bot, interaction, "server_setup", {"staff_role": support_role.id, "parent": parent.id})
        await respond(interaction, "TicketNest configured. Publish your panel with /panel publish.")

    @config_group.command(name="show", description="Show this server’s settings")
    async def config_show(interaction: discord.Interaction):
        require_admin(interaction)
        await respond(interaction, settings_embed(await bot.tickets.config(interaction.guild_id)))

    @config_group.command(name="update", description="Update limits, reminders, retention or closed ticket access")
    async def config_update(interaction: discord.Interaction, open_limit: app_commands.Range[int, 1, 20] = None,
                            cooldown_seconds: app_commands.Range[int, 0, 3600] = None,
                            inactivity_hours: app_commands.Range[int, 0, 720] = None,
                            retention_days: app_commands.Range[int, 0, 365] = None,
                            close_access: str = None, ratings_enabled: bool = None):
        guild = require_admin(interaction)
        await bot.tickets.config(guild.id)
        fields = dict(open_limit=open_limit, cooldown_seconds=cooldown_seconds, inactivity_hours=inactivity_hours,
                      retention_days=retention_days, close_access=close_access, ratings_enabled=ratings_enabled)
        if close_access not in (None, "readonly", "hidden"):
            raise UserError("Choose readonly or hidden for closed ticket access.")
        values = {key: value for key, value in fields.items() if value is not None}
        if not values:
            raise UserError("Provide at least one setting.")
        await bot.db.execute(
            f'UPDATE guild_config SET {",".join(key+"=?" for key in values)} WHERE guild_id=?',
            (*values.values(), guild.id),
        )
        await administrative(bot, interaction, "configuration_updated", values)
        await respond(interaction, "Settings updated. Refresh the panel to update the retention notice.")

    @config_group.command(name="purge", description="Purge a closed ticket’s stored intake and archive references")
    async def purge(interaction: discord.Interaction, number: app_commands.Range[int, 1]):
        require_admin(interaction)
        await interaction.response.send_message(
            "Remove stored intake and archive references? Automatic channel cleanup will stop for this ticket. "
            "Delete any Discord copies separately.",
            view=PurgeView(bot, interaction, number), ephemeral=True,
        )

    def validate_category(guild, role, emoji):
        if role:
            valid_role(guild, role)
        if emoji and (len(emoji) > 16 or emoji.isascii() or any(char.isspace() for char in emoji)):
            raise UserError("Use a single Unicode emoji.")

    @category_group.command(name="add", description="Add a ticket category")
    async def category_add(interaction: discord.Interaction, label: app_commands.Range[str, 1, 60],
                           description: app_commands.Range[str, 1, 100], emoji: str = None,
                           support_role: discord.Role = None, question: app_commands.Range[str, 1, 45] = None):
        guild = require_admin(interaction)
        await bot.tickets.config(guild.id)
        validate_category(guild, support_role, emoji)
        if not label.strip() or not description.strip() or question and not question.strip():
            raise UserError("Category fields cannot be blank.")
        async with bot.db.transaction() as conn:
            count = await first(conn, "SELECT count(*) FROM categories WHERE guild_id=? AND archived=0", (guild.id,))
            if count[0] >= 25:
                raise UserError("Remove a category before adding another. The limit is 25.")
            row = await first(conn, """
                INSERT INTO categories(guild_id,label,description,emoji,support_role_id,intake_question)
                VALUES (?,?,?,?,?,?) RETURNING id
            """, (guild.id, label.strip(), description.strip(), emoji, support_role.id if support_role else None, question))
        await respond(interaction, f"Category {row[0]} added. Refresh the panel to publish changes.")
        await administrative(bot, interaction, "category_added", {"category": row[0]})

    @category_group.command(name="edit", description="Edit a ticket category")
    async def category_edit(interaction: discord.Interaction, category_id: app_commands.Range[int, 1],
                            label: app_commands.Range[str, 1, 60] = None,
                            description: app_commands.Range[str, 1, 100] = None,
                            enabled: bool = None, emoji: str = None, support_role: discord.Role = None,
                            question: app_commands.Range[str, 1, 45] = None, clear_role: bool = False,
                            clear_question: bool = False, clear_emoji: bool = False):
        guild = require_admin(interaction)
        validate_category(guild, support_role, emoji)
        if any(value is not None and not value.strip() for value in (label, description, question)):
            raise UserError("Category fields cannot be blank.")
        count = await bot.db.execute("""
            UPDATE categories SET label=coalesce(?,label),description=coalesce(?,description),
            enabled=coalesce(?,enabled),emoji=CASE WHEN ? THEN NULL ELSE coalesce(?,emoji) END,
            support_role_id=CASE WHEN ? THEN NULL ELSE coalesce(?,support_role_id) END,
            intake_question=CASE WHEN ? THEN NULL ELSE coalesce(?,intake_question) END
            WHERE guild_id=? AND id=? AND archived=0
        """, (label, description, enabled, clear_emoji, emoji, clear_role,
              support_role.id if support_role else None, clear_question, question, guild.id, category_id))
        if not count:
            raise UserError("Category not found in this server.")
        await respond(interaction, "Category updated. Refresh the panel to publish changes.")
        await administrative(bot, interaction, "category_updated", {"category": category_id})

    @category_group.command(name="remove", description="Archive a category and stop new submissions")
    async def category_remove(interaction: discord.Interaction, category_id: app_commands.Range[int, 1]):
        guild = require_admin(interaction)
        count = await bot.db.execute("UPDATE categories SET archived=1,enabled=0 WHERE guild_id=? AND id=? AND archived=0",
                                     (guild.id, category_id))
        if not count:
            raise UserError("Category not found in this server.")
        await respond(interaction, "Category archived. Refresh the panel to remove its option.")
        await administrative(bot, interaction, "category_archived", {"category": category_id})

    @category_group.command(name="list", description="Show category IDs and availability")
    async def category_list(interaction: discord.Interaction):
        guild = require_admin(interaction)
        rows = await bot.db.all("SELECT * FROM categories WHERE guild_id=? AND archived=0 ORDER BY id", (guild.id,))
        lines = [f'{row["id"]} · {row["label"]} · {"Enabled" if row["enabled"] else "Disabled"}' for row in rows]
        await respond(interaction, discord.Embed(title="Ticket categories", description="\n".join(lines) or "No categories."))

    @panel_group.command(name="publish", description="Send a new ticket panel")
    async def publish(interaction: discord.Interaction, channel: discord.TextChannel):
        guild = require_admin(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        perms = channel.permissions_for(guild.me)
        if channel.guild.id != guild.id or not (perms.view_channel and perms.send_messages and perms.embed_links):
            raise UserError("Choose a text channel where the bot can post embeds.")
        config = await bot.tickets.config(guild.id)
        view = PanelView(bot, await panel_categories(bot, guild.id))
        message = await channel.send(embed=panel_embed(config), view=view)
        try:
            await bot.db.execute("UPDATE guild_config SET panel_channel_id=?,panel_message_id=? WHERE guild_id=?",
                                 (channel.id, message.id, guild.id))
        except Exception:
            await message.delete()
            raise
        await respond(interaction, f"Ticket panel published in {channel.mention}.")
        await administrative(bot, interaction, "panel_published", {"channel": channel.id, "message": message.id})

    @panel_group.command(name="refresh", description="Refresh the existing panel")
    async def refresh(interaction: discord.Interaction):
        guild = require_admin(interaction)
        await interaction.response.defer(ephemeral=True, thinking=True)
        config = await bot.tickets.config(guild.id)
        channel = guild.get_channel(config["panel_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            raise UserError("Publish a new panel first.")
        try:
            message = await channel.fetch_message(config["panel_message_id"])
        except discord.NotFound:
            raise UserError("The panel was deleted. Publish a new panel.") from None
        await message.edit(embed=panel_embed(config), view=PanelView(bot, await panel_categories(bot, guild.id)))
        await respond(interaction, "Ticket panel refreshed.")
        await administrative(bot, interaction, "panel_refreshed", {"message": message.id})

    def simple(action, description):
        async def callback(interaction: discord.Interaction):
            await apply_action(bot, interaction, action)
        ticket_group.command(name=action, description=description)(callback)

    simple("info", "Show ticket details")
    simple("claim", "Assign this ticket to yourself")
    simple("unclaim", "Release this ticket")

    from .record_commands import install_records

    install_records(bot, ticket_group)

    @ticket_group.command(description="Assign this ticket to another eligible staff member")
    async def transfer(interaction: discord.Interaction, member: discord.Member):
        await apply_action(bot, interaction, "transfer", member)

    @ticket_group.command(description="Set the ticket’s priority")
    @app_commands.choices(level=[app_commands.Choice(name=level.title(), value=level)
                                 for level in ("low", "normal", "high", "urgent")])
    async def priority(interaction: discord.Interaction, level: str):
        await apply_action(bot, interaction, "priority", level)

    @ticket_group.command(description="Give a server member access to this ticket")
    async def add(interaction: discord.Interaction, member: discord.Member):
        await apply_action(bot, interaction, "add", member)

    @ticket_group.command(description="Revoke a participant’s access")
    async def remove(interaction: discord.Interaction, member: discord.Member):
        await apply_action(bot, interaction, "remove", member)

    @ticket_group.command(description="Rename this ticket")
    async def rename(interaction: discord.Interaction, subject: app_commands.Range[str, 1, 80]):
        await apply_action(bot, interaction, "rename", subject.strip())

    @ticket_group.command(description="Confirm and close this ticket or retry a pending closure")
    async def close(interaction: discord.Interaction):
        await begin_close(bot, interaction)

    @ticket_group.command(description="Reopen a retained ticket")
    async def reopen(interaction: discord.Interaction, override_limit: bool = False,
                     number: app_commands.Range[int, 1] = None):
        if number is None:
            await apply_action(bot, interaction, "reopen", override_limit)
        else:
            from .records import find_ticket

            await interaction.response.defer(ephemeral=True, thinking=True)
            ticket = await find_ticket(bot, interaction, number)
            await respond(interaction, await bot.tickets.reopen_record(interaction, ticket, override_limit))

    @ticket_group.command(description="Move a ticket to a category handled by the same staff role")
    async def category(interaction: discord.Interaction, category_id: app_commands.Range[int, 1]):
        await apply_action(bot, interaction, "category", category_id)

    @tickets_group.command(name="list", description="Browse tickets visible to your staff role")
    @app_commands.choices(status=[app_commands.Choice(name=value.title(), value=value)
                                  for value in ("open", "claimed", "closing", "closed", "creating", "failed")])
    async def tickets_list(interaction: discord.Interaction, page: app_commands.Range[int, 1, 100000] = 1,
                           status: str = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        role_ids = await staff_roles(bot, interaction)
        scope, args = scoped_roles(interaction.guild_id, role_ids)
        if status is not None:
            scope += " AND status=?"
            args += (status,)
        rows = await bot.db.all(
            f"SELECT number,channel_id,status,priority FROM tickets WHERE {scope} ORDER BY number DESC LIMIT 11 OFFSET ?",
            (*args, (page - 1) * 10),
        )
        lines = [
            f'#{row["number"]} · {row["status"].title()} · {row["priority"].title()}'
            + (f' · <#{row["channel_id"]}>' if row["channel_id"] else "") for row in rows[:10]
        ]
        card = discord.Embed(title=f"Tickets · Page {page}", description="\n".join(lines) or "No tickets on this page.")
        if len(rows) == 11:
            card.set_footer(text=f"Run /tickets list with page {page + 1} to continue.")
        await respond(interaction, card)

    @tree.command(description="Show lifetime support statistics for the tickets you can manage")
    @app_commands.guild_only()
    async def stats(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        role_ids = await staff_roles(bot, interaction)
        scope, args = scoped_roles(interaction.guild_id, role_ids)
        rows, ratings = await aggregate(bot.db, scope, args)
        counts = {state: sum(row["status"] == state for row in rows) for state in ("open", "claimed", "closing", "closed")}
        response_times = [row["first_staff_response_at"] - row["created_at"] for row in rows
                          if row["first_staff_response_at"] is not None]
        resolution_times = [row["closed_at"] - row["created_at"] for row in rows if row["closed_at"] is not None]
        categories = Counter(row["label"] for row in rows)
        card = discord.Embed(title="Support statistics", description="Lifetime records visible to your staff roles.")
        card.add_field(name="Tickets", value="\n".join(f"{key.title()} · {value}" for key, value in counts.items()))
        for name, durations in (("First staff reply", response_times), ("Last resolution", resolution_times)):
            card.add_field(name=name, value=f"{statistics.median(durations) / 60:.1f} min median ({len(durations)})"
                           if durations else "No measurements")
        card.add_field(name="Satisfaction", value=f"{ratings[0]:.2f}/5 ({ratings[1]} ratings)"
                       if ratings[1] else "No ratings")
        category_text = "\n".join(f"{name} · {count}" for name, count in sorted(categories.items()))
        for index in range(0, min(len(category_text), 3072), 1024):
            card.add_field(name="Categories", value=category_text[index:index+1024], inline=False)
        if len(category_text) > 3072:
            card.set_footer(text="Some archived categories are omitted from this display.")
        await respond(interaction, card)

    @tree.command(description="Learn how to open or manage a TicketNest ticket")
    @app_commands.guild_only()
    async def help(interaction: discord.Interaction):
        await respond(interaction, discord.Embed(
            title="TicketNest help",
            description="Open a ticket from your server’s support panel. Use /ticket info or /ticket close inside "
                        "your ticket. Support staff can claim, transfer and archive tickets. Administrators can "
                        "configure the bot with /setup and publish the panel with /panel publish.",
            color=0x168A83,
        ))

    @tree.error
    async def on_error(interaction, error):
        await fail(interaction, getattr(error, "original", error))
