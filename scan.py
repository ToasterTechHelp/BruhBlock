"""BruhBlock scanner.

Read-only scan of your Gmail that shows who sends you the most email.
Message headers are cached in a local SQLite file (bruhblock.db), so re-runs
only fetch new mail and an interrupted scan resumes where it stopped.

Usage:
    uv run scan.py                      # last 365 days, top 50 senders
    uv run scan.py --days 730           # last 2 years
    uv run scan.py --my-domain example.com   # also show which of your addresses get mail
    uv run scan.py --no-fetch           # report from the cache only
    uv run scan.py --csv senders.csv    # also export the sender table
"""

from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from email.utils import getaddresses, parseaddr
from pathlib import Path

import tldextract
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TimeRemainingColumn
from rich.table import Table

# Read-only: this script cannot modify or delete anything.
SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

ROOT = Path(__file__).resolve().parent
CREDENTIALS_FILE = ROOT / "credentials.json"
TOKEN_FILE = ROOT / "token.json"
DB_FILE = ROOT / "bruhblock.db"

# Only these headers are requested; message bodies are never downloaded.
HEADERS = [
    "From",
    "To",
    "Delivered-To",
    "X-Original-To",
    "X-Forwarded-To",
    "List-Unsubscribe",
    "List-Unsubscribe-Post",
    "List-Id",  # which mailing list; one company can run several
    "Authentication-Results",  # Gmail's SPF/DKIM/DMARC verdict: is the sender genuine?
    "Subject",
]

# Bump when HEADERS or parse_message change; older rows get re-fetched.
SCHEMA_VERSION = 2
RECIPIENT_HEADERS = ("to", "x-original-to", "delivered-to", "x-forwarded-to")

# Gmail enforces a per-user, per-minute quota (messages.get costs 5 units)
# and also limits concurrent requests. Rather than guess the limit, pacing
# adapts: back off sharply when Gmail rejects requests, speed up slowly
# while batches succeed (like TCP congestion control).
BATCH_SIZE = 25
START_INTERVAL = 1.0  # seconds between batches at the start
MIN_INTERVAL = 0.2  # fastest pace allowed
MAX_INTERVAL = 60.0  # slowest pace when heavily rate-limited
SPEEDUP = 0.9  # interval multiplier after a clean batch
SLOWDOWN = 2.0  # interval multiplier after a rate-limited batch
MAX_ATTEMPTS = 10  # per message, before giving up until the next run

CATEGORY_NAMES = {
    "CATEGORY_PROMOTIONS": "Promotions",
    "CATEGORY_UPDATES": "Updates",
    "CATEGORY_SOCIAL": "Social",
    "CATEGORY_FORUMS": "Forums",
    "CATEGORY_PERSONAL": "Primary",
}

console = Console()

# Use tldextract's bundled public-suffix list: no network fetch, deterministic results.
_tld = tldextract.TLDExtract(suffix_list_urls=())


# ---------------------------------------------------------------- auth


def get_service():
    if not CREDENTIALS_FILE.exists():
        console.print(
            f"[red]Missing {CREDENTIALS_FILE.name}.[/red] In Google Cloud Console go to "
            "APIs & Services > Credentials, create an OAuth client ID of type "
            f"[bold]Desktop app[/bold], download the JSON and save it as\n  {CREDENTIALS_FILE}"
        )
        sys.exit(1)

    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError:
            # Apps in "Testing" mode get refresh tokens that expire after 7 days.
            console.print("[yellow]Saved login expired; signing in again.[/yellow]")
            creds = None

    if not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_FILE), SCOPES)
        creds = flow.run_local_server(port=0)

    TOKEN_FILE.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------- storage


def open_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        """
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
            list_id       TEXT,      -- List-Id header
            auth_results  TEXT,      -- Authentication-Results header(s)
            schema        INTEGER    -- SCHEMA_VERSION this row was parsed with
        )
        """
    )
    # Upgrade databases created by older versions of this script.
    existing = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
    for col, typ in (("list_id", "TEXT"), ("auth_results", "TEXT"), ("schema", "INTEGER")):
        if col not in existing:
            conn.execute(f"ALTER TABLE messages ADD COLUMN {col} {typ}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_date ON messages(internal_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_from ON messages(from_addr)")
    return conn


