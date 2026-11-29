import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    data_dir: Path
    dev_guild_id: int | None
    sync_global: bool


def load_settings():
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token or any(char.isspace() for char in token):
        raise ValueError("Set DISCORD_TOKEN in your environment or .env.")
    raw_guild = os.getenv("DEV_GUILD_ID", "").strip()
    if raw_guild and (not raw_guild.isascii() or not raw_guild.isdecimal()
                      or not 0 < int(raw_guild) < 2**63):
        raise ValueError("DEV_GUILD_ID must be a valid Discord ID.")
    sync = os.getenv("SYNC_GLOBAL", "false").strip().lower()
    if sync not in {"true", "false"}:
        raise ValueError("SYNC_GLOBAL must be true or false.")
    directory = os.getenv("DATA_DIR", "./data").strip()
    if not directory:
        raise ValueError("DATA_DIR must be a nonempty directory path.")
    return Settings(token, Path(directory), int(raw_guild) if raw_guild else None, sync == "true")
