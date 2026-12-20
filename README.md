# Social Port Hub

A Telegram-native Bot + WebApp that replaces spreadsheets, group chats, and manual
email drafting for running ~100-member student committees. Committee members submit
event proposals, hall-disposables requests, and post-event self-assessments; a
portfolio admin reviews, approves, and communicates — all from inside Telegram, with
no separate login system.

Built solo end-to-end: schema design, API, background jobs, Telegram bot, and a
vanilla-JS frontend, deployed on Vercel + Supabase.

Full product spec: [`SOCIAL-PORT-HUB.md`](./SOCIAL-PORT-HUB.md).

## Highlights

- **Zero-friction auth** — Telegram's `initData` is HMAC-validated server-side
  (`api/auth.py`); no passwords, sessions, or separate account system.
- **Server-enforced state machine** — proposals move through
  `draft → in_review → submitted → finished → grading → final`, with every legal
  transition (and who's allowed to trigger it) validated against
  `PROPOSAL_STATUS_TRANSITIONS` in `api/models.py`, never trusted from the client.
- **Multi-portfolio RBAC** — Social and Welfare are scoped independently (admins,
  committees, notifications, email templates) via one small helper module
  (`api/portfolio.py`) instead of scattered `if` checks.
- **Post-event grading workflow** — category-specific rubrics, a 14-day
  self-assessment window, scheduled Telegram reminders with delivery receipts, and
  optional Google Drive folders for user-uploaded proof images.
- **Config-driven form linking** — new external (CCA) forms are added via one JSON
  config entry (`GOOGLE_FORM_CONFIGS`), not a migration.
- **Own calendar, no GCP bill** — events live in Postgres and are exposed as a public,
  subscribable iCalendar feed (`GET /api/calendar/feed.ics`) instead of depending on
  the paid Google Calendar API — see [Calendar](#calendar) for why.
- **Approval-gated calendar requests** — any CCA member can request a date (or a
  block-out); an admin approves, edits or sends it back, and only approved dates reach
  everyone else (see [Calendar](#calendar)).
- **Fire-and-forget notifications** — every Telegram push is logged-and-continued on
  failure so a flaky bot API call never blocks or rolls back the underlying DB write.
- **Tested** — pytest suite covering auth, proposal lifecycle, calendar/disposables,
  and grading (`tests/`); 34 reversible Alembic migrations, no hand-edited schema.

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Backend | FastAPI + sync SQLAlchemy 2.0 | Simplest correct choice at ~100 users; no async complexity to pay for |
| Database | PostgreSQL + Alembic | Relational fits the domain; every schema change is a migration |
| Bot | Raw Telegram Bot API over `httpx` | No bot framework; webhook runs inside the same FastAPI process |
| Frontend | Vanilla JS SPA | No build step, served as static files by FastAPI |
| Email | Resend | Admin-editable draft → send, auto-advances proposal status |
| Docs/Drive | Google Docs export and Drive folders | PDF export for email attachments; user-uploaded grading evidence |
| Hosting | Vercel + Supabase | One serverless function; Postgres, Storage and `pg_cron` on Supabase |

## Status

**Phases 1–8 shipped:** registration/approval, committees, the full proposal
lifecycle (comments with replies, status history, category-specific requirements,
poster/PDF/blast-message uploads), an in-app calendar with a public iCalendar feed,
hall disposables requests/approval, admin email drafts/sending via Resend, reminders,
Social/Welfare portfolio separation, config-driven external CCA form linking, and a
post-event grading workflow with Google Drive proof-image folders.

**Phase 9 — AI Proposal Reviewer — is next and final** (deferred, not yet built): read
a proposal's linked Google Doc, send it to an LLM for review, and let the admin vet
suggested comments before they're posted back to the doc. See `SOCIAL-PORT-HUB.md` §11
and `CLAUDE.md` for the current boundary between "built" and "spec only."

**Also backlogged (not scheduled):** bidirectional reminders. Today reminders only
flow user → admin; the plan is an admin compose UI that broadcasts to specific CCAs
(multi-select, grouped Social-then-Welfare, collapsible), a real inbox for users, an
Inbox/Outbox redesign of the shared Reminders tab, and an optional per-reminder
deadline with a "mark as done" action plus scheduled Telegram nudges at send-time,
3-days-left, and 1-day-left (reusing the grading reminder scheduler's
delivery-receipt pattern). See `SOCIAL-PORT-HUB.md` §4.3.6.

The calendar deviates from the original spec: instead of the Google Calendar API
(which requires a GCP billing account), events live in our own database and are
exposed via a free, open **iCalendar (.ics) feed** that anyone can subscribe to from
Google/Apple/Outlook calendar apps — see [Calendar](#calendar) below.

## Local development

For grading setup and workflow rules, see [Grading](docs/grading.md).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in TELEGRAM_BOT_TOKEN, DATABASE_URL, ADMIN_TELEGRAM_IDS, SECRET_KEY

# Postgres must be running and DATABASE_URL pointing at it
alembic upgrade head

uvicorn api.main:app --reload
```

Email sending requires `RESEND_API_KEY` and `RESEND_FROM_EMAIL` (a verified Resend
sender). Without them, drafts and reminder features still work, but sending an email
returns a clear configuration error.

The optional AI proposal reviewer uses Gemini's `generateContent` API with a structured
JSON response. Set `AI_REVIEWER_ENABLED=true`, `GEMINI_API_KEY`, and optionally
`AI_REVIEWER_MODEL` in `.env`; keep the key server-side and never expose it to the browser.

The webapp is served at `/` from static files in `webapp/`; the API lives under `/api`.
Health check: `GET /api/health`.

**Testing the webapp outside Telegram:** with `ENVIRONMENT=development` and no
`TELEGRAM_BOT_TOKEN` set, the frontend and `api/auth.py` fall back to a `dev_telegram_id`
identity so you can open `http://localhost:8000` directly in a browser. Set
`localStorage.dev_telegram_id` in devtools to switch identities (e.g. an ID listed in
`ADMIN_TELEGRAM_IDS` to see the admin dashboard). This bypass is hard-disabled the
moment `TELEGRAM_BOT_TOKEN` is set, so it can't leak into a real deploy.

### Running tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Telegram setup

1. Create a bot via [@BotFather](https://t.me/BotFather), grab `TELEGRAM_BOT_TOKEN`.
2. Set `TELEGRAM_WEBAPP_URL` to your deployed HTTPS URL (WebApp requires HTTPS; use a
   tunnel like `ngrok` for local testing).
3. Register the webhook once your app is deployed:
   ```bash
   curl -F "url=${TELEGRAM_WEBAPP_URL}/api/telegram/webhook" \
        -F "secret_token=${TELEGRAM_WEBHOOK_SECRET}" \
        "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/setWebhook"
   ```
4. In BotFather, set the WebApp menu button (`/setmenubutton`) to `TELEGRAM_WEBAPP_URL`.
5. Add your own numeric Telegram user ID to `ADMIN_TELEGRAM_IDS` (comma-separated) so you
   land in the admin dashboard instead of the registration flow.

The bot supports persistent `/register` and `/disposable` conversations. Users can use
`/cancel` (or the inline Cancel button) at any step; unfinished conversations remain in
the database until they are submitted or cancelled. Registration and disposable
decisions are available from both Telegram inline buttons and the admin WebApp.

### Borrowing tables and the cambro

`/borrow` lets an approved member request the shared foldable tables (4) and the cambro
drink dispenser (1) for a date range. Any admin gets the request with Approve/Reject
buttons; the bot refuses quantities that aren't free for the chosen dates, and approval
re-checks availability. Items count as out until the owner confirms they are back.
Borrowers prove a return with `/return` and a photo (also offered as a button in their
reminders); the owner gets the photo with Confirm returned / Not yet buttons, and the
photo is kept for the admin WebApp's **Borrowing** tab. Admins can send `/borrowed` for
where every item is right now. Borrowers are reminded the day before and on the return
date, then daily when overdue (production only, after `COLLECTION_REMINDER_HOUR`), and
admins get an overdue digest. Admins can delete any request (`/deleteborrow <id>`, the
Delete buttons under `/borrowed`, or the Borrowing tab) with an optional reason: it removes
the row so its reminders stop, tells the borrower (unless it was already returned/rejected
history), and tells the other admins. The inventory totals live in
`api/services/borrowing.py:ITEM_TOTALS`.

## Calendar

Events live entirely in our own Postgres table (`calendar_events`) — created, listed,
and filtered through the webapp only. There's no external calendar API, no GCP project,
and no cost.

### Linking proposals to planned dates

A proposal can be tied to one of its own CCA's **approved** calendar dates, so a planned
date and the proposal that will use it stay in step (and block-out clashes show up while
the CCA is still planning). It is strictly **one-to-one**: a calendar entry holds at most
one proposal, and a proposal at most one entry. Several entries, and so several
proposals, can still fall on the same *day*.

- Link from either side: the proposal page ("Planned calendar date") or the date's panel
  on the Calendar tab ("Link a proposal"). It is one link, stored as
  `proposals.calendar_event_id` (unique), so both screens always agree. Linking sets the
  proposal's event date to the planned date.
- Because linking sets the proposal's event date, members can link or unlink only while
  the proposal is a draft or needs action (when they can edit its date anyway). Admins
  can at any open stage; once a proposal has finished the link is fixed.
- The date picker lists only approved, upcoming dates that aren't already taken, and
  marks any that fall on another CCA's block-out.
- If the proposal's own date and its linked date later differ (either was edited), the
  proposal shows a **mismatch** warning, computed on read. Fix it by using the calendar
  date, editing the proposal's date, or unlinking.
- If an admin sends the date back or deletes it, the proposal is **unlinked**, keeps a
  notice saying why until someone dismisses it, and all admin IDs get a Telegram message.
- Finishing a proposal on its planned day reuses that calendar entry. Finishing on a
  different day creates a new entry, unlinks the old one with a notice, and tells the
  admins so they can clear the stale date.

### Date requests and approval

Any approved committee member can add a date for their CCA from the Calendar tab
("+ Request a date"), optionally flagged as a **block-out** (a date their CCA holds, so
other CCAs' proposals on it are flagged). Admins' own events skip approval.

| Status | Who sees it | What can happen next |
|---|---|---|
| `pending` | That CCA's members and admins | Admin approves, edits, sends back, or deletes; the CCA can delete it |
| `sent_back` | That CCA's members and admins | A member edits it and resubmits (back to `pending`) |
| `approved` | Everyone | Admin can still edit, send back, or delete it |

- Members can only edit a date after an admin sends it back. Admins can edit any date,
  before or after approving it.
- When an admin edits a member's request, the CCA sees a "what changed" notice (old
  value struck through) until one member taps **Got it**. The first-submitted values are
  kept in `calendar_events.original_values`, so several edits show as one net change.
- Admins get an **Awaiting approval** list (`GET /api/calendar/pending`) on the Calendar
  tab. Telegram messages go to all admin IDs on a new or resubmitted request, and to the
  whole CCA on approval, send-back, and admin edits (fire-and-forget).
- Only `approved` dates count everywhere else: the `.ics` feed, the block-out list, and
  the proposal block-out clash warning all ignore pending and sent-back dates.

For people who want hall events to show up in their own phone's calendar app, the app
also publishes a public **iCalendar feed** at `GET /api/calendar/feed.ics`, which Google
Calendar, Apple Calendar, and Outlook can all "subscribe to" natively (Settings → Add
calendar → From URL). Subscribed calendars are read-only and typically refresh every few
hours, not instantly — fine for a hall events calendar. The feed only carries approved dates. The webapp's Calendar tab shows
a "Subscribe from your phone's calendar app" link with the URL, so nobody needs to know
this endpoint exists.

Set `CALENDAR_FEED_TOKEN` (any random string) to require it as a `?token=` query param
on that URL — this keeps the feed from being trivially guessable by outsiders, similar
to how Google Calendar's own "secret address in iCal format" works. Leave it blank to
serve the feed with no token (fine for local dev).

## Database on Supabase

Set `DATABASE_URL` to Supabase's **transaction pooler** (port 6543); the app then uses no
connection pool of its own. Set `DATABASE_URL_DIRECT` to the **session pooler** (port 5432,
same host and user) so `alembic upgrade head` uses it instead. Add `?sslmode=require` to
both. Migration `0029` enables row-level security on every table; turn the Data API off in
the Supabase dashboard as well, and enable RLS in any migration that adds a table.

## Deployment (Vercel + Supabase)

The app runs as one Vercel Function (the `web` service in `vercel.json`, entrypoint `api/main.py`) pinned to Tokyo
(`hnd1`, next to the Supabase project) in `vercel.json`.

- **Database**: Supabase Postgres, see above. Migrations are not run by Vercel: run
  `alembic upgrade head` from a workstation or CI before deploying a change that adds one.
- **Files**: with `STORAGE_MODE=supabase`, posters and borrow return photos live in the
  private `uploads` Storage bucket. The browser uploads posters straight to Storage through
  a one-time signed URL (`/api/proposals/{id}/poster/upload-url` → PUT → `/confirm`) and
  downloads through short-lived signed URLs, so files never hit Vercel's 4.5 MB body limit.
  `scripts/move_files_to_storage.py` moves bytes still stored in the database.
- **Scheduled jobs**: there is no long-lived process on Vercel, so the in-process loops are
  off there (`VERCEL=1` is detected automatically; `SCHEDULER_MODE` overrides). Supabase
  `pg_cron` + `pg_net` call `POST /api/cron/{grading,reminder-nudges,collection-digest,borrow-reminders}`
  with `Authorization: Bearer $CRON_SECRET`. `supabase/setup.sql` creates the bucket,
  stores the URL and secret in Vault, and schedules the jobs.
- **Telegram webhook**: updates are handled before the response is returned (background
  work after a response is not reliable on serverless).
- **Start-up guard**: with `ENVIRONMENT=production` the app refuses to start if
  `SECRET_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `CALENDAR_FEED_TOKEN`,
  `CRON_SECRET` (when jobs run externally) or the Supabase Storage settings are missing.

First deploy / cutover:

1. Set the environment variables in Vercel (everything in `.env`, plus `ENVIRONMENT=production`,
   `STORAGE_MODE=supabase`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `CRON_SECRET`) and deploy.
2. Pause the old deployment, then `alembic upgrade head` on Supabase and copy the data with
   `scripts/copy_database.py --replace`, then `scripts/move_files_to_storage.py`.
3. Run `supabase/setup.sql` in the Supabase SQL editor with the deployed URL and `CRON_SECRET`.
4. Point `TELEGRAM_WEBAPP_URL` and the BotFather menu button at the Vercel domain, redeploy,
   and re-run the `setWebhook` step above.

The `Procfile` still works for a single long-running host (Railway); there the in-process
scheduler runs as before and `STORAGE_MODE` can stay `database`.

## Project layout

```
api/         FastAPI app, models, routes, services (Telegram, Resend, Google Docs/Drive/Forms)
bot/         Telegram commands and persistent registration/disposable conversations + outbound notifications
webapp/      Vanilla JS SPA (Telegram WebApp UI)
migrations/  Alembic (24 migrations, schema history)
docs/        Feature-specific operational docs (e.g. grading setup)
tests/       pytest — auth, proposals, calendar/disposables, grading
```
