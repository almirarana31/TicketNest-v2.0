import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from conftest import channel_for, guild_for, interaction, open_ticket
from ticketnest.db import UserError
from ticketnest.tickets import marker
from ticketnest.views import CloseForm, RatingButton, TicketView


async def test_creation_private_permissions_and_cross_server(system):
    channel, ticket = await open_ticket(system)
    assert ticket["status"] == "open"
    assert channel.permissions_for(system.guild.get_member(3)).send_messages
    assert channel.permissions_for(system.guild.get_member(4)).view_channel
    assert not channel.permissions_for(system.guild.get_member(3)).create_public_threads
    assert not channel.permissions_for(system.guild.get_member(4)).send_messages_in_threads
    assert all(overwrite.manage_roles is None for overwrite in channel.overwrites.values())
    assert not channel.permissions_for(system.guild.get_member(6)).view_channel
    assert not channel.permissions_for(system.guild.get_member(7)).view_channel
    assert channel.permissions_for(system.guild.get_member(1)).view_channel
    forged = interaction(guild_for(system.bot, 900), 3, channel)
    with pytest.raises(UserError):
        await system.bot.tickets.lookup(forged)


async def test_reservations_limits_race_cooldown_and_numbering(system):
    reserve = system.db.reserve
    args = (system.guild.id, 3, system.cat, "Subject", "Description", "nonce")
    results = await asyncio.gather(reserve(*args), reserve(*args), return_exceptions=True)
    assert sum(isinstance(result, UserError) for result in results) == 1
    with pytest.raises(UserError, match="wait"):
        await reserve(100, 3, system.cat, "Second", "Text")
    system.clock[0] += 30
    second, _, _ = await reserve(100, 3, system.cat, "Second", "Text")
    assert second["number"] == 2
    with pytest.raises(UserError, match="limit"):
        await reserve(100, 3, system.cat, "Third", "Text")
    await system.db.setup(900, 20, 901, 902, 903)
    another_category = await system.db.one("SELECT id FROM categories WHERE guild_id=900")
    with pytest.raises(UserError):
        await reserve(900, 3, system.cat, "Foreign", "Text")
    other, _, _ = await reserve(900, 3, another_category[0], "Foreign", "Text")
    assert other["number"] == 1


async def test_creation_send_failure_rolls_back(system, monkeypatch):
    original = discord.TextChannel.send

    async def fail_intake(channel, content=None, **kwargs):
        if content == "Some details":
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "denied")
        return await original(channel, content, **kwargs)

    monkeypatch.setattr(discord.TextChannel, "send", fail_intake)
    with pytest.raises(discord.Forbidden):
        await open_ticket(system)
    row = await system.db.one("SELECT * FROM tickets")
    assert row["status"] == "failed" and row["channel_id"] is None
    assert len(system.deleted) == 1


async def test_startup_recovery_preserves_channel_and_reports_ambiguity(system):
    row, _, _ = await system.db.reserve(100, 3, system.cat, "Interrupted", "Text")
    channel = channel_for(system.guild, 250, topic=marker(row))
    unresolved, _, _ = await system.db.reserve(100, 6, system.cat, "Unknown", "Text")
    await system.bot.maintenance.reconcile()
    saved = await system.db.one("SELECT * FROM tickets WHERE id=?", (row["id"],))
    assert saved["status"] == "closed" and saved["channel_id"] == channel.id
    assert saved["transcript_status"] == "failed" and not system.deleted
    assert (await system.db.one("SELECT status FROM tickets WHERE id=?", (unresolved["id"],)))[0] == "creating"
    assert any("ambiguous" in row[0] for row in await system.db.all(
        "SELECT metadata_json FROM server_events WHERE event_type='diagnostic'"))


