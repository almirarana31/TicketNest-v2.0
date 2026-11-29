BEGIN IMMEDIATE;
ALTER TABLE events ADD COLUMN actor_name TEXT;
ALTER TABLE events ADD COLUMN previous_json TEXT;
ALTER TABLE events ADD COLUMN new_json TEXT;
ALTER TABLE events ADD COLUMN reason TEXT;
ALTER TABLE events ADD COLUMN delivery TEXT NOT NULL DEFAULT 'legacy';
ALTER TABLE events ADD COLUMN interaction_key TEXT;
CREATE UNIQUE INDEX events_interaction ON events(guild_id,interaction_key) WHERE interaction_key IS NOT NULL;
ALTER TABLE guild_config ADD COLUMN archive_access TEXT NOT NULL DEFAULT 'staff';
ALTER TABLE guild_config ADD COLUMN transcript_days INTEGER NOT NULL DEFAULT 0;
ALTER TABLE guild_config ADD COLUMN event_days INTEGER NOT NULL DEFAULT 0;
CREATE TABLE transcript_records (
 guild_id INTEGER NOT NULL,ticket_id INTEGER NOT NULL,cycle INTEGER NOT NULL,
 captured_at INTEGER NOT NULL,metadata_json TEXT NOT NULL,warning TEXT NOT NULL,
 message_count INTEGER NOT NULL, PRIMARY KEY(guild_id,ticket_id,cycle),
 FOREIGN KEY(guild_id,ticket_id) REFERENCES tickets(guild_id,id)
);
CREATE TABLE transcript_messages (
 guild_id INTEGER NOT NULL,ticket_id INTEGER NOT NULL,cycle INTEGER NOT NULL,message_id INTEGER NOT NULL,
 timestamp INTEGER NOT NULL,author_id INTEGER NOT NULL,author_name TEXT NOT NULL,
 kind TEXT NOT NULL,content TEXT NOT NULL,attachments_json TEXT NOT NULL,reply_id INTEGER,edited INTEGER NOT NULL,
 PRIMARY KEY(guild_id,ticket_id,cycle,message_id),
 FOREIGN KEY(guild_id,ticket_id,cycle) REFERENCES transcript_records ON DELETE CASCADE
);
CREATE TABLE transcript_participants (
 guild_id INTEGER NOT NULL,ticket_id INTEGER NOT NULL,cycle INTEGER NOT NULL,user_id INTEGER NOT NULL,
 display_name TEXT NOT NULL,kind TEXT NOT NULL,
 PRIMARY KEY(guild_id,ticket_id,cycle,user_id),
 FOREIGN KEY(guild_id,ticket_id,cycle) REFERENCES transcript_records ON DELETE CASCADE
);
CREATE TABLE log_routes (
 guild_id INTEGER NOT NULL REFERENCES guild_config,kind TEXT NOT NULL,channel_id INTEGER NOT NULL,
 PRIMARY KEY(guild_id,kind)
);
CREATE TABLE server_events (
 id INTEGER PRIMARY KEY,guild_id INTEGER NOT NULL REFERENCES guild_config,actor_id INTEGER,actor_name TEXT,
 event_type TEXT NOT NULL,timestamp INTEGER NOT NULL,metadata_json TEXT NOT NULL DEFAULT '{}',
 delivery TEXT NOT NULL DEFAULT 'pending'
);
CREATE INDEX events_by_ticket ON events(guild_id,ticket_id,timestamp,id);
CREATE INDEX events_by_type ON events(guild_id,event_type,timestamp);
CREATE INDEX events_outbox ON events(delivery,id) WHERE delivery='pending';
CREATE INDEX transcript_time ON transcript_messages(guild_id,ticket_id,cycle,timestamp,message_id);
CREATE INDEX transcript_age ON transcript_records(guild_id,captured_at);
CREATE INDEX server_event_time ON server_events(guild_id,timestamp,id);
PRAGMA user_version=2;
COMMIT;
