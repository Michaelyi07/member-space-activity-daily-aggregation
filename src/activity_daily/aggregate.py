"""Daily aggregation: track_event -> member_daily_activity + company_daily_activity.

Event-type contract (verbatim field names from the ticket; each maps to one raw
event_type string):

    launch_count        <- "launch"
    page_views          <- "page_view"
    resource_views      <- "resource_view"
    resource_publishes  <- "resource_publish"
    connect_requests    <- "connect_request"
    event_views         <- "event_view"
    event_registers     <- "event_register"
    event_checkins      <- "event_checkin"
    faq_asks            <- "faq_ask"
    shares              <- "share"

Identity: a raw event counts for contact_id directly when authenticated; when
anonymous (contact_id IS NULL) it is attributed through track_identity_link by
anon_id. Raw rows are never rewritten; attribution is read-side only. An
anon_id with no link stays unattributed and contributes nothing.

Idempotency: re-running a date DELETEs the existing member/company rows for
(stat_date, site_id) and INSERTs the recomputed rows inside the same
transaction. A second run yields identical rows. A failure mid-way rolls the
whole transaction back, leaving prior results intact, and emits a failure
alert.

Lease: pg_try_advisory_lock (session-scoped) guarantees single-instance
execution. A contending run writes a 'skipped_locked' run-log row and exits 0.
"""
from __future__ import annotations

import sys
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from . import config
from .models import (
    AggregationRunLog,
    CompanyDailyActivity,
    CrmContactStub,
    MemberDailyActivity,
    TrackEventStub,
    TrackIdentityLinkStub,
)

EVENT_FIELD_MAP: dict[str, str] = {
    "launch": "launch_count",
    "page_view": "page_views",
    "resource_view": "resource_views",
    "resource_publish": "resource_publishes",
    "connect_request": "connect_requests",
    "event_view": "event_views",
    "event_register": "event_registers",
    "event_checkin": "event_checkins",
    "faq_ask": "faq_asks",
    "share": "shares",
}

# Fields summed into company_daily_activity.total_events, in spec order.
COUNTER_FIELDS: tuple[str, ...] = tuple(EVENT_FIELD_MAP.values())


def default_alert(message: str) -> None:
    """Default failure-alert sink: stderr line an operator/log-shipper can pick up."""
    sys.stderr.write(f"[activity_daily][ALERT] {message}\n")
    sys.stderr.flush()


def _day_bounds(stat_date: date) -> tuple[datetime, datetime]:
    start = datetime.combine(stat_date, dtime.min, tzinfo=timezone.utc)
    return start, start + timedelta(days=1)