async def test_staff_mutations_and_claim_race(system):
    channel, ticket = await open_ticket(system)
    apply = system.bot.tickets.apply
    a, b = (interaction(system.guild, user, channel) for user in (4, 5))
    requester = interaction(system.guild, 3, channel)
    outsider = interaction(system.guild, 6, channel)
    for action in ("claim", "unclaim", "transfer", "priority", "add", "remove", "rename", "reopen", "transcript"):
        with pytest.raises(UserError, match="permission"):
            await apply(requester, action)
    with pytest.raises(UserError):
        await apply(outsider, "info")
    results = await asyncio.gather(apply(a, "claim"), apply(b, "claim"), return_exceptions=True)
    assert sum(isinstance(result, UserError) for result in results) == 1
    with pytest.raises(UserError, match="support team"):
        await apply(a, "transfer", outsider.user)
    await apply(a, "transfer", b.user)
    with pytest.raises(UserError, match="claimant"):
        await apply(a, "unclaim")
    await apply(b, "unclaim")
    await apply(a, "priority", "urgent")
    await apply(a, "add", outsider.user)
    assert channel.permissions_for(outsider.user).send_messages
    await apply(a, "remove", outsider.user)
    assert not channel.permissions_for(outsider.user).view_channel
    await apply(a, "rename", "New subject")
    info = await apply(requester, "info")
    assert "New subject" in info.title and info.color.value == 0xBB3939
    assert any(item[3].edit.await_count for item in system.sends)


async def test_close_button_confirmation_retry_reopen_rating_and_retention(system, monkeypatch):
    channel, ticket = await open_ticket(system)
    view = TicketView(system.bot)
    requester = interaction(system.guild, 3, channel)
    staff = interaction(system.guild, 4, channel)
    owner = interaction(system.guild, 1, channel)
    await view.close.callback(requester)
    form = requester.response.send_modal.await_args.args[0]
    assert isinstance(form, CloseForm)
    form.reason._value = "Solved"
    with pytest.raises(UserError):
        await form.on_submit(staff)
    system.bot._connection._intents.message_content = False
    with pytest.raises(UserError, match="intent"):
        await form.on_submit(requester)
    assert (await system.db.one("SELECT status FROM tickets"))[0] == "closing"
    assert not channel.permissions_for(requester.user).send_messages
    assert not system.deleted
    system.bot._connection._intents.message_content = True
    await view.close.callback(staff)
    retry = staff.response.send_modal.await_args.args[0]
    retry.reason._value = "Retry archive"
    await retry.on_submit(staff)
    closed = await system.db.one("SELECT * FROM tickets")
    assert closed["status"] == "closed" and closed["close_reason"] == "Solved"
    assert closed["transcript_status"] == "delivered" and len(system.dms) == 1
    with pytest.raises(UserError):
        await retry.on_submit(staff)
    rating = RatingButton(system.bot, ticket["id"], 1, 5)
    for actor in (staff.user, requester.user, requester.user):
        await rating.callback(SimpleNamespace(guild_id=None, user=actor, response=requester.response))
    assert (await system.db.one("SELECT count(*),avg(score) FROM ratings"))[:] == (1, 5.0)
    await system.db.execute("UPDATE guild_config SET open_limit=1,cooldown_seconds=0")
    await open_ticket(system, key="another")
    with pytest.raises(UserError, match="open limit"):
        await system.bot.tickets.apply(staff, "reopen", True)
    await system.bot.tickets.apply(owner, "reopen", True)
    assert channel.permissions_for(requester.user).send_messages
    await system.bot.tickets.apply(staff, "close", "Resolved again")
    await rating.callback(SimpleNamespace(guild_id=None, user=requester.user, response=requester.response))
    await RatingButton(system.bot, ticket["id"], 2, 4).callback(
        SimpleNamespace(guild_id=None, user=requester.user, response=requester.response))
    assert (await system.db.one("SELECT count(*) FROM ratings"))[0] == 2
    system.clock[0] += 7 * 86400
    await system.bot.maintenance.run_once()
    assert channel.id in system.deleted
    assert (await system.db.one("SELECT channel_id FROM tickets WHERE id=?", (ticket["id"],)))[0] is None


async def test_hidden_close_private_export_and_disabled_dms(system, monkeypatch):
    channel, ticket = await open_ticket(system)
    requester = interaction(system.guild, 3, channel)
    staff = interaction(system.guild, 4, channel)

    async def no_dm(self, *args, **kwargs):
        raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "denied")

    monkeypatch.setattr(discord.Member, "send", no_dm)
    await system.db.execute("UPDATE guild_config SET close_access='hidden'")
    await system.bot.tickets.apply(staff, "transcript")
    await system.bot.tickets.apply(staff, "close", "Archived")
    assert not channel.permissions_for(requester.user).view_channel
    assert channel.permissions_for(staff.user).view_channel
    assert sum(send[0] == system.archive.id for send in system.sends) == 2


