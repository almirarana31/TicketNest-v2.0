import discord
import pytest

from conftest import channel_for, command, interaction, open_ticket
from ticketnest.commands import PurgeView
from ticketnest.db import UserError
from ticketnest.views import Intake, PanelView, TicketView


async def test_setup_validates_admin_role_private_destinations_and_bot_permissions(system):
    admin = interaction(system.guild, 1)
    requester = interaction(system.guild, 3)
    kwargs = dict(support_role=system.guild.get_role(20), parent=system.parent,
                  log_channel=system.log, transcript_channel=system.archive)
    with pytest.raises(UserError, match="administrator"):
        await command(system, "setup", requester, **kwargs)
    with pytest.raises(UserError, match="regular support role"):
        await command(system, "setup", admin, **dict(kwargs, support_role=system.guild.default_role))
    with pytest.raises(UserError, match="Restrict"):
        await command(system, "setup", admin, **dict(kwargs, transcript_channel=system.panel))
    denied = channel_for(system.guild, 108, {system.guild.me: discord.PermissionOverwrite(manage_channels=False)},
                         category=True)
    with pytest.raises(UserError, match="documented permissions"):
        await command(system, "setup", admin, **dict(kwargs, parent=denied))
    await command(system, "setup", admin, **kwargs)
    assert (await system.db.one("SELECT count(*) FROM categories"))[0] == 5
    with pytest.raises(UserError):
        await command(system, "config show", requester)
    await command(system, "config show", admin)
    await command(system, "config update", admin, open_limit=3, close_access="hidden")
    assert (await system.db.one("SELECT open_limit,close_access FROM guild_config"))[:] == (3, "hidden")


async def test_panel_intake_category_crud_stale_disabled_and_duplicate(system):
    admin = interaction(system.guild, 1)
    await command(system, "category add", admin, label="Accounts", description="Account help",
                  question="What platform?", emoji="✨", support_role=system.guild.get_role(21))
    await command(system, "category list", admin)
    category_id = (await system.db.one("SELECT id FROM categories WHERE label='Accounts'"))[0]
    await command(system, "panel publish", admin, channel=system.panel)
    channel_id, _, payload, message = system.sends[-1]
    assert channel_id == system.panel.id and payload["embed"].title == "How can we help?"
    picker = payload["view"].children[0]
    picker._values = [str(category_id)]
    requester = interaction(system.guild, 3, system.panel, message)
    await picker.callback(requester)
    modal = requester.response.send_modal.await_args.args[0]
    assert isinstance(modal, Intake) and modal.question == "What platform?"
    modal.subject._value, modal.description._value, modal.answer._value = "   ", "Details", "PC"
    with pytest.raises(UserError, match="limits"):
        await modal.on_submit(requester)
    modal.subject._value = "Account access"
    await command(system, "category edit", admin, category_id=category_id, enabled=False)
    with pytest.raises(UserError, match="unavailable"):
        await modal.on_submit(requester)
    with pytest.raises(UserError, match="unavailable"):
        await picker.callback(requester)
    await command(system, "category edit", admin, category_id=category_id, enabled=True)
    await command(system, "panel refresh", admin)
    message.edit.assert_awaited_once()
    await modal.on_submit(requester)
    row = await system.db.one("SELECT * FROM tickets")
    assert row["staff_role_id"] == 21
    assert any(send[1] == "What platform?\nPC" for send in system.sends)
    with pytest.raises(UserError, match="already"):
        await modal.on_submit(requester)
    await command(system, "panel publish", admin, channel=system.panel)
    with pytest.raises(UserError, match="replaced"):
        await picker.callback(requester)
    await command(system, "category remove", admin, category_id=category_id)
    assert (await system.db.one("SELECT archived FROM categories WHERE id=?", (category_id,)))[0] == 1


