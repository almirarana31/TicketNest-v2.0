from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from bot import TicketNest
from ticketnest.config import Settings
from ticketnest.tickets import marker


def role(role_id, name, position, permissions=None):
    return {"id": str(role_id), "name": name, "position": position, "permissions": str(
        permissions.value if permissions else 0), "color": 0, "hoist": False,
        "managed": False, "mentionable": False, "flags": 0}


def member(user_id, roles=(), bot=False):
    return {"user": {"id": str(user_id), "username": f"user{user_id}", "discriminator": "0",
                     "avatar": None, "bot": bot}, "roles": list(map(str, roles)),
            "joined_at": "2025-01-01T00:00:00Z", "flags": 0, "pending": False}


def guild_for(bot, guild_id=100):
    permissions = discord.Permissions(
        view_channel=True, send_messages=True, embed_links=True, attach_files=True, read_message_history=True,
        manage_roles=True, manage_channels=True, use_application_commands=True,
        create_public_threads=True, create_private_threads=True, send_messages_in_threads=True,
    )
    bot_role = dict(role(30, "Bot", 3, permissions), managed=True, tags={"bot_id": "2"})
    data = {
        "id": str(guild_id), "name": "Test server", "owner_id": "1", "unavailable": False,
        "roles": [role(guild_id, "@everyone", 0, discord.Permissions(view_channel=True, send_messages=True)),
                  role(20, "Support", 1), role(21, "Specialists", 2), bot_role],
        "members": [member(1), member(2, (30,), True), member(3), member(4, (20,)),
                    member(5, (20,)), member(6), member(7, (21,))],
    }
    guild = discord.Guild(data=data, state=bot._connection)
    bot._connection._add_guild(guild)
    return guild


def channel_for(guild, channel_id, overwrites=None, *, topic=None, category=False):
    payload = {
        "id": str(channel_id), "name": str(channel_id), "position": 0, "type": 4 if category else 0,
        "topic": topic, "permission_overwrites": [
            {"id": str(target.id), "type": 0 if isinstance(target, discord.Role) else 1,
             "allow": str(perms.pair()[0].value), "deny": str(perms.pair()[1].value)}
            for target, perms in (overwrites or {}).items()
        ],
    }
    cls = discord.CategoryChannel if category else discord.TextChannel
    channel = cls(state=guild._state, guild=guild, data=payload)
    guild._add_channel(channel)
    return channel


def interaction(guild, member_id, channel=None, message=None):
    return SimpleNamespace(
        guild=guild, guild_id=guild.id, user=guild.get_member(member_id), channel=channel,
        channel_id=channel.id if channel else None, message=message, followup=SimpleNamespace(send=AsyncMock()),
        response=SimpleNamespace(is_done=lambda: False, defer=AsyncMock(), send_message=AsyncMock(),
                                 send_modal=AsyncMock()),
    )


@pytest.fixture
async def system(tmp_path, monkeypatch):
    bot = TicketNest(Settings("fake-secret", tmp_path, None, False))
    bot._connection.user = discord.ClientUser(state=bot._connection, data={
        "id": "2", "username": "TicketNest", "discriminator": "0", "avatar": None, "bot": True,
    })
    await bot.setup_hook()
    guild = guild_for(bot)
    parent = channel_for(guild, 101, category=True)
    restricted = {guild.default_role: discord.PermissionOverwrite(view_channel=False),
                  guild.get_role(30): discord.PermissionOverwrite(view_channel=True)}
    staff_restricted = dict(restricted)
    staff_restricted[guild.get_role(20)] = discord.PermissionOverwrite(view_channel=True)
    log = channel_for(guild, 102, staff_restricted)
    archive = channel_for(guild, 103, restricted)
    panel = channel_for(guild, 104)
    clock = [1760000000]
    bot.db.clock = lambda: clock[0]
    sends = []
    edits = []
    deleted = []
    dms = []
    next_channel_id = 200

    async def send(channel, content=None, **kwargs):
        msg = SimpleNamespace(id=500 + len(sends), edit=AsyncMock(), delete=AsyncMock())
        sends.append((channel.id, content, kwargs, msg))
        return msg

    async def fetch_message(channel, message_id):
        return next(item[3] for item in sends if item[3].id == message_id)

    async def edit(channel, **kwargs):
        edits.append((channel.id, kwargs))
        if "overwrites" in kwargs:
            updated = channel_for(guild, channel.id, kwargs["overwrites"], topic=channel.topic)
            channel._overwrites = updated._overwrites
            guild._add_channel(channel)
        return channel

    async def delete(channel, **kwargs):
        deleted.append(channel.id)
        guild._remove_channel(channel)

    async def fetch_channel(guild, channel_id):
        return guild.get_channel(channel_id)

    async def create(guild, name, **kwargs):
        nonlocal next_channel_id
        next_channel_id += 1
        return channel_for(guild, next_channel_id, kwargs["overwrites"], topic=kwargs["topic"])

    async def fetch_channels(guild):
        return guild.channels

    async def dm(member, *args, **kwargs):
        dms.append((member.id, args, kwargs))

    async def history(channel, **kwargs):
        for message in getattr(bot, "test_history", []):
            yield message

    monkeypatch.setattr(discord.TextChannel, "send", send)
    monkeypatch.setattr(discord.TextChannel, "fetch_message", fetch_message)
    monkeypatch.setattr(discord.TextChannel, "edit", edit)
    monkeypatch.setattr(discord.TextChannel, "delete", delete)
    monkeypatch.setattr(discord.TextChannel, "history", history)
    monkeypatch.setattr(discord.Member, "send", dm)
    monkeypatch.setattr(discord.Guild, "create_text_channel", create)
    monkeypatch.setattr(discord.Guild, "fetch_channel", fetch_channel)
    monkeypatch.setattr(discord.Guild, "fetch_channels", fetch_channels)
    await bot.db.setup(guild.id, 20, parent.id, log.id, archive.id)
    cat = (await bot.db.one("SELECT id FROM categories WHERE guild_id=? ORDER BY id", (guild.id,)))[0]
    yield SimpleNamespace(bot=bot, db=bot.db, guild=guild, parent=parent, log=log, archive=archive, panel=panel,
                          sends=sends, edits=edits, deleted=deleted, dms=dms, clock=clock, cat=cat)
    await bot.close()


async def open_ticket(system, user_id=3, key="form-a"):
    channel = await system.bot.tickets.create(
        interaction(system.guild, user_id), system.cat, "Unicode ✓ help", "Some details", "", "", key,
    )
    ticket = await system.db.one("SELECT * FROM tickets WHERE channel_id=?", (channel.id,))
    assert channel.topic == marker(ticket)
    return channel, ticket


async def command(system, path, ctx, **kwargs):
    root, *sub = path.split()
    target = system.bot.tree.get_command(root)
    if sub:
        target = target.get_command(sub[0])
    return await target.callback(ctx, **kwargs)
