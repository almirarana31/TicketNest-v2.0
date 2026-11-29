import io
import re
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlsplit

import discord

from .db import UserError


CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
SECRET = re.compile(
    r"(?i)(?:\bmfa\.[A-Za-z0-9_-]{60,}|\b[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{24,}"
    r"|\b(?:password|api[_ -]?key|discord[_ -]?token)\s*[:=]\s*[^\s,;]+)"
)


def redact(text, token=None):
    if token:
        text = text.replace(token, "[redacted]")
    return SECRET.sub("[redacted]", text)


def attachment_url(url):
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.hostname in {
            "cdn.discordapp.com", "media.discordapp.net"
        } and not parsed.username and not parsed.password and parsed.port in (None, 443):
            return escape(url, quote=True)
    except ValueError:
        pass
    return None


async def export(bot, channel, ticket, limit):
    if not bot.intents.message_content:
        raise UserError("Enable the Message Content intent before exporting transcripts.")
    token = getattr(getattr(bot, "settings", None), "token", None)
    header = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
        '<title>TicketNest transcript</title>'
        '<style>body{font:16px system-ui;margin:2rem;max-width:80ch}'
        'article{border-top:1px solid #aaa;padding:1rem 0}p{white-space:pre-wrap;'
        'overflow-wrap:anywhere}small{color:#555}</style>'
        f'<h1>Ticket #{ticket["number"]} · {escape(redact(ticket["subject"], token))}</h1>'
        f'<p>Server {ticket["guild_id"]} · Requester {ticket["requester_id"]} · '
        f'Created {datetime.fromtimestamp(ticket["created_at"], timezone.utc).isoformat()}</p>'
        '<p>History available at export time. Deleted messages cannot be recovered. '
        'Attachment links may expire.</p>'
    )
    footer = b"</html>"
    buffer = io.BytesIO(header.encode())
    if len(header.encode()) + len(footer) > limit:
        raise UserError("The transcript exceeds Discord’s upload limit.")
    buffer.seek(0, io.SEEK_END)
    async for message in channel.history(limit=None, oldest_first=True):
        edited = " · edited" if message.edited_at else ""
        links = []
        for attachment in message.attachments:
            name = escape(redact(attachment.filename, token))
            url = attachment_url(attachment.url) if redact(attachment.url, token) == attachment.url else None
            links.append(f'<a href="{url}" rel="noreferrer">{name}</a>' if url else name)
        attachments = "<p>Attachments: " + ", ".join(links) + "</p>" if links else ""
        author = escape(redact(message.author.display_name, token))
        row = (
            f"<article><strong>{author}</strong> <small>{message.author.id} · "
            f"{message.created_at.isoformat()}{edited}</small>"
            f"<p>{escape(redact(message.content, token))}</p>{attachments}</article>"
        ).encode()
        if buffer.tell() + len(row) + len(footer) > limit:
            buffer.close()
            raise UserError("The transcript exceeds Discord’s upload limit. The ticket channel was retained.")
        buffer.write(row)
    buffer.write(footer)
    buffer.seek(0)
    return discord.File(buffer, filename=f'ticket-{ticket["number"]}-{ticket["closure_cycle"]}.html')