def _compute_member_rows(
    session: Session, stat_date: date, *, site_id: str, org_id: str
) -> list[dict]:
    """Recompute per-contact aggregates for one UTC day; pure read + accumulate."""
    start, end = _day_bounds(stat_date)
    events = list(
        session.scalars(
            select(TrackEventStub).where(
                TrackEventStub.site_id == site_id,
                TrackEventStub.org_id == org_id,
                TrackEventStub.deleted_at.is_(None),
                TrackEventStub.occurred_at >= start,
                TrackEventStub.occurred_at < end,
            )
        )
    )
    if not events:
        return []

    # Attribution map: anon_id -> contact_id (identity-link ticket contract).
    anon_ids = {ev.anon_id for ev in events if ev.contact_id is None}
    link_by_anon: dict[uuid.UUID, uuid.UUID] = {}
    if anon_ids:
        rows = session.execute(
            select(TrackIdentityLinkStub.anon_id, TrackIdentityLinkStub.contact_id).where(
                TrackIdentityLinkStub.anon_id.in_(anon_ids),
                TrackIdentityLinkStub.deleted_at.is_(None),
            )
        ).all()
        link_by_anon = {r[0]: r[1] for r in rows}

    # contact -> company (S2-CRM stub contract).
    contact_ids = {
        ev.contact_id if ev.contact_id is not None else link_by_anon.get(ev.anon_id)
        for ev in events
    }
    contact_ids.discard(None)
    company_by_contact: dict[uuid.UUID, uuid.UUID] = {}
    if contact_ids:
        rows = session.execute(
            select(CrmContactStub.id, CrmContactStub.company_id).where(
                CrmContactStub.id.in_(contact_ids),
                CrmContactStub.deleted_at.is_(None),
                CrmContactStub.site_id == site_id,
            )
        ).all()
        company_by_contact = {r[0]: r[1] for r in rows}

    by_contact: dict[uuid.UUID, dict] = {}
    for ev in events:
        cid = ev.contact_id if ev.contact_id is not None else link_by_anon.get(ev.anon_id)
        if cid is None:
            continue  # anonymous, never authenticated -> unattributed.
        company_id = company_by_contact.get(cid)
        if company_id is None:
            continue  # contact not in CRM stub scope -> cannot place; skip.
        field = EVENT_FIELD_MAP.get(ev.event_type)
        if field is None:
            continue  # event type outside this ticket's 10 counters.
        row = by_contact.setdefault(
            cid,
            {
                "stat_date": stat_date,
                "site_id": site_id,
                "org_id": org_id,
                "contact_id": cid,
                "company_id": company_id,
                "active": False,
                **{f: 0 for f in COUNTER_FIELDS},
            },
        )
        row[field] += 1
        row["active"] = True
    return [by_contact[c] for c in sorted(by_contact, key=lambda c: str(c))]