def parse_message(msg: dict) -> tuple:
    headers: dict[str, list[str]] = defaultdict(list)
    for h in msg.get("payload", {}).get("headers", []):
        headers[h["name"].lower()].append(h["value"])

    from_name, from_addr = parseaddr(headers["from"][0] if headers["from"] else "")
    from_addr = from_addr.strip().lower()
    host = from_addr.rpartition("@")[2]
    domain = _tld(host).top_domain_under_public_suffix or host

    recipients = sorted(
        {addr.lower() for key in RECIPIENT_HEADERS for _, addr in getaddresses(headers[key]) if addr}
    )

    list_unsub = " ".join(headers["list-unsubscribe"])
    unsub_post = " ".join(headers["list-unsubscribe-post"]).lower()
    one_click = int("one-click" in unsub_post and "https://" in list_unsub.lower())

    return (
        msg["id"],
        msg.get("threadId"),
        int(msg.get("internalDate", 0)),
        from_name.strip(),
        from_addr,
        domain,
        ",".join(recipients),
        list_unsub,
        one_click,
        ",".join(msg.get("labelIds", [])),
        headers["subject"][0] if headers["subject"] else "",
        headers["list-id"][0] if headers["list-id"] else "",
        "\n".join(headers["authentication-results"]),
        SCHEMA_VERSION,
    )


def save(conn: sqlite3.Connection, messages) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [parse_message(m) for m in messages],
    )
    conn.commit()


# ---------------------------------------------------------------- fetching


def list_message_ids(service, query: str) -> list[str]:
    ids: list[str] = []
    page_token = None
    with console.status("Listing messages...") as status:
        while True:
            resp = (
                service.users()
                .messages()
                .list(userId="me", q=query, maxResults=500, pageToken=page_token)
                .execute(num_retries=5)
            )
            ids.extend(m["id"] for m in resp.get("messages", []))
            status.update(f"Listing messages... {len(ids):,} found")
            page_token = resp.get("nextPageToken")
            if not page_token:
                return ids


def fetch_metadata(service, conn: sqlite3.Connection, ids: list[str]) -> None:
    queue = deque(ids)
    attempts: Counter = Counter()
    gave_up: list[str] = []
    interval = START_INTERVAL
    done = 0
    started_at = time.monotonic()
    last_log = started_at

    progress = Progress(
        "[progress.description]{task.description}",
        BarColumn(),
        MofNCompleteColumn(),
        TimeRemainingColumn(),
        console=console,
    )
    with progress:
        task = progress.add_task("Fetching headers", total=len(ids))
        while queue:
            chunk = [queue.popleft() for _ in range(min(BATCH_SIZE, len(queue)))]
            results: list[dict] = []
            failed: list[str] = []

            def on_response(request_id, response, exception):
                if exception is None:
                    results.append(response)
                elif isinstance(exception, HttpError) and exception.resp.status == 404:
                    pass  # deleted since listing
                else:
                    failed.append(request_id)

            batch = service.new_batch_http_request(callback=on_response)
            for mid in chunk:
                batch.add(
                    service.users()
                    .messages()
                    .get(userId="me", id=mid, format="metadata", metadataHeaders=HEADERS),
                    request_id=mid,
                )

            batch_start = time.monotonic()
            try:
                batch.execute()
            except Exception as exc:  # network hiccup: retry the whole chunk
                progress.console.print(f"[yellow]Batch failed ({exc}); retrying.[/yellow]")
                results, failed = [], list(chunk)

            save(conn, results)  # commit as we go so Ctrl+C loses nothing

            # Failed messages go back to the front of the queue for the next batch.
            for mid in reversed(failed):
                attempts[mid] += 1
                if attempts[mid] >= MAX_ATTEMPTS:
                    gave_up.append(mid)
                else:
                    queue.appendleft(mid)

            ok = len(chunk) - len(failed)
            done += ok
            progress.advance(task, ok)

            if failed:
                interval = min(interval * SLOWDOWN, MAX_INTERVAL)
            else:
                interval = max(interval * SPEEDUP, MIN_INTERVAL)

            now = time.monotonic()
            if now - last_log >= 30:
                rate = done / (now - started_at)
                eta = len(queue) / rate / 60 if rate else float("inf")
                progress.console.print(
                    f"[dim]{done:,}/{len(ids):,} done, {rate:.1f}/s, "
                    f"~{eta:.0f} min left, pacing {interval:.2f}s/batch[/dim]"
                )
                last_log = now

            wait = interval - (now - batch_start)
            if wait > 0:
                time.sleep(wait)

    if gave_up:
        console.print(
            f"[yellow]{len(gave_up)} messages kept failing; run again to retry them.[/yellow]"
        )


