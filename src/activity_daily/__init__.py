"""Daily member & company activity aggregation (S3-TRK-009).

At 02:00 UTC daily, aggregate the previous UTC day's events from track_event
into member_daily_activity (per contact) and company_daily_activity (per
company). Pre-auth anonymous events are attributed to contacts through
track_identity_link (S2-CRM stubbed). Re-running a date is idempotent:
delete-then-write in a single transaction. A PostgreSQL advisory lock acts as
a lease guaranteeing single-instance execution; each run records duration and
row counts in aggregation_run_log, with a failure alert on error.
"""
