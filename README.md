# BruhBlock

A small local web app for cleaning marketing email out of one Gmail account:
scan your inbox, review who emails you (grouped by company), keep what matters,
unsubscribe properly from the rest, and optionally move their mail to Trash.

It runs only on your own computer (`127.0.0.1`), stores everything locally, and
talks only to Gmail and to the unsubscribe links in your email.

## What it does (and doesn't)

- **Review page:** one row per company, with emails/week, % unread, whether you've
  ever written to them, and a "likely transactional" hint (bank alerts, receipts).
- **Keep list:** keep a whole domain, a sender, or one of your addresses. Kept mail
  is never offered for unsubscribe or trash. That check runs again before every action.
- **Unsubscribe:** only through the standard "one-click" unsubscribe that Gmail
  shows next to a sender's name (RFC 8058), and only for email that Gmail
  confirmed really came from that company (it passed DMARC). Senders without
  one-click get no unsubscribe button. BruhBlock doesn't use mailto links, web
  forms or a hidden browser.
- **Trash (optional):** shows a preview first, skips starred and Important mail,
  and can be undone from the Done page. Trash only, never a permanent delete:
  Gmail empties Trash after 30 days.
- **Not included:** moving mail into a label instead of unsubscribing, scheduled syncing, hosting.

## Setup

You need Python 3.12+ and [uv](https://docs.astral.sh/uv/).

1. **Create Google API credentials** (one time, free):
   1. In the [Google Cloud Console](https://console.cloud.google.com/), create a
      project and enable the **Gmail API**.
   2. Under _Google Auth Platform_, set up the OAuth consent screen. The user type
      is **External**, and you add your own Gmail address as a **test user**.
   3. Create an **OAuth client ID** of type **Desktop app** and download its JSON.
   4. Save it as `data/credentials.json` in this folder. `data/` is gitignored;
      never commit it.
2. **Install and run:**
   ```sh
   uv sync
   uv run python -m bruhblock
   ```
   It opens http://127.0.0.1:8765.
3. Click **Connect Gmail** and approve access. Google warns that the app is
   "unverified". That's expected for your own test project.

Permissions requested: `gmail.readonly` (read headers) and `gmail.modify`
(move to and from Trash). Never full mailbox access, which would also allow
permanent deletes.

While the Google project is in _Testing_ mode, the sign-in expires every 7 days.
When it does, BruhBlock asks you to sign in again.

## Using it

1. **Scan now** reads your email headers from the last year (the first scan can
   take a while because of Gmail's rate limits; later scans only fetch new mail).
2. Review companies: **Keep**, **Decide later**, or tick subscriptions to unsubscribe.
3. **Unsubscribe ticked…** opens a confirm page that shows exactly what will
   happen. Tick "Also trash their mail" to see a preview of what would be trashed.
4. The **Done** page shows the results, with Retry for failed unsubscribes and Undo for trash.

## Files

| Path                  | What                                                                         |
| --------------------- | ---------------------------------------------------------------------------- |
| `data/`               | Your credentials, login token, local database, keep-list backup (gitignored) |
| `bruhblock/core/`     | Pure logic (parsing, grouping, keep rules, safety checks)                    |
| `bruhblock/gmail/`    | The only code that talks to Google                                           |
| `bruhblock/services/` | Scans, unsubscribe, trash, undo (background jobs)                            |
| `bruhblock/web/`      | FastAPI app, templates, vendored Pico.css + htmx                             |

## Development

```sh
uv run pytest
```
