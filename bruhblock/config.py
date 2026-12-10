"""Paths and constants. Read values as `config.X` at call time so tests can redirect them."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"  # gitignored
CREDENTIALS_FILE = DATA_DIR / "credentials.json"
TOKEN_FILE = DATA_DIR / "token.json"
DB_FILE = DATA_DIR / "bruhblock.db"
KEEP_FILE = DATA_DIR / "keep.json"

# ---------------------------------------------------------------- Gmail access

SCOPE_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
# Read, label and move to Trash. Can't permanently delete (batchDelete needs full access).
SCOPE_MODIFY = "https://www.googleapis.com/auth/gmail.modify"
# Never add "https://mail.google.com/": it allows permanent deletion.
SCOPES = [SCOPE_READONLY, SCOPE_MODIFY]

# Only these headers are requested; message bodies are never downloaded.
METADATA_HEADERS = [
    "From",
    "To",
    "Delivered-To",
    "X-Original-To",
    "X-Forwarded-To",
    "List-Unsubscribe",
    "List-Unsubscribe-Post",
    "List-Id",  # which mailing list; one company can run several
    "Authentication-Results",  # Gmail's SPF/DKIM/DMARC verdict
    "Subject",
]

# Bump when METADATA_HEADERS or parsing changes; older rows get re-fetched.
# 3: auth_results keeps only Gmail's own (topmost) Authentication-Results header.
PARSE_VERSION = 3

# Everything you received. Gmail excludes Spam and Trash from searches by default.
SCAN_QUERY = "newer_than:{days}d -in:sent -in:drafts -in:chats"
DEFAULT_SCAN_DAYS = 365
# Labels are saved when a message is first fetched. Each scan re-lists which ones
# are read (cheap: listing, no fetching) to keep "% unread" current.
READ_QUERY = SCAN_QUERY + " is:read"

# Sent folder (one-time scan, then incremental): recipient addresses only.
SENT_QUERY = "in:sent"
SENT_HEADERS = ["To", "Cc", "Bcc"]

# ---------------------------------------------------------------- fetch pacing
# Gmail enforces a per-user quota of 15,000 "units" per minute; messages.get
# costs 5 units. Once the minute's budget is spent, every request fails until
# the window resets, so pacing aims just under the budget instead of probing
# past it, and backs off moderately (not sharply) when Gmail still pushes back.

BATCH_SIZE = 25
QUOTA_UNITS_PER_MINUTE = 15_000
GET_COST_UNITS = 5
QUOTA_TARGET = 0.8  # aim for 80% of the budget: room for list calls and clock drift
PACE_MAX = 60.0  # seconds between batches, upper bound
PACE_SPEEDUP = 0.8  # interval multiplier after a clean batch
PACE_SLOWDOWN = 1.5  # interval multiplier after a rate-limited batch
PACE_FLOOR_RAISE = 1.2  # after a rate limit, never go faster than 1/1.2 of the refused pace
RETRY_AFTER_MAX = 60.0  # cap on a Retry-After value from Gmail
MAX_ATTEMPTS = 10  # per message, before giving up until the next scan

# Incremental scans re-list from this long before the newest cached message.
INCREMENTAL_OVERLAP_SECONDS = 24 * 3600
# A full listing repeats this often, to find mail that appears late with an older
# received date (moved out of Spam, restored from Trash), which `after:` misses.
FULL_LISTING_DAYS = 30

# ---------------------------------------------------------------- review page

HOST = "127.0.0.1"  # never 0.0.0.0: the app must not be reachable from the network
PORT = 8765
RATE_WINDOW_DAYS = 90  # emails/week is measured over this window
TRANSACTIONAL_SHARE = 0.5  # company is "likely transactional" if this share of its mail looks it
VISIT_GAP_HOURS = 6  # server starts closer together than this count as the same visit
SIGN_IN_TIMEOUT_SECONDS = 300

# ---------------------------------------------------------------- unsubscribing and trash

USER_AGENT = "Mozilla/5.0 (compatible; BruhBlock/0.1)"  # never personal info
UNSUB_TIMEOUT_SECONDS = 15
UNSUB_MAX_PARALLEL = 8  # across different hosts; one at a time per host
# Per sender + alias, at most this many lists get a request (the newest); the rest are "covered".
UNSUB_CAP_PER_SENDER = 5
TRASH_CHUNK = 500  # message IDs per batchModify call (Gmail allows 1000)
TRASH_PREVIEW_MAX_AGE_MINUTES = 60  # an older "find mail" preview must be redone before trashing
