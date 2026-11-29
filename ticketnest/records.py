import csv
import io
import json
from datetime import datetime, timezone
from html import escape
from itertools import chain

import discord

from .db import UserError, event, first
from .permissions import manager, support
from .transcripts import CSP, attachment_url, redact


TITLES = {
    "opened": "Ticket created", "claim": "Ticket claimed", "unclaim": "Ticket unclaimed",
    "assigned": "Staff assigned", "transfer": "Staff transferred", "priority": "Priority changed",
    "category": "Category changed", "rename": "Ticket renamed", "add": "Participant added",
    "remove": "Participant removed", "reminder": "Inactivity reminder sent", "closed": "Ticket closed",
    "reopened": "Ticket reopened", "archived": "Ticket archived", "deleted": "Ticket channel deleted",
    "transcript_generated": "Transcript generated", "transcript_accessed": "Transcript accessed",
    "transcript_exported": "Transcript exported", "feedback": "Customer feedback submitted",
}
COLORS = {
    "opened": 0x278956, "reopened": 0x278956, "claim": 0x307ACC, "assigned": 0x307ACC,
    "transfer": 0x855DB4, "priority": 0xD7A921, "reminder": 0xD7A921,
    "add": 0xC8702B, "remove": 0xC8702B, "closed": 0xB84444, "feedback": 0xCD6797,
}
PRIVATE_EVENTS = {"transcript_accessed", "transcript_exported", "feedback"}
WARNING = "Only accessible history was captured. Deleted messages and unavailable content cannot be recovered. Attachment links can expire."


def safe(text):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(str(text)))


def clip(text, units):
    return text.encode("utf-16-le")[:units * 2].decode("utf-16-le", errors="ignore")


def length(text):
    return len(text.encode("utf-16-le")) // 2


def label(action):
    return TITLES.get(action, action.replace("_", " ").capitalize())


