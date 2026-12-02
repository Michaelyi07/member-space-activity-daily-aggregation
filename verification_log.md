# Verification log

Environment and versions (see `evidence/env_versions.txt`):

* OS: Windows 10/11 64-bit
* Python 3.13.14
* PostgreSQL 16.9 (Visual C++ build 1943, 64-bit)
* SQLAlchemy 2.1.9 · Alembic 1.20.1 · pytest 9.2.0 · psycopg 3 (binary)

Each command below was run with the exit code shown; raw terminal output is
preserved verbatim in the `evidence/` files listed beside it.

## 1. Migrations on a fresh schema (real PG 16)

```cmd
set ACTIVITY_DAILY_DATABASE_URL=postgresql+psycopg://postgres@<db-host>:5433/activity_daily_test
alembic upgrade head
```

The test session also re-runs migrations against a clean `public` schema on
every run — see `tests/conftest.py::_run_migrations`, wired into the
`migrated_database` fixture that every DB test depends on.

## 2. Full AC suite — 6 tests, all on the real aggregation path

```cmd
set ACTIVITY_DAILY_TEST_BASE_URL=postgresql+psycopg://postgres@<db-host>:5433/postgres
pytest tests/ -v
```

Raw output: `evidence/pytest_full_output.txt` — 6 passed in ~7s.

Per-criterion mapping:

| AC | Test | Raw evidence |
|---|---|---|
| AC1 — 1000 fictional events match manual calculation | `TestAC1CountsMatchHandComputed` | PASSED |
| AC2 — re-running the same date twice produces identical rows | `TestAC2RerunIdempotent` | PASSED |
| AC3 — pre-auth anonymous events are attributed via `track_identity_link` | `TestAC3AnonymousAttributedViaLink` | PASSED |
| AC4 — backfill 7 consecutive days with row counts per day | `TestAC4BackfillSevenDays` | PASSED |

Two defensive behaviours are also covered: advisory-lease contention writes a
`skipped_locked` run-log row and leaves summaries untouched
(`test_lease_contention_skips_without_writing`), and a synthetic mid-run
failure rolls back the transaction, leaves prior rows intact, records a
`failed` run-log entry, and fires the alert
(`test_failure_rolls_back_and_alerts`).

Manual calculation for AC1 is done in `tests/conftest.py::_build_plan` —
the 1000 fictional events are generated from a deterministic fictional seed,
and each contact's expected 10 counters are accumulated in the fixture, not
in the aggregation code path. AC1 then reads every field of every written
`member_daily_activity` row and asserts equality against those hand-computed
counters; `company_daily_activity.active_contacts` and `total_events` are
asserted against the same fixture.

## 3. Backfill CLI over a 7-day range (AC4 end-to-end)

```cmd
set ACTIVITY_DAILY_DATABASE_URL=postgresql+psycopg://postgres@<db-host>:5433/activity_daily_test
set PYTHONPATH=src
python -m activity_daily --start 2026-11-20 --end 2026-11-26
```

Raw output (verbatim; also saved at `evidence/backfill_cli_output.txt`):

```
2026-11-20 status=success member_rows=20 company_rows=4 duration_ms=291
2026-11-21 status=success member_rows=0 company_rows=0 duration_ms=6
2026-11-22 status=success member_rows=0 company_rows=0 duration_ms=4
2026-11-23 status=success member_rows=0 company_rows=0 duration_ms=3
2026-11-24 status=success member_rows=0 company_rows=0 duration_ms=6
2026-11-25 status=success member_rows=0 company_rows=0 duration_ms=5
2026-11-26 status=success member_rows=0 company_rows=0 duration_ms=4
backfill complete: 7 day(s), all_success=True
```

One line per day, with the row count for that day. `2026-11-20` carries the
fixture events (20 active member rows across 4 companies); the neighbouring
days have no events and correctly aggregate to zero rows.

## 4. Field-level correspondence with the ticket spec

`member_daily_activity` stat fields, verbatim from the ticket scope
(`stat_date, site_id, contact_id, company_id, active, launch_count,
page_views, resource_views, resource_publishes, connect_requests,
event_views, event_registers, event_checkins, faq_asks, shares`):

* `aggregate.py::EVENT_FIELD_MAP` maps each of the ten event types to its
  column by name; any other event type is ignored.
* AC1 asserts each of those ten columns, by name, on every written row.

Convention columns required across all business tables (`id (UUID), org_id,
site_id, created_at, created_by, updated_at, deleted_at (soft delete)`) are
present on `track_event`, `track_identity_link`, `crm_contact`,
`member_daily_activity`, `company_daily_activity`, and `aggregation_run_log`
— see the `BUSINESS_COLUMNS` tuple in `migrations/versions/0001_activity_daily.py`.