async def test_reminders_ignore_bots_track_staff_and_reset(system):
    channel, ticket = await open_ticket(system)
    system.clock[0] += 86400
    maintenance = system.bot.maintenance
    await maintenance.run_once()
    await maintenance.run_once()
    assert sum("quiet" in (send[1] or "") for send in system.sends) == 1
    system.clock[0] += 10
    msg = SimpleNamespace(guild=system.guild, channel=channel, author=system.guild.me, webhook_id=None,
                          is_system=lambda: False, created_at=datetime.fromtimestamp(system.clock[0], timezone.utc))
    await maintenance.record_message(msg)
    row = await system.db.one("SELECT * FROM tickets")
    assert row["reminder_sent_at"] is not None and row["first_staff_response_at"] is None
    msg.author = system.guild.get_member(4)
    await maintenance.record_message(msg)
    row = await system.db.one("SELECT * FROM tickets")
    assert row["reminder_sent_at"] is None and row["first_staff_response_at"] == system.clock[0]
    await maintenance.run_once()
    system.clock[0] += 86400
    await maintenance.run_once()
    assert sum("quiet" in (send[1] or "") for send in system.sends) == 2


async def test_maintenance_retries_rate_limits_and_pending_permission_revocation(system, monkeypatch):
    channel, ticket = await open_ticket(system)
    staff = interaction(system.guild, 4, channel)
    participant = system.guild.get_member(6)
    await system.bot.tickets.apply(staff, "add", participant)
    original_edit = discord.TextChannel.edit
    original_send = discord.TextChannel.send
    monkeypatch.setattr(discord.TextChannel, "edit", fail_rate_limit)
    with pytest.raises(UserError, match="retry"):
        await system.bot.tickets.apply(staff, "remove", participant)
    assert channel.permissions_for(participant).view_channel
    await system.bot.maintenance.run_once()
    row = await system.db.one("SELECT * FROM tickets")
    assert row["maintenance_retry_at"] == system.clock[0] + 300
    assert row["permissions_dirty"]
    monkeypatch.setattr(discord.TextChannel, "edit", original_edit)
    await system.bot.maintenance.run_once()
    assert channel.permissions_for(participant).view_channel
    system.clock[0] += 300
    await system.bot.maintenance.run_once()
    assert not channel.permissions_for(participant).view_channel
    system.clock[0] += 86400
    monkeypatch.setattr(discord.TextChannel, "send", fail_rate_limit)
    await system.bot.maintenance.run_once()
    row = await system.db.one("SELECT * FROM tickets")
    assert row["reminder_sent_at"] is None and row["maintenance_retry_at"] == system.clock[0] + 300
    monkeypatch.setattr(discord.TextChannel, "send", original_send)
    system.clock[0] += 300
    await system.bot.maintenance.run_once()
    assert sum("quiet" in (send[1] or "") for send in system.sends) == 1


async def fail_rate_limit(*args, **kwargs):
    raise discord.RateLimited(61)


async def test_transcript_api_failure_blocks_cleanup_and_competing_close_is_single_delivery(system, monkeypatch):
    channel, ticket = await open_ticket(system)
    staff = interaction(system.guild, 4, channel)
    original = discord.TextChannel.send

    async def no_upload(destination, *args, **kwargs):
        if destination.id == system.archive.id:
            raise discord.HTTPException(SimpleNamespace(status=503, reason="Unavailable"), "try later")
        return await original(destination, *args, **kwargs)

    monkeypatch.setattr(discord.TextChannel, "send", no_upload)
    with pytest.raises(discord.HTTPException):
        await system.bot.tickets.apply(staff, "close", "Our closure reason")
    row = await system.db.one("SELECT status,transcript_status,closure_cycle FROM tickets")
    assert row[:] == ("closing", "failed", 1)
    system.clock[0] += 8 * 86400
    await system.bot.maintenance.run_once()
    assert not system.deleted
    monkeypatch.setattr(discord.TextChannel, "send", original)
    results = await asyncio.gather(
        system.bot.tickets.apply(staff, "close", "Try again", expected_cycle=1),
        system.bot.tickets.apply(staff, "close", "Try again", expected_cycle=1),
        return_exceptions=True,
    )
    assert sum(isinstance(result, UserError) for result in results) == 1
    row = await system.db.one("SELECT status,transcript_status,closure_cycle,close_reason FROM tickets")
    assert row[:] == ("closed", "delivered", 1, "Our closure reason")
    assert sum(send[0] == system.archive.id for send in system.sends) == 1
