# activity-daily — daily member & company activity aggregation (S3-TRK-009)

Aggregates each day's raw `track_event` rows into two summary tables for the
member-space analytics surface:

* **`member_daily_activity`** — one row per `(stat_date, site_id, contact_id)`.
  Carries the ticket's 15 spec fields verbatim: `stat_date`, `site_id`,
  `contact_id`, `company_id`, `active` (had any counted event that day) plus
  the ten event counters `launch_count`, `page_views`, `resource_views`,
  `resource_publishes`, `connect_requests`, `event_views`, `event_registers`,
  `event_checkins`, `faq_asks`, `shares`. Pre-authentication anonymous events
  (events whose `contact_id IS NULL`) are attributed to a contact through
  `track_identity_link` (`anon_id -> contact_id`); the raw row is never
  rewritten.
* **`company_daily_activity`** — one row per `(stat_date, site_id, company_id)`,
  aggregated from that company's contacts in `member_daily_activity`.
  `active_contacts` is the number of contacts with `active = true` on the day.

## Run behaviour

* Re-running a stat_date is **idempotent**: existing rows for that
  `(stat_date, org_id, site_id)` are deleted and the recomputed rows are
  inserted **inside the same transaction**. A second run yields identical
  rows; a mid-run failure rolls everything back, leaving prior results intact.
* A **PostgreSQL advisory lock** (`pg_try_advisory_lock`, key stable per
  deployment) guarantees **single-instance execution**. A contending run
  writes a `skipped_locked` run-log row and exits without touching summaries.
* Each run writes an `aggregation_run_log` row with `member_rows_written`,
  `company_rows_written`, `duration_ms`, `started_at`, `finished_at`, and
  `status = success | failed | skipped_locked`. Failures also fire an alert
  (default sink: `stderr`; override the `alert` callable for your SIEM).

## Layout

```
src/activity_daily/
  config.py    # env-only configuration; no secrets in code
  db.py        # SQLAlchemy 2 engine/session factory
  models.py    # business tables + 2 summary tables + run log, all with the
               # convention columns: id(UUID) org_id site_id created_at
               # created_by updated_at deleted_at (soft delete)
  aggregate.py # aggengine: per-day recompute, advisory lease, run-log, alerts
  cli.py       # backfill command
migrations/
  versions/0001_activity_daily.py  # creates every table above
tests/
  conftest.py                  # deterministic fictional fixture, 1000 events
  test_daily_aggregation.py    # AC tests 1..4 + lease + failure rollback
```

## Dependencies and integration points

*Depends on the S2-CRM ticket's core objects.* Until that ticket lands, two
stub tables carry only the columns the aggregator needs; the real CRM ticket
will swap them for the canonical schema:

| Stub | Integration contract for the real ticket |
|---|---|
| `crm_contact` (id, company_id, display_name + convention columns) | CRM must expose contact→company membership with the same grain. |
| `track_identity_link` (anon_id, contact_id, linked_at, source + convention columns, `UNIQUE(anon_id)`) | Auth ticket writes the link at first sign-in; this ticket only reads. |
| `track_event` (event_type, anon_id, contact_id, occurred_at + convention columns) | Ingest ticket owns the raw stream; this ticket reads it append-only. |

All three are filled with **fictional test data** in this repo (the test
fixture in `tests/conftest.py`). No real persons or companies appear anywhere.

## Quick start

```bash
# 1. Python 3.11+, PostgreSQL 16 available
# 2. Point at your database (env-only config)
export ACTIVITY_DAILY_DATABASE_URL="postgresql+psycopg://user:pass@host:5432/activity_daily"

# 3. Apply migrations
alembic upgrade head

# 4. Install the package (or just run with PYTHONPATH=src)
pip install -e ".[dev]"

# 5a. Aggregate yesterday (the 02:00 daily job in cron / your scheduler)
python -c "
from datetime import date, timedelta
from activity_daily import aggregate, db
with db.make_session_factory()() as s:
    print(aggregate.aggregate_day(s, date.today() - timedelta(days=1),
                                  site_id='site-demo-0000', org_id='org-demo-0000'))
"

# 5b. Backfill a range: one line per day with rows written (see AC4)
python -m activity_daily --start 2026-11-01 --end 2026-11-07
# -> 2026-11-01 status=success member_rows=... company_rows=... duration_ms=...
#    ...
```

## Tests

Tests run on a **real PostgreSQL 16** instance (no SQLite fallback, no mocks
of the aggregation path). Alembic migrations create the schema fresh.

```bash
export ACTIVITY_DAILY_TEST_BASE_URL="postgresql+psycopg://postgres@<db-host>:5432/postgres"
pytest -q
# 6 passed
```

The four acceptance criteria map to test cases as follows:

| AC | Test |
|---|---|
| 1 — 1,000 fictional events aggregate to the manual calculation | `TestAC1CountsMatchHandComputed` |
| 2 — re-running the same date twice produces identical rows | `TestAC2RerunIdempotent` |
| 3 — pre-auth anonymous events are attributed via `track_identity_link` | `TestAC3AnonymousAttributedViaLink` |
| 4 — backfill processes 7 consecutive days and reports rows/day | `TestAC4BackfillSevenDays` |

Two extra behaviours are covered by the same file: advisory-lease contention
(`test_lease_contention_skips_without_writing`) and rollback-with-alert on
failure (`test_failure_rolls_back_and_alerts`).

See `verification_log.md` for the actual commands and raw outputs of the run
behind this delivery.
