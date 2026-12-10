-- Message header cache. Matches the table created by the original scan.py,
-- so existing databases are adopted as-is.
CREATE TABLE IF NOT EXISTS messages (
    id            TEXT PRIMARY KEY,
    thread_id     TEXT,
    internal_date INTEGER,   -- ms since epoch, when Gmail received it
    from_name     TEXT,
    from_addr     TEXT,
    from_domain   TEXT,      -- registrable domain, e.g. email.shop.co.uk -> shop.co.uk
    recipients    TEXT,      -- comma-separated, lowercased
    list_unsub    TEXT,      -- raw List-Unsubscribe header
    one_click     INTEGER,   -- 1 if RFC 8058 one-click unsubscribe is offered
    labels        TEXT,      -- comma-separated Gmail label ids
    subject       TEXT,
    list_id       TEXT,
    auth_results  TEXT,
    schema        INTEGER    -- parse version the row was built with (config.PARSE_VERSION)
);

CREATE INDEX IF NOT EXISTS idx_date ON messages(internal_date);
CREATE INDEX IF NOT EXISTS idx_from ON messages(from_addr);
