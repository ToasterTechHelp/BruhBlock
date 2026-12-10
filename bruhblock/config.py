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
# Never add "https://mail.google.com/": it allows permanent deletion.
SCOPES = [SCOPE_READONLY]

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

# ---------------------------------------------------------------- fetch pacing
# Gmail enforces a per-user, per-minute quota (messages.get costs 5 units) and
# limits concurrent requests. Pacing adapts instead of guessing the limit.

BATCH_SIZE = 25
PACE_START = 1.0  # seconds between batches at the start
PACE_MIN = 0.2
PACE_MAX = 60.0
PACE_SPEEDUP = 0.9  # interval multiplier after a clean batch
PACE_SLOWDOWN = 2.0  # interval multiplier after a rate-limited batch
MAX_ATTEMPTS = 10  # per message, before giving up until the next scan

# ---------------------------------------------------------------- unsubscribing (Phase 2)

USER_AGENT = "Mozilla/5.0 (compatible; BruhBlock/0.1)"  # never personal info
UNSUB_TIMEOUT_SECONDS = 15
UNSUB_MAX_PARALLEL = 8  # across different hosts; one at a time per host
