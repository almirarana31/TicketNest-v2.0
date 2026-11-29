import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from conftest import command, guild_for, interaction, open_ticket
from ticketnest.db import Database, UserError
from ticketnest.record_commands import query
from ticketnest.records import csv_bytes, entries, find_ticket, history, pages, record_access, render, saved


def message(system, author, content, *, number=1000, attachments=(), reply=None):
    return SimpleNamespace(
        id=number, author=system.guild.get_member(author), attachments=attachments,
        content=content, reference=SimpleNamespace(message_id=reply) if reply else None,
        created_at=datetime.fromtimestamp(system.clock[0], timezone.utc), edited_at=None,
    )


async def test_migration_preserves_v1_ticket_event_and_settings(tmp_path):
    path = tmp_path / "upgrade.sqlite3"
    conn = sqlite3.connect(path)
    try:
        sql = Path("migrations/001_initial.sql").read_text(encoding="utf-8")
        conn.executescript(sql)
        conn.executescript("""
            INSERT INTO guild_config(guild_id,support_role_id,parent_category_id,log_channel_id,transcript_channel_id)
            VALUES (100,20,101,102,103);
            INSERT INTO categories(id,guild_id,label,description) VALUES (1,100,'Old category','Test');
            INSERT INTO tickets(id,guild_id,number,requester_id,category_id,staff_role_id,subject,status,created_at,last_activity_at)
            VALUES (10,100,1,3,1,20,'Legacy record','closed',1000,1000);
            INSERT INTO events(ticket_id,guild_id,actor_id,event_type,timestamp) VALUES (10,100,3,'opened',1000);
        """)
    finally:
        conn.close()
    db = Database(path)
    await db.start()
    try:
        assert (await db.one("SELECT subject FROM tickets"))[0] == "Legacy record"
        assert (await db.one("SELECT actor_id,delivery FROM events"))[:] == (3, "legacy")
        assert (await db.one("PRAGMA user_version"))[0] == 2
        assert not await db.all("PRAGMA foreign_key_check")
    finally:
        await db.close()


async def test_structured_events_colour_routes_and_panel_updates(system):
    channel, ticket = await open_ticket(system)
    ctx = interaction(system.guild, 4, channel)
    apply = system.bot.tickets.apply
    await apply(ctx, "claim")
    await apply(ctx, "unclaim")
    await apply(ctx, "transfer", system.guild.get_member(5))
    await apply(ctx, "transfer", system.guild.get_member(4))
    await apply(ctx, "priority", "urgent")
    await apply(ctx, "priority", "urgent")
    await apply(ctx, "add", system.guild.get_member(6))
    await apply(ctx, "remove", system.guild.get_member(6))
    alternate = (await system.db.one("SELECT id FROM categories WHERE id!=?", (system.cat,)))[0]
    await apply(ctx, "category", alternate)
    assert (await system.db.one("SELECT category_id FROM tickets"))[0] == alternate
    header = next(send[3] for send in system.sends if send[3].id == ticket["header_message_id"])
    card = header.edit.await_args.kwargs["embed"]
    assert {field.name for field in card.fields} >= {"Assigned", "Added participants", "Recent activity", "Last activity"}
    labels = {item.item.label for item in header.edit.await_args.kwargs["view"].children}
    assert "Unclaim" in labels and "Claim" not in labels and "Change priority" in labels
    events = await history(system.db, ticket)
    assert sum(event["event_type"] == "priority" for event in events) == 1
    priority = next(event for event in events if event["event_type"] == "priority")
    assert priority["actor_name"] == ctx.user.display_name and json.loads(priority["previous_json"]) == "normal"
    assert json.loads(priority["new_json"]) == "urgent"
    admin = interaction(system.guild, 1)
    await command(system, "logs configure", admin, kind="closed", channel=system.archive)
    await apply(ctx, "close", "Resolved safely")
    await system.bot.audit.flush()
    logs = [send[2]["embed"] for send in system.sends if send[0] == system.log.id and "embed" in send[2]]
    for title in ("Ticket created", "Ticket claimed", "Ticket unclaimed", "Staff assigned", "Staff transferred",
                  "Priority changed", "Participant added", "Participant removed", "Category changed"):
        assert any(card.title.startswith(title) for card in logs)
    assert next(card for card in logs if card.title.startswith("Priority changed")).colour.value == 0xD7A921
    closed = next(send for send in system.sends if send[0] == system.archive.id and "embed" in send[2])
    assert any("Resolved safely" in field.value for field in closed[2]["embed"].fields)
    assert {item.item.label for item in closed[2]["view"].children} >= {"View transcript", "Reopen ticket", "Export TXT"}
    await system.bot.audit.flush()
    assert sum(send[2].get("embed") is closed[2]["embed"] for send in system.sends) == 1


