-- Phase 2: unsubscribe, trash and undo. Adds columns and a table; no data is rewritten.

-- Settings a job was started with (JSON), e.g. which subscriptions to unsubscribe.
ALTER TABLE jobs ADD COLUMN params TEXT NOT NULL DEFAULT '{}';

-- Per-item progress of action jobs, so a resumed job never repeats finished items.
-- Also the action log: a trash job's 'trash' items are the exact message IDs it
-- trashed, which is what Undo restores.
--   unsubscribe: ref = subscriptions.id
--   candidate:   ref = Gmail message id found by a "find mail" (trash preview) job
--   trash:       ref = Gmail message id to trash ('restored' once undone)
--   restore:     ref = Gmail message id to take out of Trash (an undo job)
CREATE TABLE job_items (
    id         INTEGER PRIMARY KEY,
    job_id     INTEGER NOT NULL REFERENCES jobs(id),
    kind       TEXT NOT NULL CHECK (kind IN ('unsubscribe', 'candidate', 'trash', 'restore')),
    ref        TEXT NOT NULL,
    state      TEXT NOT NULL DEFAULT 'pending'
               CHECK (state IN ('pending', 'done', 'failed', 'skipped', 'restored')),
    detail     TEXT NOT NULL DEFAULT '',  -- JSON for candidates/trash, a reason otherwise
    updated_at INTEGER,
    UNIQUE (job_id, kind, ref)
);
CREATE INDEX idx_job_items_job ON job_items(job_id, kind, state);
CREATE INDEX idx_job_items_ref ON job_items(kind, ref);

-- Latest unsubscribe result per subscription.
--   sent:    request accepted (2xx/3xx). "Sent", not "confirmed".
--   failed:  error, timeout or refused link; can be retried
--   skipped: not sent (kept, no one-click, DMARC didn't pass...); can be retried
--   covered: not sent because newer lists of the same sender + address were (cap)
ALTER TABLE subscriptions ADD COLUMN unsub_state TEXT NOT NULL DEFAULT ''
    CHECK (unsub_state IN ('', 'sent', 'failed', 'skipped', 'covered'));
ALTER TABLE subscriptions ADD COLUMN unsub_detail TEXT NOT NULL DEFAULT '';
ALTER TABLE subscriptions ADD COLUMN unsub_at INTEGER;          -- seconds since epoch
ALTER TABLE subscriptions ADD COLUMN unsub_message TEXT NOT NULL DEFAULT '';  -- email whose link was used
ALTER TABLE subscriptions ADD COLUMN unsub_url TEXT NOT NULL DEFAULT '';
ALTER TABLE subscriptions ADD COLUMN unsub_job INTEGER;
