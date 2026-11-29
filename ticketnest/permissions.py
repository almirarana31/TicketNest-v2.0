import discord

from .db import UserError


BOT_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, embed_links=True, attach_files=True,
    read_message_history=True, manage_channels=True, manage_roles=True,
    create_public_threads=True, create_private_threads=True, send_messages_in_threads=True,
)


def manager(member):
    return isinstance(member, discord.Member) and member.guild_permissions.administrator


def support(member, ticket):
    return (
        isinstance(member, discord.Member) and member.guild.id == ticket["guild_id"]
        and (manager(member) or any(role.id == ticket["staff_role_id"] for role in member.roles))
    )


def valid_role(guild, role):
    if (not role or role.guild.id != guild.id or role.is_default() or role.managed
            or role >= guild.me.top_role):
        raise UserError("Choose a regular support role below the bot’s highest role.")
    return role


def validate_destination(guild, channel, role, *, upload=False):
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id or channel.is_news():
        raise UserError("Choose an ordinary text channel from this server.")
    if (channel.topic or "").startswith("TicketNest:"):
        raise UserError("Choose a dedicated staff channel outside the ticket workflow.")
    perms = channel.permissions_for(guild.me)
    if not (perms.view_channel and perms.send_messages and perms.read_message_history
            and (perms.attach_files if upload else perms.embed_links)):
        raise UserError("The bot lacks required permissions in the configured destination.")
    if channel.permissions_for(guild.default_role).view_channel:
        raise UserError("Restrict the destination channel to trusted staff.")
    for target, overwrite in channel.overwrites.items():
        if overwrite.view_channel is not True:
            continue
        if target.id == guild.me.id or role and target.id == role.id:
            continue
        if isinstance(target, discord.Role) and (
            target.permissions.administrator or target.is_bot_managed() and target in guild.me.roles
        ):
            continue
        if isinstance(target, discord.Member) and manager(target):
            continue
        raise UserError("Remove unrelated channel access from the configured destination.")


def validate_parent(guild, parent):
    if not isinstance(parent, discord.CategoryChannel) or parent.guild.id != guild.id:
        raise UserError("Choose a ticket parent category from this server.")
    perms = parent.permissions_for(guild.me)
    if not (guild.me.guild_permissions.is_superset(BOT_PERMISSIONS)
            and perms.is_superset(BOT_PERMISSIONS)):
        raise UserError("Grant the bot its documented permissions in the ticket category.")


def overwrites(guild, role_id, requester_id, participant_ids=(), access="open"):
    visible = access != "hidden"
    write = access == "open"
    result = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True,
            embed_links=True, manage_channels=True,
        ),
    }
    role = guild.get_role(role_id)
    if role and not role.is_default():
        result[role] = discord.PermissionOverwrite(
            view_channel=True, read_message_history=True, send_messages=write,
            manage_channels=False,
            send_messages_in_threads=False, create_public_threads=False, create_private_threads=False,
        )
    for user_id in set(participant_ids) | {requester_id}:
        member = guild.get_member(user_id)
        if member and member.id != guild.me.id:
            result[member] = discord.PermissionOverwrite(
                view_channel=visible, read_message_history=visible, send_messages=write,
                manage_channels=False,
                send_messages_in_threads=False, create_public_threads=False, create_private_threads=False,
            )
    return result
