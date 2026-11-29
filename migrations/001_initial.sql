BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id INTEGER PRIMARY KEY,
    support_role_id INTEGER NOT NULL,
    parent_category_id INTEGER NOT NULL,
    log_channel_id INTEGER NOT NULL,
    transcript_channel_id INTEGER NOT NULL,
    open_limit INTEGER NOT NULL DEFAULT 2 CHECK(open_limit BETWEEN 1 AND 20),
    cooldown_seconds INTEGER NOT NULL DEFAULT 30 CHECK(cooldown_seconds BETWEEN 0 AND 3600),
    inactivity_hours INTEGER NOT NULL DEFAULT 24 CHECK(inactivity_hours BETWEEN 0 AND 720),
    retention_days INTEGER NOT NULL DEFAULT 7 CHECK(retention_days BETWEEN 0 AND 365),
    panel_channel_id INTEGER,
    panel_message_id INTEGER,
    ratings_enabled INTEGER NOT NULL DEFAULT 1 CHECK(ratings_enabled IN (0,1)),
    close_access TEXT NOT NULL DEFAULT 'readonly' CHECK(close_access IN ('readonly','hidden'))
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL REFERENCES guild_config,
    label TEXT NOT NULL,
    description TEXT NOT NULL,
    emoji TEXT,
    support_role_id INTEGER,
    intake_question TEXT,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)),
    UNIQUE(guild_id,id)
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL REFERENCES guild_config,
    number INTEGER NOT NULL,
    channel_id INTEGER UNIQUE,
    header_message_id INTEGER,
    submission_key TEXT UNIQUE,
    requester_id INTEGER NOT NULL,
    category_id INTEGER NOT NULL,
    staff_role_id INTEGER NOT NULL,
    subject TEXT NOT NULL,
    intake TEXT,
    status TEXT NOT NULL CHECK(status IN ('creating','open','claimed','closing','closed','failed')),
    priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('low','normal','high','urgent')),
    claimed_by INTEGER,
    created_at INTEGER NOT NULL,
    first_staff_response_at INTEGER,
    last_activity_at INTEGER NOT NULL,
    closed_at INTEGER,
    close_reason TEXT,
    closure_cycle INTEGER NOT NULL DEFAULT 0,
    transcript_status TEXT,
    transcript_message_id INTEGER,
    transcript_channel_id INTEGER,
    reminder_sent_at INTEGER,
    permissions_dirty INTEGER NOT NULL DEFAULT 0,
    maintenance_retry_at INTEGER NOT NULL DEFAULT 0,
    maintenance_attempts INTEGER NOT NULL DEFAULT 0,
    UNIQUE(guild_id,number),
    UNIQUE(guild_id,id),
    FOREIGN KEY(guild_id,category_id) REFERENCES categories(guild_id,id)
);
CREATE TABLE IF NOT EXISTS participants (
    ticket_id INTEGER REFERENCES tickets,
    user_id INTEGER,
    added_by INTEGER NOT NULL,
    PRIMARY KEY(ticket_id,user_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ticket_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    actor_id INTEGER,
    event_type TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY(guild_id,ticket_id) REFERENCES tickets(guild_id,id)
);
CREATE TABLE IF NOT EXISTS ratings (
    ticket_id INTEGER REFERENCES tickets,
    closure_cycle INTEGER,
    requester_id INTEGER NOT NULL,
    score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 5),
    created_at INTEGER NOT NULL,
    PRIMARY KEY(ticket_id,closure_cycle)
);
CREATE TABLE IF NOT EXISTS guild_counters (
    guild_id INTEGER PRIMARY KEY REFERENCES guild_config,
    next_number INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ticket_owner ON tickets(guild_id,requester_id,status);
CREATE INDEX IF NOT EXISTS ticket_maintenance ON tickets(status,last_activity_at,closed_at);
PRAGMA user_version=1;
COMMIT;