async def test_ticket_slash_callbacks_and_persistent_controls(system):
    channel, _ = await open_ticket(system)
    staff = interaction(system.guild, 4, channel)
    requester = interaction(system.guild, 3, channel)
    await command(system, "help", requester)
    await command(system, "ticket info", requester)
    await command(system, "ticket claim", staff)
    await command(system, "ticket unclaim", staff)
    await command(system, "ticket transfer", staff, member=system.guild.get_member(5))
    await command(system, "ticket priority", staff, level="high")
    await command(system, "ticket add", staff, member=system.guild.get_member(6))
    await command(system, "ticket remove", staff, member=system.guild.get_member(6))
    await command(system, "ticket rename", staff, subject="Renamed")
    await command(system, "ticket transcript", staff)
    await command(system, "ticket close", requester)
    assert requester.response.send_modal.await_count == 1
    await system.bot.tickets.apply(staff, "close", "Solved")
    await command(system, "ticket reopen", staff)
    views = system.bot.persistent_views
    assert {type(view) for view in views} == {PanelView, TicketView}
    restarted_view = next(view for view in views if isinstance(view, TicketView))
    assert {button.custom_id for button in restarted_view.children} == {
        "ticketnest:claim:v1", "ticketnest:close:v1", "ticketnest:export:v1",
    }
    with pytest.raises(UserError):
        await restarted_view.claim.callback(requester)
    await restarted_view.claim.callback(staff)
    with pytest.raises(UserError):
        await restarted_view.transcript.callback(requester)
    await restarted_view.transcript.callback(staff)


async def test_statistics_queue_and_admin_purge(system):
    admin = interaction(system.guild, 1)
    member = interaction(system.guild, 3)
    staff = interaction(system.guild, 4)
    specialist = interaction(system.guild, 7)
    with pytest.raises(UserError):
        await command(system, "stats", member)
    for handler in ("stats", "tickets list"):
        await command(system, handler, staff)
    empty = staff.response.send_message.await_args_list[0].kwargs["embed"]
    assert "No measurements" in [field.value for field in empty.fields]
    channel, ticket = await open_ticket(system)
    await system.db.execute("UPDATE tickets SET first_staff_response_at=created_at+120")
    system.clock[0] += 300
    await system.bot.tickets.apply(interaction(system.guild, 4, channel), "close", "Done")
    await system.db.execute("INSERT INTO ratings VALUES (?,?,?,?,?)", (ticket["id"], 1, 3, 4, system.db.now()))
    await command(system, "stats", staff)
    card = staff.response.send_message.await_args.kwargs["embed"]
    assert "2.0 min median (1)" in [field.value for field in card.fields]
    assert "5.0 min median (1)" in [field.value for field in card.fields]
    assert "4.00/5 (1 ratings)" in [field.value for field in card.fields]
    await command(system, "category add", admin, label="Specialists", description="Specialist queue",
                  support_role=system.guild.get_role(21))
    await command(system, "tickets list", specialist, page=2)
    assert specialist.response.send_message.await_args.kwargs["embed"].description == "No tickets on this page."
    with pytest.raises(UserError):
        await command(system, "config purge", staff, number=1)
    await command(system, "config purge", admin, number=1)
    confirmation = admin.response.send_message.await_args.kwargs["view"]
    assert isinstance(confirmation, PurgeView)
    with pytest.raises(UserError):
        await confirmation.confirm.callback(staff)
    await confirmation.confirm.callback(admin)
    row = await system.db.one("SELECT transcript_status,intake,transcript_message_id FROM tickets")
    assert row[:] == ("purged", None, None)


async def test_archive_permissions_rechecked_before_delivery(system):
    channel, _ = await open_ticket(system)
    staff = interaction(system.guild, 4, channel)
    original = discord.Guild.fetch_channel
    calls = 0

    async def mutate(guild, channel_id):
        nonlocal calls
        calls += 1
        if calls == 2:
            return system.panel
        return await original(guild, channel_id)

    from unittest.mock import patch
    with patch.object(discord.Guild, "fetch_channel", mutate), pytest.raises(UserError):
        await system.bot.tickets.apply(staff, "transcript")
    assert all(send[0] not in {system.panel.id, system.archive.id} for send in system.sends)
