# Delivery brief — S3-TRK-009 (this ticket)

Internal cross-reference of the bid's commitments to the delivery.
Public-facing artefacts are the GitHub repo, its README, and the verification
log; this file stays in `outbox/` as the review record.

## 0-1 Scope-sentence → implementation + test map

Scope sentences from the ticket, verbatim:

1. *"At 02:00 daily, aggregate the previous day's events and write into
   member_daily_activity: stat_date, site_id, contact_id, company_id, active
   (had any event on the day), launch_count, page_views, resource_views,
   resource_publishes, connect_requests, event_views, event_registers,
   event_checkins, faq_asks, shares."*
   - Implementation: `aggregate.py::aggregate_day` → the day window is
     `[stat_date 00:00 UTC, stat_date+1 00:00 UTC)`; for the daily 02:00 job,
     `stat_date = today − 1`. Counters are mapped by name via
     `EVENT_FIELD_MAP`; `active` is set on the first counted event.
   - Test: `TestAC1CountsMatchHandComputed` asserts every one of the ten
     counters by field name on every written row.
2. *"the company-level company_daily_activity is aggregated from that
   company's contacts, where active_contacts is the number of active contacts
   on the day."*
   - Implementation: second pass in `aggregate_day` builds
     `company_daily_activity` from the freshly computed member rows;
     `active_contacts = sum(1 for row if row.active)`.
   - Test: `TestAC1CountsMatchHandComputed` asserts `active_contacts`,
     `member_rows`, and `total_events` per company against the fixture.
3. *"Anonymous events before authentication are attributed to a contact via
   track_identity_link."*
   - Implementation: in `_compute_member_rows`, events with `contact_id IS
     NULL` are looked up in `track_identity_link` by `anon_id` and attributed
     to that contact when a link exists; the raw event row is read-only.
   - Test: `TestAC3AnonymousAttributedViaLink` — three linked anon_ids must
     contribute to their contact, the fourth (never linked) must not, and the
     raw table still holds 120 NULL-contact events after the run.
4. *"Supports re-running for a specified date (delete-then-write within the
   same transaction to ensure idempotency)."*
   - Implementation: `aggregate_day` deletes existing
     `member_daily_activity` and `company_daily_activity` rows for
     `(stat_date, org_id, site_id)` and inserts the recomputed rows inside the
     same transaction.
   - Test: `TestAC2RerunIdempotent` snapshots rows after run 1, re-runs, and
     asserts the snapshot and the row count are unchanged.
5. *"a backfill command for a date range."*
   - Implementation: `activity_daily.cli` / `python -m activity_daily
     --start ... --end ...` walks `[start, end]` one day at a time through
     `aggregate_range`, printing rows per day.
   - Test: `TestAC4BackfillSevenDays` runs 7 consecutive days and asserts the
     log sequence (also run end-to-end; see verification_log §3).
6. *"a database lease guarantees single-instance execution."*
   - Implementation: `pg_try_advisory_lock(ADVISORY_LOCK_KEY)` at the top of
     `aggregate_day`; on contention the run writes a `skipped_locked`
     run-log row and returns without touching summaries.
   - Test: `test_lease_contention_skips_without_writing` holds the lock from
     a second connection and asserts the skip path.
7. *"record duration and row count for each run, with failure alerts."*
   - Implementation: every `aggregate_day` call writes an
     `aggregation_run_log` row (`member_rows_written`, `company_rows_written`,
     `duration_ms`, `started_at`, `finished_at`, `status`); on exception it
     re-records a `failed` row in a fresh transaction and fires `alert(...)`.
   - Tests: AC1 asserts the success log; `test_failure_rolls_back_and_alerts`
     asserts the failed log, the alert callback, and that prior rows are
     intact; `test_lease_contention_skips_without_writing` asserts
     `skipped_locked`.
8. *[Deliverables] Aggregation task, models and migrations for the two
   summary tables, backfill command, tests.*
   - All four present: `aggregate.py`, `models.py` +
     `migrations/versions/0001_activity_daily.py`, `cli.py`, `tests/`.
9. *[Dependencies] S2-CRM (interface stubs or mocks may be used first).*
   - Stub tables `crm_contact` and `track_identity_link` plus
     `track_event` carry the minimal contract columns; README
     "Dependencies and integration points" documents how the real tickets
     replace them. No mock is used in the aggregation path itself — tests run
     the real engine end-to-end against real PG 16.

## 0-2 Acceptance criteria → tests

| AC (verbatim) | Test | Status |
|---|---|---|
| The aggregated results of 1,000 fictional events match the manual calculations | `TestAC1CountsMatchHandComputed` | PASSED |
| Re-running twice on the same date produces identical results | `TestAC2RerunIdempotent` | PASSED |
| Anonymous events before authentication are attributed to the corresponding contact | `TestAC3AnonymousAttributedViaLink` | PASSED |
| The backfill command can process 7 consecutive days and output the row count for each day | `TestAC4BackfillSevenDays` + live CLI run (§3 of verification_log) | PASSED |

## 0-3 Boundaries

- Price/time: $120 flat, 48–72h — unchanged.
- Exclusions honoured: no metrics API (TRK-010), no page/funnel stats
  (TRK-011), no real S2-CRM (stub only), no third-party fees/SDKs, no other
  S3-TRK tickets.
- Fictional data only (fixture UUIDs derived from labels under
  `//fiction/*`); no real personal or company information; the client's name
  does not appear anywhere.
- Config/secrets: env-only (`ACTIVITY_DAILY_DATABASE_URL`,
  `ACTIVITY_DAILY_TEST_BASE_URL`); no secrets in source.
- No outbound third-party SDKs; only PostgreSQL wire traffic.

## 0-4 Platform conventions

- Python 3.11+ / SQLAlchemy 2 / Alembic / PostgreSQL 16 ✔ (runtime: 3.13.14,
  SQLAlchemy 2.1.9, Alembic 1.20.1, PG 16.9).
- Convention columns on every business table ✔ (see verification_log §4).
- No money fields in this ticket — the "cents as integer" rule does not
  apply here.

## 0-5 Deliverable carrier

- Public GitHub repository, URL + commit SHA will be recorded in the
  solution text after push.
- Small artefacts pasted inline into the solution text: pytest summary and
  the backfill CLI output (both also in the repo under `evidence/`).
