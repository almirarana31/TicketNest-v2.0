import asyncio
import logging
import sys

import discord
from discord.ext import commands

from ticketnest.commands import install
from ticketnest.audit import Audit
from ticketnest.config import load_settings
from ticketnest.db import Database
from ticketnest.maintenance import Maintenance
from ticketnest.tickets import Tickets
from ticketnest.views import PanelView, RatingButton, TicketView
from ticketnest.record_views import ManageButton, RecordButton


log = logging.getLogger("ticketnest")


class TicketNest(commands.Bot):
    def __init__(self, settings):
        intents = discord.Intents.none()
        intents.guilds = intents.members = intents.guild_messages = intents.message_content = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents,
                         allowed_mentions=discord.AllowedMentions.none(), max_messages=None,
                         max_ratelimit_timeout=60.0)
        self.settings = settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(settings.data_dir / "ticketnest.sqlite3")
        self.tickets = Tickets(self)
        self.maintenance = Maintenance(self)
        self.audit = Audit(self)
        self.initialized = False
        install(self)

    async def setup_hook(self):
        await self.db.start()
        self.add_view(PanelView(self))
        self.add_view(TicketView(self))
        self.add_dynamic_items(RatingButton, ManageButton, RecordButton)
        if self.settings.dev_guild_id:
            guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        if self.settings.sync_global:
            await self.tree.sync()

    async def on_ready(self):
        if not self.initialized:
            self.initialized = True
            try:
                await self.maintenance.reconcile()
            except Exception as error:
                log.error("startup_reconciliation_failed error=%s", type(error).__name__)
            if not self.is_closed():
                self.maintenance.run.start()
                self.audit.run.start()
        log.info("ready guild_count=%s", len(self.guilds))

    async def on_message(self, message):
        try:
            await self.maintenance.record_message(message)
        except Exception as error:
            log.warning("activity_update_failed error=%s", type(error).__name__)

    async def on_guild_channel_delete(self, channel):
        if isinstance(channel, discord.TextChannel):
            await self.maintenance.channel_deleted(channel)

    async def on_error(self, event_method, *args, **kwargs):
        log.error("discord_event_failed event=%s", event_method)

    async def close(self):
        jobs = (self.maintenance.run, self.audit.run)
        tasks = [job.get_task() for job in jobs if job.is_running()]
        for job in jobs:
            job.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await super().close()
        finally:
            if hasattr(self.db, "connection"):
                await self.db.close()


async def run(settings):
    async with TicketNest(settings) as bot:
        await bot.start(settings.token)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("discord").setLevel(logging.ERROR)
    try:
        settings = load_settings()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    try:
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        return 0
    except discord.LoginFailure:
        log.error("startup_failed reason=invalid_token")
        return 1
    except discord.PrivilegedIntentsRequired:
        log.error("startup_failed reason=enable_server_members_and_message_content_in_portal")
        return 1
    except Exception as error:
        log.error("startup_failed error=%s", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