def stamp(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def event_text(row, *, details=True):
    text = f'{label(row["event_type"])} · {row["actor_name"] or row["actor_id"] or "TicketNest"}'
    if details:
        values = [json.loads(row[key]) for key in ("previous_json", "new_json") if row.get(key) is not None]
        if values:
            text += " · " + " → ".join(map(str, values))
        if row.get("reason"):
            text += " · " + row["reason"]
    return text


async def find_ticket(bot, interaction, number=None, *, transcript=False):
    if not interaction.guild_id:
        raise UserError("Use this action in the ticket’s server.")
    if number is None:
        ticket = await bot.tickets.lookup(interaction)
    else:
        ticket = await bot.db.one("SELECT * FROM tickets WHERE guild_id=? AND number=?",
                                  (interaction.guild_id, number))
    if not ticket:
        raise UserError("That ticket is unavailable.")
    if manager(interaction.user) and interaction.user.guild.id == ticket["guild_id"]:
        return ticket
    if not support(interaction.user, ticket):
        raise UserError("This record is restricted to authorised ticket staff.")
    if transcript and (await bot.tickets.config(ticket["guild_id"]))["archive_access"] == "admins":
        raise UserError("This server restricts transcript access to administrators.")
    return ticket


async def capture(bot, channel, ticket, *, preview=False):
    if not bot.intents.message_content:
        raise UserError("Enable the Message Content intent before capturing transcripts.")
    if not channel.permissions_for(channel.guild.me).read_message_history:
        raise UserError("The bot needs Read Message History in the ticket channel.")
    db = bot.db
    token = bot.settings.token
    gid, tid, closure_cycle = (ticket[key] for key in ("guild_id", "id", "closure_cycle"))
    cycle = -closure_cycle - 1 if preview else closure_cycle
    active_participants = await bot.tickets.participants(ticket)
    previous = await db.one(
        "SELECT metadata_json FROM transcript_records WHERE guild_id=? AND ticket_id=? AND cycle>=0 AND cycle<? ORDER BY cycle DESC LIMIT 1",
        (gid, tid, closure_cycle + int(preview)),
    )
    previous_channel = json.loads(previous[0]).get("channel_id") if previous else None
    key = (gid, tid, cycle)
    category = await db.one("SELECT label FROM categories WHERE guild_id=? AND id=?", (gid, ticket["category_id"]))
    metadata = {name: ticket[name] for name in (
        "number", "subject", "requester_id", "claimed_by", "created_at", "closed_at",
        "close_reason", "first_staff_response_at", "channel_id",
    )}
    metadata["category"] = category[0]
    for name in ("subject", "category", "close_reason"):
        if metadata[name]:
            metadata[name] = redact(metadata[name], token)
    closer = await db.one("""
        SELECT actor_id,actor_name FROM events WHERE guild_id=? AND ticket_id=? AND event_type='closing'
        ORDER BY id DESC LIMIT 1
    """, (gid, tid))
    metadata["closed_by"] = closer[0] if closer and not preview else None
    metadata["closed_by_name"] = redact(closer[1], token) if closer and closer[1] and not preview else None
    if preview:
        metadata["closed_at"] = metadata["close_reason"] = None
    metadata["closed_at"] = metadata["closed_at"] or (db.now() if ticket["status"] == "closing" else None)
    names = {}
    for uid in set(active_participants) | {ticket["requester_id"], ticket["claimed_by"]}:
        if uid:
            member = channel.guild.get_member(uid)
            names[uid] = (redact(member.display_name, token) if member else str(uid),
                          "staff" if uid != ticket["requester_id"] and support(member, ticket) else "customer")
    messages = []
    async for message in channel.history(limit=None, oldest_first=True):
        author = message.author
        if author.id == ticket["requester_id"]:
            kind = "customer"
        elif author.bot:
            kind = "system"
        else:
            kind = "staff" if support(author, ticket) else "customer"
        author_name = redact(author.display_name, token)
        names[author.id] = (author_name, kind)
        links = [{"name": redact(item.filename, token),
                  "url": item.url if attachment_url(item.url) and redact(item.url, token) == item.url else None}
                 for item in message.attachments]
        reference = getattr(message, "reference", None)
        messages.append((*key, message.id, int(message.created_at.timestamp()), author.id, author_name,
                         kind, redact(message.content, token), json.dumps(links), getattr(reference, "message_id", None),
                         int(bool(message.edited_at))))
    warning = WARNING
    if previous_channel and previous_channel != channel.id:
        warning += " This record also contains previously captured messages from an earlier ticket channel."
    async with db.transaction() as conn:
        existing = await first(conn, "SELECT 1 FROM transcript_records WHERE guild_id=? AND ticket_id=? AND cycle=?", key)
        await conn.execute("""
            INSERT INTO transcript_records VALUES (?,?,?,?,?,?,0)
            ON CONFLICT(guild_id,ticket_id,cycle) DO UPDATE SET
            captured_at=excluded.captured_at,metadata_json=excluded.metadata_json,warning=excluded.warning
        """, (*key, db.now(), json.dumps(metadata), warning))
        await conn.execute("DELETE FROM transcript_messages WHERE guild_id=? AND ticket_id=? AND cycle=?", key)
        if previous_channel and previous_channel != channel.id:
            await conn.execute("""
                INSERT INTO transcript_messages SELECT guild_id,ticket_id,?,message_id,timestamp,author_id,
                author_name,kind,content,attachments_json,reply_id,edited FROM transcript_messages
                WHERE guild_id=? AND ticket_id=? AND cycle=(SELECT max(cycle) FROM transcript_records
                WHERE guild_id=? AND ticket_id=? AND cycle BETWEEN 0 AND ?)
            """, (cycle, gid, tid, gid, tid, closure_cycle - int(not preview)))
        await conn.executemany("INSERT OR REPLACE INTO transcript_messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", messages)
        await conn.execute("DELETE FROM transcript_participants WHERE guild_id=? AND ticket_id=? AND cycle=?", key)
        await conn.executemany("INSERT INTO transcript_participants VALUES (?,?,?,?,?,?)",
                               [(*key, uid, name, kind) for uid, (name, kind) in names.items()])
        await conn.execute("""
            INSERT OR IGNORE INTO transcript_participants
            SELECT guild_id,ticket_id,cycle,author_id,author_name,kind FROM transcript_messages
            WHERE guild_id=? AND ticket_id=? AND cycle=?
        """, key)
        count = (await first(conn,
            "SELECT count(*) FROM transcript_messages WHERE guild_id=? AND ticket_id=? AND cycle=?", key))[0]
        await conn.execute(
            "UPDATE transcript_records SET message_count=? WHERE guild_id=? AND ticket_id=? AND cycle=?", (count, *key))
        if not existing and not preview:
            await event(conn, ticket, None, "transcript_generated", db.now(), metadata={"cycle": cycle, "messages": count})
    blob = await saved(bot, ticket, cycle)
    if len(blob["messages"]) != blob["record"]["message_count"]:
        raise UserError("Saved transcript verification failed. The ticket was retained.")
    return blob


async def saved(bot, ticket, cycle=None):
    scope = (ticket["guild_id"], ticket["id"])
    if cycle is None and ticket["status"] in ("open", "claimed"):
        cycle = -ticket["closure_cycle"] - 1
    record = await bot.db.one("""
        SELECT * FROM transcript_records WHERE guild_id=? AND ticket_id=? AND (? IS NULL OR cycle=?)
        ORDER BY cycle DESC LIMIT 1
    """, (*scope, cycle, cycle))
    if not record:
        raise UserError("No stored transcript is available for this ticket.")
    key = (*scope, record["cycle"])
    messages = await bot.db.all("""
        SELECT * FROM transcript_messages WHERE guild_id=? AND ticket_id=? AND cycle=? ORDER BY timestamp,message_id
    """, key)
    participants = await bot.db.all("""
        SELECT user_id,display_name,kind FROM transcript_participants WHERE guild_id=? AND ticket_id=? AND cycle=?
        ORDER BY user_id
    """, key)
    events = await history(bot.db, ticket)
    for item in events:
        for field in ("actor_name", "reason"):
            if item[field]:
                item[field] = redact(item[field], bot.settings.token)
        for field in ("previous_json", "new_json"):
            if item[field]:
                value = json.loads(item[field])
                if isinstance(value, str):
                    item[field] = json.dumps(redact(value, bot.settings.token))
    rating = await bot.db.one("SELECT score FROM ratings WHERE ticket_id=? AND closure_cycle=?", (ticket["id"], record["cycle"]))
    return {"record": dict(record), "metadata": json.loads(record["metadata_json"]),
            "messages": [dict(row, attachments=json.loads(row["attachments_json"])) for row in messages],
            "events": [row for row in events if row["event_type"] not in PRIVATE_EVENTS
                       and (record["cycle"] < 0 or row["timestamp"] <= record["captured_at"] or
                            row["event_type"] == "closed" and
                            json.loads(row["metadata_json"]).get("cycle") == record["cycle"])],
            "participants": list(map(dict, participants)), "rating": rating[0] if rating else None}


async def history(db, ticket, *, limit=None):
    rows = await db.all("""
        SELECT * FROM events WHERE guild_id=? AND ticket_id=? ORDER BY timestamp DESC,id DESC LIMIT ?
    """, (ticket["guild_id"], ticket["id"], limit if limit is not None else -1))
    return [dict(row) for row in reversed(rows)]


def entries(blob, kind="all", keyword=""):
    rows = []
    for msg in blob["messages"]:
        if kind not in ("all", msg["kind"]):
            continue
        refs = [f'{item["name"]} ({item["url"]})' if item["url"] else item["name"] for item in msg["attachments"]]
        prefix = f'{msg["author_name"]} ({msg["author_id"]}) · {msg["kind"].title()}'
        if msg["reply_id"]:
            prefix += f' · Reply to {msg["reply_id"]}'
        if msg["edited"]:
            prefix += " · Edited"
        body = msg["content"] + ("\nAttachments: " + ", ".join(refs) if refs else "")
        rows.append((msg["timestamp"], msg["message_id"], prefix, body))
    if kind in ("all", "system"):
        rows.extend((item["timestamp"], item["id"], "System event", event_text(item))
                    for item in blob["events"])
    keyword = keyword.casefold()
    return sorted(row for row in rows if keyword in f"{row[2]} {row[3]}".casefold())


def pages(rows):
    budget = 3500
    result = []
    page = ""
    for when, _, title, body in rows:
        heading = f"**{clip(safe(title), 350)}** · <t:{when}:f>\n"
        body = safe(body)
        chunk_size = budget - length(heading) - 2
        while True:
            part = clip(body, chunk_size)
            chunk = heading + part + "\n\n"
            if length(page) + length(chunk) > budget:
                result.append(page)
                page = ""
            page += chunk
            if len(part) == len(body):
                break
            body = body[len(part):]
    return result + [page or "No matching entries."]


def metrics(blob):
    counts = {kind: sum(row["kind"] == kind for row in blob["messages"]) for kind in ("staff", "customer")}
    return len(blob["messages"]), counts["staff"], counts["customer"]


def summary(blob):
    meta = blob["metadata"]
    count, staff, customers = metrics(blob)
    closed = meta["closed_at"]
    values = [
        f'Category: {meta["category"]}', f'Opened: {stamp(meta["created_at"])}',
        f'Closed: {stamp(closed) if closed else "Open"}',
        f'Duration: {max(0, closed - meta["created_at"])} seconds' if closed else "Duration: ongoing",
        f'Requester: {meta["requester_id"]}', f'Assigned staff: {meta["claimed_by"] or "Unassigned"}',
        f'Closed by: {meta.get("closed_by_name") or meta.get("closed_by") or "—"}',
        f'First response: {max(0, meta["first_staff_response_at"] - meta["created_at"])} seconds'
        if meta["first_staff_response_at"] is not None else "First response: unavailable",
        f'Messages: {count} total, {staff} staff, {customers} customer',
        f'Closing reason: {meta["close_reason"] or "—"}', f'Rating: {blob["rating"] or "—"}',
        "Participants: " + ", ".join(f'{row["display_name"]} ({row["user_id"]})' for row in blob["participants"]),
        blob["record"]["warning"],
    ]
    return values


def csv_bytes(headers, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(headers)
    for row in rows:
        cells = [str(value) if value is not None else "" for value in row]
        writer.writerow(["'" + cell if cell.lstrip().startswith(("=", "+", "-", "@")) or
                         cell.startswith(("\t", "\r", "\n")) else cell for cell in cells])
    return output.getvalue().encode("utf-8-sig")


def render(blob, format):
    meta = blob["metadata"]
    title = f'Ticket #{meta["number"]} · {meta["subject"]}'
    if format == "json":
        return json.dumps(blob, ensure_ascii=False, indent=2).encode()
    if format == "csv":
        return csv_bytes(("ticket", "title", "category", "opened_utc", "messages", "staff", "customer", "rating"),
                         [(meta["number"], meta["subject"], meta["category"], stamp(meta["created_at"]),
                           *metrics(blob), blob["rating"])])
    if format == "txt":
        items = [f"[{stamp(when)}] {name}\n{body}" for when, _, name, body in entries(blob)]
        return "\n\n".join(chain([title, "\n".join(summary(blob))], items)).encode()
    if format != "html":
        raise UserError("Choose HTML, TXT, JSON or CSV.")
    rows = []
    for when, _, name, body in entries(blob):
        rows.append(f"<article><b>{escape(name)}</b> <small>{stamp(when)}</small><p>{escape(body)}</p></article>")
    links = []
    for message in blob["messages"]:
        for item in message["attachments"]:
            url = attachment_url(item["url"]) if item["url"] else None
            if url:
                links.append(f'<li>Message {message["message_id"]}: <a href="{url}" rel="noreferrer">{escape(item["name"])}</a></li>')
    header = ('<!doctype html><html lang="en"><meta charset="utf-8">'
              f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
              '<meta name="viewport" content="width=device-width, initial-scale=1">'
              f'<title>{escape(title)}</title><style>body{{background:#202225;color:#eee;max-width:82ch;'
              'margin:2rem auto;padding:0 1rem;font:16px system-ui}article,header{background:#303339;'
              'margin:1rem 0;padding:1rem;border-radius:.5rem}a{color:#8edaff}small{color:#bbb}'
              'p{white-space:pre-wrap;overflow-wrap:anywhere}</style>')
    return (header + f"<header><h1>{escape(title)}</h1><p>" + escape("\n".join(summary(blob))) +
            "</p></header>" + "".join(rows) + "<h2>Attachment references</h2><ul>" + "".join(links) + "</ul></html>").encode()


def make_file(blob, format, limit):
    raw = render(blob, format)
    if len(raw) > limit:
        raise UserError("This export exceeds Discord’s upload limit. The saved viewer remains available.")
    return discord.File(io.BytesIO(raw), filename=f'ticket-{blob["metadata"]["number"]}.{format}')


async def record_access(bot, interaction, ticket, action, format=None):
    iid = getattr(interaction, "id", None)
    async with bot.db.transaction() as conn:
        await event(conn, ticket, interaction.user, action, bot.db.now(),
                    metadata={"format": format} if format else None,
                    interaction_key=f"{action}:{iid}" if iid is not None else None)