# ---------------------------------------------------------------- reporting


def unsub_method(list_unsub: str, one_click: int) -> str:
    lu = list_unsub.lower()
    if one_click:
        return "[green]one-click[/green]"
    if "mailto:" in lu and "http" in lu:
        return "[yellow]link+mailto[/yellow]"
    if "mailto:" in lu:
        return "[yellow]mailto[/yellow]"
    if "http" in lu:
        return "[yellow]web link[/yellow]"
    return "[red]none[/red]"


def strip_markup(s: str) -> str:
    return s.split("]", 1)[1].split("[", 1)[0] if s.startswith("[") else s


def report(conn: sqlite3.Connection, days: int, top: int, my_domains: list[str], csv_path: str | None):
    cutoff_ms = int((time.time() - days * 86400) * 1000)
    rows = conn.execute(
        "SELECT internal_date, from_name, from_addr, from_domain, recipients, list_unsub, one_click, labels "
        "FROM messages WHERE internal_date >= ? ORDER BY internal_date",
        (cutoff_ms,),
    ).fetchall()

    if not rows:
        console.print("No messages in that window.")
        return

    senders: dict[str, dict] = {}
    domains: dict[str, dict] = defaultdict(lambda: {"count": 0, "senders": set()})
    for date, name, addr, domain, _recips, lu, oc, labels in rows:  # oldest -> newest
        s = senders.setdefault(addr, {"count": 0, "names": Counter(), "tabs": Counter()})
        s["count"] += 1
        s["names"][name] += 1
        s["last"] = date
        s["domain"] = domain
        s["unsub"] = unsub_method(lu, oc)  # from the newest message (freshest token)
        for lab in labels.split(","):
            if lab in CATEGORY_NAMES:
                s["tabs"][CATEGORY_NAMES[lab]] += 1
        domains[domain]["count"] += 1
        domains[domain]["senders"].add(addr)

    ranked = sorted(senders.items(), key=lambda kv: kv[1]["count"], reverse=True)
    total = len(rows)

    console.print(
        f"\n[bold]{total:,}[/bold] emails from [bold]{len(senders):,}[/bold] senders "
        f"in the last {days} days\n"
    )

    t = Table(title=f"Top {min(top, len(ranked))} senders", show_lines=False)
    t.add_column("#", justify="right", style="dim")
    t.add_column("Sender")
    t.add_column("Address", style="cyan")
    t.add_column("Emails", justify="right", style="bold")
    t.add_column("%", justify="right")
    t.add_column("Last", justify="right")
    t.add_column("Tab")
    t.add_column("Unsubscribe")
    for i, (addr, s) in enumerate(ranked[:top], 1):
        t.add_row(
            str(i),
            s["names"].most_common(1)[0][0] or "-",
            addr,
            f"{s['count']:,}",
            f"{100 * s['count'] / total:.1f}",
            datetime.fromtimestamp(s["last"] / 1000, timezone.utc).strftime("%Y-%m-%d"),
            s["tabs"].most_common(1)[0][0] if s["tabs"] else "-",
            s["unsub"],
        )
    console.print(t)

    # Companies often send from several addresses/subdomains; group them.
    td = Table(title=f"Top {min(top, len(domains))} sending domains")
    td.add_column("#", justify="right", style="dim")
    td.add_column("Domain", style="cyan")
    td.add_column("Emails", justify="right", style="bold")
    td.add_column("Addresses", justify="right")
    for i, (dom, d) in enumerate(sorted(domains.items(), key=lambda kv: kv[1]["count"], reverse=True)[:top], 1):
        td.add_row(str(i), dom or "-", f"{d['count']:,}", str(len(d["senders"])))
    console.print(td)

    if my_domains:
        report_recipients(rows, my_domains, top)

    if csv_path:
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["address", "name", "domain", "emails", "last_seen", "tab", "unsubscribe"])
            for addr, s in ranked:
                w.writerow([
                    addr,
                    s["names"].most_common(1)[0][0],
                    s["domain"],
                    s["count"],
                    datetime.fromtimestamp(s["last"] / 1000, timezone.utc).strftime("%Y-%m-%d"),
                    s["tabs"].most_common(1)[0][0] if s["tabs"] else "",
                    strip_markup(s["unsub"]),
                ])
        console.print(f"\nWrote {len(ranked):,} senders to {Path(csv_path).resolve()}")


