-- Phase 1: review page state. Adds tables only; existing messages are untouched.

-- Small settings and markers: account_email, own_domains, last_visit,
-- previous_visit, inbox_backfill (JSON: when a full listing found nothing left).
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Keep rules. Values are lowercased. Keep always wins over every other choice.
--   domain: registrable domain of the sender (shop.com covers news.shop.com)
--   sender: exact sender address
--   alias:  one of your own recipient addresses; protects mail from any sender
CREATE TABLE keep_rules (
    id         INTEGER PRIMARY KEY,
    level      TEXT NOT NULL CHECK (level IN ('domain', 'sender', 'alias')),
    value      TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,  -- seconds since epoch
    UNIQUE (level, value)
);

-- Per-company review state. 'later' hides the company until `until` (YYYY-MM-DD).
CREATE TABLE decisions (
    company    TEXT PRIMARY KEY,  -- registrable domain
    state      TEXT NOT NULL CHECK (state IN ('later')),
    until      TEXT,
    updated_at INTEGER NOT NULL
);

-- One row per subscription the user has looked at: sender + your alias + List-Id.
-- Phase 1 only records the choice; Phase 2 adds unsubscribe URL, status, results.
CREATE TABLE subscriptions (
    id         INTEGER PRIMARY KEY,
    company    TEXT NOT NULL,
    sender     TEXT NOT NULL,
    alias      TEXT NOT NULL,  -- '' when none of your addresses is in the recipients
    list_id    TEXT NOT NULL,  -- '' when the sender sends no List-Id
    marked     INTEGER NOT NULL DEFAULT 0,  -- 1 = chosen for unsubscribe
    updated_at INTEGER NOT NULL,
    UNIQUE (sender, alias, list_id)
);

-- Sent folder: which messages have been read, and who you've written to.
CREATE TABLE sent_messages (
    id            TEXT PRIMARY KEY,
    internal_date INTEGER
);

CREATE TABLE sent_recipients (
    address   TEXT PRIMARY KEY,  -- lowercased
    count     INTEGER NOT NULL,
    last_date INTEGER            -- ms since epoch
);

-- Background jobs (scan, Sent scan). Progress is saved so the page can show it
-- after a refresh; a job interrupted by a restart is marked and can be resumed.
CREATE TABLE jobs (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN ('queued', 'running', 'done', 'failed', 'interrupted')),
    done        INTEGER NOT NULL DEFAULT 0,
    total       INTEGER NOT NULL DEFAULT 0,
    detail      TEXT NOT NULL DEFAULT '',
    error       TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    finished_at INTEGER
);

CREATE INDEX idx_messages_domain ON messages(from_domain);