async def test_transcript_survives_deletion_and_reopens_private_channel(system):
    channel, ticket = await open_ticket(system)
    system.bot.test_history = [message(system, 3, "First conversation")]
    ctx = interaction(system.guild, 4, channel)
    await system.bot.tickets.apply(ctx, "close", "Resolved")
    system.clock[0] += 8 * 86400
    await system.bot.maintenance.run_once()
    original = await system.db.one("SELECT * FROM tickets WHERE id=?", (ticket["id"],))
    assert original["channel_id"] is None
    assert [row["content"] for row in (await saved(system.bot, original))["messages"]] == ["First conversation"]
    await command(system, "transcript view", ctx, number=ticket["number"])
    assert "First conversation" in ctx.followup.send.await_args.kwargs["embed"].description
    await command(system, "ticket reopen", ctx, number=ticket["number"])
    rebuilt = await system.db.one("SELECT * FROM tickets WHERE id=?", (ticket["id"],))
    assert rebuilt["channel_id"] and rebuilt["status"] == "open"
    fresh_channel = system.guild.get_channel(rebuilt["channel_id"])
    assert fresh_channel.permissions_for(system.guild.get_member(3)).view_channel
    assert not fresh_channel.permissions_for(system.guild.get_member(6)).view_channel
    system.bot.test_history = [message(system, 4, "Follow-up text", number=2000)]
    await system.bot.tickets.apply(interaction(system.guild, 4, fresh_channel), "close", "Resolved again")
    fresh = await system.db.one("SELECT * FROM tickets WHERE id=?", (ticket["id"],))
    assert len((await saved(system.bot, fresh))["messages"]) == 2
    assert {row["event_type"] for row in await history(system.db, fresh)} >= {"archived", "deleted", "reopened"}