def report_recipients(rows, my_domains: list[str], top: int) -> None:
    """Which of *your* addresses receive mail: the catch-all view."""
    mine = tuple("@" + d.lower().lstrip("@") for d in my_domains)
    counts: Counter = Counter()
    senders_per: dict[str, set] = defaultdict(set)
    for _, _, from_addr, _, recips, *_ in rows:
        for r in recips.split(","):
            if r.endswith(mine):
                counts[r] += 1
                senders_per[r].add(from_addr)

    t = Table(title="Mail received per address at your domain(s)")
    t.add_column("#", justify="right", style="dim")
    t.add_column("Your address", style="cyan")
    t.add_column("Emails", justify="right", style="bold")
    t.add_column("Distinct senders", justify="right")
    for i, (addr, n) in enumerate(counts.most_common(top), 1):
        t.add_row(str(i), addr, f"{n:,}", str(len(senders_per[addr])))
    console.print(t)
    console.print(f"[dim]{len(counts)} distinct addresses at {', '.join(my_domains)} received mail.[/dim]")


# ---------------------------------------------------------------- main


def main() -> None:
    p = argparse.ArgumentParser(description="Scan Gmail (read-only) for your top senders.")
    p.add_argument("--days", type=int, default=365, help="how far back to look (default 365)")
    p.add_argument("--top", type=int, default=50, help="rows per table (default 50)")
    p.add_argument("--my-domain", action="append", default=[], metavar="DOMAIN",
                   help="your own domain(s), to show which of your addresses get mail (repeatable)")
    p.add_argument("--no-fetch", action="store_true", help="skip Gmail, report from the local cache")
    p.add_argument("--csv", metavar="PATH", help="also write the full sender table to a CSV file")
    args = p.parse_args()

    conn = open_db()

    if not args.no_fetch:
        service = get_service()
        # Everything you received; spam and trash are excluded by Gmail by default.
        query = f"newer_than:{args.days}d -in:sent -in:drafts -in:chats"
        ids = list_message_ids(service, query)
        known = {
            r[0] for r in conn.execute("SELECT id FROM messages WHERE schema >= ?", (SCHEMA_VERSION,))
        }
        new_ids = [i for i in ids if i not in known]
        console.print(f"{len(ids):,} messages in window, {len(ids) - len(new_ids):,} already cached, "
                      f"{len(new_ids):,} to fetch.")
        if new_ids:
            console.print("[dim]Progress is logged every 30s. Safe to Ctrl+C; re-run to resume.[/dim]")
            try:
                fetch_metadata(service, conn, new_ids)
            except KeyboardInterrupt:
                console.print("\n[yellow]Stopped. Progress is saved; run again to continue.[/yellow]")

    report(conn, args.days, args.top, args.my_domain, args.csv)


if __name__ == "__main__":
    main()