def aggregate_day(
    session: Session,
    stat_date: date,
    *,
    site_id: str,
    org_id: str,
    run_id: uuid.UUID | None = None,
    alert: Callable[[str], None] | None = None,
) -> dict:
    """Recompute one (stat_date, site_id, org_id) slice idempotently.

    Acquires the advisory lease first; on contention writes a skipped_locked
    run-log row and returns without touching summaries. On success commits
    member + company rows and a success run-log entry in the same transaction.
    On failure rolls everything back, then writes a failed run-log row in a
    fresh transaction and emits an alert.
    """
    alert = alert or default_alert
    run_id = run_id or uuid.uuid4()
    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()

    got_lock = session.execute(
        text("SELECT pg_try_advisory_lock(:k)"), {"k": config.ADVISORY_LOCK_KEY}
    ).scalar_one()
    if not got_lock:
        finished = datetime.now(timezone.utc)
        session.add(AggregationRunLog(
            id=uuid.uuid4(), run_id=run_id, stat_date=stat_date,
            site_id=site_id, org_id=org_id, status="skipped_locked",
            member_rows_written=0, company_rows_written=0,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error_message=None, started_at=started, finished_at=finished,
            created_by="aggregation-task",
        ))
        session.commit()
        return {
            "run_id": str(run_id), "stat_date": stat_date.isoformat(),
            "status": "skipped_locked", "member_rows": 0, "company_rows": 0,
            "duration_ms": int((time.perf_counter() - t0) * 1000),
        }

    try:
        member_rows = _compute_member_rows(session, stat_date, site_id=site_id, org_id=org_id)

        # Delete-then-write in this same transaction (idempotent re-run).
        member_ids_subq = select(MemberDailyActivity.id).where(
            MemberDailyActivity.stat_date == stat_date,
            MemberDailyActivity.site_id == site_id,
            MemberDailyActivity.org_id == org_id,
        )
        session.execute(
            CompanyDailyActivity.__table__.delete().where(
                CompanyDailyActivity.stat_date == stat_date,
                CompanyDailyActivity.site_id == site_id,
                CompanyDailyActivity.org_id == org_id,
            )
        )
        session.execute(
            MemberDailyActivity.__table__.delete().where(
                MemberDailyActivity.id.in_(member_ids_subq)
            )
        )

        for row in member_rows:
            session.add(MemberDailyActivity(id=uuid.uuid4(), created_by="aggregation-task", **row))

        # company_daily_activity aggregated from that company's contacts:
        # active_contacts = number of active contacts on the day.
        by_company: dict[uuid.UUID, dict] = {}
        for row in member_rows:
            comp = by_company.setdefault(
                row["company_id"],
                {"active_contacts": 0, "member_rows": 0, "total_events": 0},
            )
            comp["member_rows"] += 1
            if row["active"]:
                comp["active_contacts"] += 1
            comp["total_events"] += sum(row[f] for f in COUNTER_FIELDS)
        for company_id in sorted(by_company, key=lambda c: str(c)):
            comp = by_company[company_id]
            session.add(CompanyDailyActivity(
                id=uuid.uuid4(), stat_date=stat_date, site_id=site_id, org_id=org_id,
                company_id=company_id, active_contacts=comp["active_contacts"],
                member_rows=comp["member_rows"], total_events=comp["total_events"],
                created_by="aggregation-task",
            ))

        finished = datetime.now(timezone.utc)
        duration_ms = int((time.perf_counter() - t0) * 1000)
        session.add(AggregationRunLog(
            id=uuid.uuid4(), run_id=run_id, stat_date=stat_date,
            site_id=site_id, org_id=org_id, status="success",
            member_rows_written=len(member_rows),
            company_rows_written=len(by_company),
            duration_ms=duration_ms, error_message=None,
            started_at=started, finished_at=finished,
            created_by="aggregation-task",
        ))
        session.commit()
        return {
            "run_id": str(run_id), "stat_date": stat_date.isoformat(),
            "status": "success", "member_rows": len(member_rows),
            "company_rows": len(by_company), "duration_ms": duration_ms,
        }
    except Exception as exc:  # noqa: BLE001 - alert + run-log must see the raw error.
        session.rollback()
        finished = datetime.now(timezone.utc)
        duration_ms = int((time.perf_counter() - t0) * 1000)
        msg = f"{type(exc).__name__}: {exc}"[:1000]
        try:
            session.add(AggregationRunLog(
                id=uuid.uuid4(), run_id=run_id, stat_date=stat_date,
                site_id=site_id, org_id=org_id, status="failed",
                member_rows_written=0, company_rows_written=0,
                duration_ms=duration_ms, error_message=msg,
                started_at=started, finished_at=finished,
                created_by="aggregation-task",
            ))
            session.commit()
        except Exception:  # noqa: BLE001 - DB may be down; alert still fires.
            session.rollback()
        alert(f"aggregate_day {stat_date} site={site_id} failed after {duration_ms}ms: {msg}")
        raise
    finally:
        # Session-scoped advisory lock: explicitly unlock on every exit path so
        # a long-lived worker process does not hold the lease across days.
        # Best-effort: if the session is broken (after the rollback path above)
        # the lock is still released by PG when the connection closes.
        try:
            session.execute(
                text("SELECT pg_advisory_unlock(:k)"), {"k": config.ADVISORY_LOCK_KEY}
            )
            session.commit()
        except Exception:  # noqa: BLE001 - session may be broken after rollback.
            session.rollback()


def aggregate_range(
    session: Session,
    start: date,
    end_inclusive: date,
    *,
    site_id: str,
    org_id: str,
    alert: Callable[[str], None] | None = None,
) -> list[dict]:
    """Backfill [start, end_inclusive], one idempotent aggregate_day per date."""
    if end_inclusive < start:
        raise ValueError(f"backfill range inverted: {start} > {end_inclusive}")
    logs: list[dict] = []
    cur = start
    run_id = uuid.uuid4()
    while cur <= end_inclusive:
        logs.append(aggregate_day(
            session, cur, site_id=site_id, org_id=org_id, run_id=run_id, alert=alert,
        ))
        cur += timedelta(days=1)
    return logs
