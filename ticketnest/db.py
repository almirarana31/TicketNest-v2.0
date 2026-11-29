import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


class UserError(Exception):
    """A message safe to show to a Discord user."""


ACTIVE = ("creating", "open", "claimed", "closing")
DEFAULT_CATEGORIES = (
    ("Support", "Get help from our support team."),
    ("Bug Report", "Tell us about something that is broken."),
    ("Player Report", "Report a player or community incident."),
    ("Purchase Help", "Get help with an existing purchase."),
    ("Other", "Ask us about something else."),
)


class Database:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        self.lock = asyncio.Lock()

    def now(self):
        return int(self.clock())

    async def start(self):
        self.connection = await aiosqlite.connect(self.path, isolation_level=None)
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute("PRAGMA busy_timeout=5000")
        await self.connection.execute("PRAGMA journal_mode=WAL")
        await self.connection.execute("PRAGMA foreign_keys=ON")
        await self.connection.execute("PRAGMA secure_delete=ON")
        version = (await self.one("PRAGMA user_version"))[0]
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        files = ("001_initial.sql", "002_records.sql")
        if not 0 <= version <= len(files):
            raise RuntimeError("Unsupported database schema version")
        for name in files[version:]:
            await self.connection.executescript((migrations / name).read_text(encoding="utf-8"))

    async def close(self):
        await self.connection.close()

    async def backup(self, destination):
        destination = Path(destination)
        with destination.open("xb"):
            pass
        try:
            async with self.lock, aiosqlite.connect(destination) as target:
                await self.connection.backup(target)
                async with target.execute("PRAGMA integrity_check") as cursor:
                    if (await cursor.fetchone())[0] != "ok":
                        raise RuntimeError("Backup failed its integrity check")
        except BaseException:
            destination.unlink(missing_ok=True)
            raise

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            try:
                await self.connection.execute("BEGIN IMMEDIATE")
                yield self.connection
                await self.connection.commit()
            except BaseException:
                await self.connection.rollback()
                raise

    async def one(self, sql, args=()):
        async with self.lock:
            return await first(self.connection, sql, args)

    async def all(self, sql, args=()):
        async with self.lock, self.connection.execute(sql, args) as cursor:
            return await cursor.fetchall()

    async def execute(self, sql, args=()):
        async with self.transaction() as conn:
            async with conn.execute(sql, args) as cursor:
                return cursor.rowcount

    async def setup(self, guild_id, role, parent, log, transcript):
        async with self.transaction() as conn:
            old = await first(conn, "SELECT 1 FROM guild_config WHERE guild_id=?", (guild_id,))
            await conn.execute("""
                INSERT INTO guild_config(guild_id,support_role_id,parent_category_id,log_channel_id,transcript_channel_id)
                VALUES (?,?,?,?,?) ON CONFLICT(guild_id) DO UPDATE SET
                support_role_id=excluded.support_role_id,parent_category_id=excluded.parent_category_id,
                log_channel_id=excluded.log_channel_id,transcript_channel_id=excluded.transcript_channel_id
            """, (guild_id, role, parent, log, transcript))
            if not old:
                await conn.executemany(
                    "INSERT INTO categories(guild_id,label,description) VALUES (?,?,?)",
                    [(guild_id, label, desc) for label, desc in DEFAULT_CATEGORIES],
                )

    async def reserve(self, guild_id, requester_id, category_id, subject, intake, submission_key=None):
        async with self.transaction() as conn:
            config = await first(conn, "SELECT * FROM guild_config WHERE guild_id=?", (guild_id,))
            category = await first(conn, """
                SELECT * FROM categories WHERE guild_id=? AND id=? AND enabled=1 AND archived=0
            """, (guild_id, category_id))
            if not config or not category:
                raise UserError("This category is unavailable. Choose another category.")
            if submission_key and await first(conn, "SELECT 1 FROM tickets WHERE submission_key=? AND status!='failed'",
                                              (submission_key,)):
                raise UserError("This form has already been submitted.")
            if submission_key:
                await conn.execute("UPDATE tickets SET submission_key=NULL WHERE submission_key=? AND status='failed'",
                                   (submission_key,))
            count = await active_count(conn, guild_id, requester_id)
            if count >= config["open_limit"]:
                raise UserError("You have reached this server’s open ticket limit.")
            now = self.now()
            recent = await first(conn, """
                SELECT created_at FROM tickets WHERE guild_id=? AND requester_id=? AND status!='failed'
                ORDER BY created_at DESC LIMIT 1
            """, (guild_id, requester_id))
            if recent and now - recent[0] < config["cooldown_seconds"]:
                raise UserError("Please wait before creating another ticket.")
            duplicate = await first(conn, """
                SELECT 1 FROM tickets WHERE guild_id=? AND requester_id=? AND category_id=?
                AND subject=? AND status='creating'
            """, (guild_id, requester_id, category_id, subject))
            if duplicate:
                raise UserError("This ticket is already being created.")
            counter = await first(conn, """
                INSERT INTO guild_counters VALUES (?,2)
                ON CONFLICT(guild_id) DO UPDATE SET next_number=next_number+1 RETURNING next_number-1
            """, (guild_id,))
            ticket = await first(conn, """
                INSERT INTO tickets(guild_id,number,requester_id,category_id,staff_role_id,subject,intake,
                status,created_at,last_activity_at,submission_key) VALUES (?,?,?,?,?,?,?,'creating',?,?,?) RETURNING *
            """, (guild_id, counter[0], requester_id, category_id,
                  category["support_role_id"] or config["support_role_id"], subject, intake, now, now, submission_key))
            await event(conn, ticket, requester_id, "reserved", now)
            return ticket, config, category


async def first(conn, sql, args=()):
    async with conn.execute(sql, args) as cursor:
        return await cursor.fetchone()


async def active_count(conn, guild_id, requester_id):
    row = await first(conn, """
        SELECT count(*) FROM tickets WHERE guild_id=? AND requester_id=?
        AND status IN ('creating','open','claimed','closing')
    """, (guild_id, requester_id))
    return row[0]


async def event(conn, ticket, actor, action, when, *, previous=None, new=None, reason=None, metadata=None,
                interaction_key=None):
    await conn.execute("""
        INSERT INTO events(ticket_id,guild_id,actor_id,event_type,timestamp,actor_name,
                           previous_json,new_json,reason,metadata_json,delivery,interaction_key)
        VALUES (?,?,?,?,?,?,?,?,?,?,'pending',?)
        ON CONFLICT(guild_id,interaction_key) WHERE interaction_key IS NOT NULL DO NOTHING
    """, (ticket["id"], ticket["guild_id"], getattr(actor,"id",actor), action, when,
          getattr(actor,"display_name",None), json.dumps(previous) if previous is not None else None,
          json.dumps(new) if new is not None else None, reason, json.dumps(metadata or {}), interaction_key))
