from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from conftest import open_ticket
from ticketnest.config import load_settings
from ticketnest.db import Database, UserError
from ticketnest.transcripts import export


def test_malformed_config_and_redacted_repr(monkeypatch):
    monkeypatch.setattr("ticketnest.config.load_dotenv", lambda: None)
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    with pytest.raises(ValueError, match="DISCORD_TOKEN"):
        load_settings()
    monkeypatch.setenv("DISCORD_TOKEN", "sensitive-fake-test-value")
    monkeypatch.setenv("DEV_GUILD_ID", "bad")
    with pytest.raises(ValueError, match="DEV_GUILD_ID"):
        load_settings()
    monkeypatch.setenv("DEV_GUILD_ID", "123")
    monkeypatch.setenv("DATA_DIR", "./data")
    monkeypatch.setenv("SYNC_GLOBAL", "true")
    assert "sensitive-fake-test-value" not in repr(load_settings())


async def test_sqlite_migration_backup_persistence_and_foreign_keys(system, tmp_path):
    import sqlite3

    _, row = await open_ticket(system)
    assert (await system.db.one("PRAGMA journal_mode"))[0] == "wal"
    assert (await system.db.one("PRAGMA foreign_keys"))[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        await system.db.execute("INSERT INTO participants VALUES (99999,3,4)")
    backup = tmp_path / "backup.sqlite3"
    await system.db.backup(backup)
    with pytest.raises(FileExistsError):
        await system.db.backup(backup)
    db = Database(backup)
    await db.start()
    try:
        assert (await db.one("PRAGMA user_version"))[0] == 2
        assert (await db.one("SELECT subject FROM tickets WHERE id=?", (row["id"],)))[0] == row["subject"]
    finally:
        await db.close()


async def test_restart_reads_existing_panel_ticket_and_rating_dispatch(system, tmp_path):
    import re

    from bot import TicketNest
    from conftest import command, interaction
    from ticketnest.config import Settings
    from ticketnest.views import PanelView, RatingButton

    await command(system, "panel publish", interaction(system.guild, 1), channel=system.panel)
    panel_message = system.sends[-1][3]
    channel, ticket = await open_ticket(system)
    await system.bot.tickets.apply(interaction(system.guild, 4, channel), "close", "Closed for restart")
    backup = tmp_path / "restart"
    backup.mkdir()
    await system.db.backup(backup / "ticketnest.sqlite3")
    restarted = TicketNest(Settings("fake-token", backup, None, False))
    await restarted.setup_hook()
    try:
        view = next(view for view in restarted.persistent_views if isinstance(view, PanelView))
        view.children[0]._values = [str(system.cat)]
        ctx = interaction(system.guild, 3, system.panel, panel_message)
        await view.children[0].callback(ctx)
        ctx.response.send_modal.assert_awaited_once()
        button = RatingButton(restarted, ticket["id"], 1, 4)
        match = re.fullmatch(RatingButton.__discord_ui_compiled_template__, button.custom_id)
        incoming = SimpleNamespace(client=restarted, guild_id=None, user=system.guild.get_member(3),
                                   response=ctx.response)
        dynamic = await RatingButton.from_custom_id(incoming, button.item, match)
        await dynamic.callback(incoming)
        assert (await restarted.db.one("SELECT score FROM ratings"))[0] == 4
    finally:
        await restarted.close()


async def test_html_transcript_escaping_unicode_history_attachments_and_size(system):
    channel, row = await open_ticket(system)
    instant = datetime(2026, 5, 1, tzinfo=timezone.utc)
    attachment = SimpleNamespace(filename="<file>&.png", url="https://cdn.discordapp.com/a?x=1&y=2")
    forbidden = SimpleNamespace(filename="unsafe.png", url="javascript:alert(1)")
    message = SimpleNamespace(
        author=SimpleNamespace(display_name="<staff>", id=4), created_at=instant, edited_at=instant,
        content="こんにちは <script>alert(1)</script>", attachments=[attachment, forbidden],
    )
    system.bot.test_history = [message] * 101
    file = await export(system.bot, channel, row, 2**20)
    try:
        html = file.fp.read().decode()
    finally:
        file.close()
    assert html.count("<article>") == 101
    assert "こんにちは" in html and "edited" in html and "2026-05-01T00:00:00+00:00" in html
    assert "&lt;staff&gt;" in html and "&lt;file&gt;&amp;.png" in html
    assert "<script>" not in html and "javascript:" not in html and "x=1&amp;y=2" in html
    assert "Content-Security-Policy" in html and "Deleted messages" in html
    with pytest.raises(UserError, match="upload limit"):
        await export(system.bot, channel, row, 2048)
