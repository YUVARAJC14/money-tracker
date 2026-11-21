# Money Tracker: Project Context

Personal web app that replaces my Notion daily notes. One user (me), used mostly on a phone.
It must open fast, never lose data, and never make me calculate by hand.

## Stack (do not change without asking)
- Backend: FastAPI + Uvicorn, Python
- Database: Neon PostgreSQL (DATABASE_URL in .env), SQLAlchemy 2.0
- Frontend: Jinja2 templates + HTMX + Tailwind (CDN is fine), mobile-first, installable PWA later
- Tests: pytest
- Deploy: Render free tier (later)

## Core idea: the daily balance checksum
Each day I note my actual GPay balance at the end of the day. The app computes the
balance from my entries and compares: computed vs actual. A mismatch means an entry is
missing or wrong. This is the main feature.

computed_end_of_day = previous day's actual balance + sum(IN entries) - sum(OUT entries)
(per account, for entries that day, excluding soft-deleted rows)

## Data model
- accounts: id, name  (seed: GPay/Bank, Cash, Supermoney)
- people: id, name
- transactions:
  - id, date, amount NUMERIC(12,2), note, category (text), created_at
  - direction: 'in' (money came into my account), 'out' (money left my account),
    'none' (someone else paid for me; no account effect)
  - account_id (nullable, null when direction = 'none')
  - person_id (nullable: who sent / received / paid)
  - group_id (nullable: links pass-through entries, e.g. X sends me 30, I forward the same 30)
  - deleted_at (nullable): SOFT DELETE only, never hard delete
- day_balances: date, account_id, actual_balance NUMERIC(12,2), unique(date, account_id)

Categories: food, travel, movies, shopping, recharge, medical, gym, sports, loans, family, friends, other

## Hard rules
- Money is NUMERIC / Decimal, never float.
- Soft delete only. Provide a trash view and restore.
- Dates are India time (Asia/Kolkata).
- Quick add must take about 3 taps: amount, person, category, save.
- Write pytest tests for the balance logic. Real example to test against:
  start 11,759.61; +30, -30, -10, -30, +300 gives 12,019.61.
- Small commits. After each task, explain what you changed in plain language.
- Plan first: show a plan and wait for my OK before writing code.

## Build order
1. Schema, login, quick-add, transaction list, soft delete (Day 1)
2. Balance engine + day check + tests (I write the core logic myself)
3. People ledger (raw SQL reports), month summary, CSV export, PWA
4. "Paste my day's paragraph" importer with Gemini + review screen, checked against the day balance

## Out of scope for now
Daily-events diary, charts, multi-user, bank API integration.