async def test_viewer_search_navigation_formats_and_authorization(system):
    channel, ticket = await open_ticket(system)
    dangerous = SimpleNamespace(filename="<bad>.png", url="javascript:alert(1)")
    system.bot.test_history = [
        message(system, 3, "@everyone <script>bad</script> keyword fake-secret password=unsafe",
                attachments=(dangerous,)),
        *[message(system, 4, "staff reply " + "😀" * 1980, number=1001+index, reply=1000) for index in range(24)],
    ]
    ctx = interaction(system.guild, 4, channel)
    ctx.id = 700
    ctx.edit_original_response = AsyncMock()
    await command(system, "transcript search", ctx, number=1, keyword="keyword")
    response = ctx.followup.send.await_args.kwargs
    assert response["ephemeral"] and not response["allowed_mentions"].everyone
    view = response["view"]
    assert "keyword" in response["embed"].description and "staff reply" not in response["embed"].description
    staff = interaction(system.guild, 4, channel)
    staff.edit_original_response = AsyncMock()
    await view.update(staff, page=-1, kind="staff", keyword="")
    card = staff.edit_original_response.await_args.kwargs["embed"]
    assert "Reply to 1000" in card.description and "Page 1 of" not in card.footer.text
    assert len(card.description) <= 3500
    with pytest.raises(UserError):
        await view.authorised(interaction(system.guild, 6, channel))
    await system.db.execute("UPDATE guild_config SET archive_access='admins'")
    with pytest.raises(UserError, match="administrators"):
        await view.authorised(staff)
    foreign = interaction(guild_for(system.bot, 900), 4)
    with pytest.raises(UserError):
        await find_ticket(system.bot, foreign, 1, transcript=True)
    blob = await saved(system.bot, ticket)
    assert all(len(page.encode("utf-16-le")) // 2 <= 3500 for page in pages(entries(blob)))
    assert len(entries(blob, "staff")) == 24 and entries(blob, "system")
    assert "Reply to 1000" in render(blob, "txt").decode()
    assert b"<script>" not in render(blob, "html") and b"javascript:" not in render(blob, "html")
    assert b"Content-Security-Policy" in render(blob, "html")
    assert json.loads(render(blob, "json"))["record"]["message_count"] == 25
    assert b"fake-secret" not in render(blob, "json") and b"password=unsafe" not in render(blob, "txt")
    assert b"customer" in render(blob, "csv")
    admin = interaction(system.guild, 1, channel)
    await command(system, "transcript export", admin, number=1, format="txt")
    assert admin.followup.send.await_args.kwargs["ephemeral"]
    await record_access(system.bot, ctx, ticket, "transcript_accessed")
    assert (await system.db.one("SELECT count(*) FROM events WHERE event_type='transcript_accessed'"))[0] == 1


async def test_audit_search_csv_retention_and_transcript_failure_recovery(system, monkeypatch):
    channel, ticket = await open_ticket(system)
    staff = interaction(system.guild, 4, channel)
    admin = interaction(system.guild, 1, channel)
    with pytest.raises(UserError):
        await command(system, "logs recent", interaction(system.guild, 3, channel))
    await command(system, "logs recent", staff)
    rows = await query(system.bot, admin, limit=10, number=1, event_type="opened", since="2020-01-01", until="2030-01-01")
    assert len(rows) == 1 and rows[0]["number"] == 1
    await command(system, "logs export", admin, number=1)
    assert admin.followup.send.await_args.kwargs["file"].filename == "ticketnest-audit.csv"
    await command(system, "logs retention", admin, transcript_days=1, event_days=2)
    original = discord.TextChannel.history

    async def no_history(self, **kwargs):
        raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "denied")
        yield

    monkeypatch.setattr(discord.TextChannel, "history", no_history)
    with pytest.raises(discord.Forbidden):
        await system.bot.tickets.apply(staff, "close", "Retry capture")
    assert not await system.db.all("SELECT * FROM transcript_records")
    assert not system.deleted
    monkeypatch.setattr(discord.TextChannel, "history", original)
    await system.bot.tickets.apply(staff, "close", "Retry capture")
    system.clock[0] += 3 * 86400
    await system.bot.maintenance.run_once()
    assert await system.db.all("SELECT * FROM transcript_records")
    assert not await system.db.all("SELECT * FROM events")
    await system.bot.maintenance.channel_deleted(channel)
    await system.bot.maintenance.run_once()
    assert not await system.db.all("SELECT * FROM transcript_records")
    assert not await system.db.all("SELECT * FROM transcript_messages")


def test_audit_csv_neutralizes_spreadsheet_formulas():
    decoded = csv_bytes(("title", "actor"), [("=1+1", " @SUM(1)"), ("Normal", "\t=42")]).decode("utf-8-sig")
    assert "'=1+1" in decoded and "' @SUM(1)" in decoded and "'\t=42" in decoded


async def test_new_audit_and_management_components_reconstruct_after_restart(system):
    from bot import TicketNest
    from ticketnest.config import Settings
    from ticketnest.record_views import ManageButton, RecordButton

    channel, _ = await open_ticket(system)
    alternative = system.db.path.parent / "restart-v2"
    alternative.mkdir()
    await system.db.backup(alternative / "ticketnest.sqlite3")
    restarted = TicketNest(Settings("fake-secret", alternative, None, False))
    await restarted.setup_hook()
    try:
        registered = restarted._connection._view_store._dynamic_items
        record = RecordButton(restarted, 1, "activity")
        manage = ManageButton(restarted, "claim")
        ctx = interaction(system.guild, 4, channel)
        ctx.client = restarted
        for item, type_ in ((record, RecordButton), (manage, ManageButton)):
            regex = next(pattern for pattern, value in registered.items() if value is type_)
            restored = await type_.from_custom_id(ctx, item.item, regex.fullmatch(item.custom_id))
            await restored.callback(ctx)
        assert (await restarted.db.one("SELECT status FROM tickets"))[0] == "claimed"
    finally:
        await restarted.close()
