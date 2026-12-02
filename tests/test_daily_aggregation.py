"""Acceptance-criteria tests, one per AC from the ticket, on real PostgreSQL.

AC1: the aggregated results of 1,000 fictional events match the manual
     calculations.
AC2: re-running twice on the same date produces identical results.
AC3: anonymous events before authentication are attributed to the
     corresponding contact (via track_identity_link).
AC4: the backfill command processes 7 consecutive days and outputs the row
     count for each day.

Manual counts live in tests/conftest.py:_build_plan (deterministic fictional
data, no real information); the assertions here read the DB after running the
real aggregate_day()/aggregate_range() path -- nothing is mocked or stubbed in
the aggregation itself.
"""
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone

from sqlalchemy import func, select

from activity_daily import aggregate
from activity_daily.models import (
    AggregationRunLog,
    CompanyDailyActivity,
    MemberDailyActivity,
    TrackEventStub,
)
from tests.conftest import FIELD_BY_EVENT, ORG, SITE, ac_fixture  # noqa: F401


def _member_rows(session, stat_date):
    return list(session.scalars(
        select(MemberDailyActivity).where(
            MemberDailyActivity.stat_date == stat_date,
            MemberDailyActivity.site_id == SITE,
        )
    ))


def _snapshot(session, stat_date):
    """Content snapshot used for AC2: multisets of written rows (member + company)."""
    def member_key(row):
        return (
            str(row.contact_id), str(row.company_id), tuple(
                getattr(row, f) for f in sorted(FIELD_BY_EVENT.values())
            ), row.active,
        )
    member = sorted(member_key(r) for r in _member_rows(session, stat_date))
    company = sorted(
        (str(r.company_id), r.active_contacts, r.member_rows, r.total_events)
        for r in session.scalars(
            select(CompanyDailyActivity).where(
                CompanyDailyActivity.stat_date == stat_date,
                CompanyDailyActivity.site_id == SITE,
            )
        )
    )
    return {"member": member, "company": company}


class TestAC1CountsMatchHandComputed:
    def test_1000_events_match_manual_calculation(self, session, ac_fixture):
        plan = ac_fixture
        target = plan["target"]

        result = aggregate.aggregate_day(session, target, site_id=SITE, org_id=ORG)
        assert result["status"] == "success"
        assert session.execute(
            select(func.count()).select_from(TrackEventStub)
        ).scalar_one() == 1000

        rows = _member_rows(session, target)
        expected = plan["expected_member"]
        # Same set of contacts active.
        assert {r.contact_id for r in rows} == set(expected)
        # Per-contact counters equal the hand-computed values, field by field.
        by_cid = {r.contact_id: r for r in rows}
        for cid, exp in expected.items():
            got = by_cid[cid]
            for field in FIELD_BY_EVENT.values():
                assert getattr(got, field) == exp[field], (
                    f"{cid} {field}: got {getattr(got, field)} want {exp[field]}"
                )
            assert got.active is exp["active"]
            assert got.company_id == plan["contact_company"][cid]

        # company_daily_activity aggregated from that company's contacts.
        companies = list(session.scalars(
            select(CompanyDailyActivity).where(
                CompanyDailyActivity.stat_date == target,
                CompanyDailyActivity.site_id == SITE,
            )
        ))
        by_comp = {c.company_id: c for c in companies}
        for comp_id in plan["companies"].values():
            members = [r for r in rows if r.company_id == comp_id]
            if not members:
                continue
            assert by_comp[comp_id].active_contacts == sum(1 for m in members if m.active)
            assert by_comp[comp_id].member_rows == len(members)
            assert by_comp[comp_id].total_events == sum(
                sum(getattr(m, f) for f in FIELD_BY_EVENT.values()) for m in members
            )

        # Run-log records duration and row counts for the run.
        log = session.scalars(
            select(AggregationRunLog).where(AggregationRunLog.stat_date == target)
        ).one()
        assert log.status == "success"
        assert log.member_rows_written == len(rows)
        assert log.duration_ms >= 0
        assert log.started_at <= log.finished_at


class TestAC2RerunIdempotent:
    def test_double_run_produces_identical_results(self, session, ac_fixture):
        target = ac_fixture["target"]
        first = aggregate.aggregate_day(session, target, site_id=SITE, org_id=ORG)
        snap1 = _snapshot(session, target)
        count1 = session.execute(
            select(func.count()).select_from(MemberDailyActivity)
        ).scalar_one()

        second = aggregate.aggregate_day(session, target, site_id=SITE, org_id=ORG)
        snap2 = _snapshot(session, target)
        count2 = session.execute(
            select(func.count()).select_from(MemberDailyActivity)
        ).scalar_one()

        assert first["status"] == "success" and second["status"] == "success"
        assert snap1 == snap2
        assert count1 == count2


class TestAC3AnonymousAttributedViaLink:
    def test_preauth_events_attributed_to_contact(self, session, ac_fixture):
        plan = ac_fixture
        target = plan["target"]
        aggregate.aggregate_day(session, target, site_id=SITE, org_id=ORG)

        # Hand-compute the anonymous events that must land on a linked contact.
        expected_attributed: dict[uuid.UUID, dict] = {}
        for ev in plan["events"]:
            if ev["contact_id"] is not None:
                continue
            cid = plan["link_target"].get(ev["anon_id"])
            if cid is None:
                continue  # delta: must NOT be attributed anywhere.
            row = expected_attributed.setdefault(
                cid, {f: 0 for f in FIELD_BY_EVENT.values()}
            )
            row[FIELD_BY_EVENT[ev["event_type"]]] += 1

        assert expected_attributed, "fixture must contain linkable anon events"
        by_cid = {r.contact_id: r for r in _member_rows(session, target)}
        for cid, anon_counts in expected_attributed.items():
            # Each linked anon's counts are part of that contact's totals; the
            # total must be >= the anon-only contribution and every anonymous
            # contribution must be reflected (not dropped).
            for field, n in anon_counts.items():
                assert getattr(by_cid[cid], field) >= n

        # Attribution is read-side only: the raw events keep contact_id NULL.
        raw_anon = session.execute(
            select(func.count()).select_from(TrackEventStub).where(
                TrackEventStub.contact_id.is_(None)
            )
        ).scalar_one()
        assert raw_anon == 120

        # The unlinked anon (delta) contributes no member rows.
        delta = plan["anons"]["delta-unlinked"]
        delta_events = [ev for ev in plan["events"] if ev["anon_id"] == delta]
        assert delta_events, "fixture must contain unlinked anon events"
        total_all = sum(
            sum(getattr(r, f) for f in FIELD_BY_EVENT.values())
            for r in _member_rows(session, target)
        )
        assert total_all == 1000 - len(delta_events)


class TestAC4BackfillSevenDays:
    def test_backfill_range_outputs_row_count_per_day(self, session, ac_fixture, capsys):
        """7 consecutive days through aggregate_range; row counts per day.

        The fixture loads events only on 2026-11-20, so the neighbouring days
        aggregate to zero rows -- which also exercises the "zero events writes
        no rows" branch. One non-empty day + six empty days still proves the
        range loop and per-day reporting.
        """
        # Add a small deterministic event to two more days so the range has
        # non-uniform content.
        plan = ac_fixture
        base_contacts = list(plan["contacts"].values())[:2]
        for offset, cid in ((3, base_contacts[0]), (5, base_contacts[1])):
            d = plan["target"] + timedelta(days=offset)
            session.add(TrackEventStub(
                id=uuid.uuid4(), event_type="share", anon_id=uuid.uuid4(),
                contact_id=cid,
                occurred_at=datetime.combine(d, dtime(8, 0), tzinfo=timezone.utc),
                org_id=ORG, site_id=SITE, created_by="fixture",
            ))
        session.commit()

        start = plan["target"]
        end = plan["target"] + timedelta(days=6)
        logs = aggregate.aggregate_range(session, start, end, site_id=SITE, org_id=ORG)

        assert len(logs) == 7
        assert [l["stat_date"] for l in logs] == [
            (start + timedelta(days=i)).isoformat() for i in range(7)
        ]
        assert all(l["status"] == "success" for l in logs)
        # Day 0 has the 880 attributed + 90 linked-anon = 970 events over 20
        # contacts; days 3 and 5 each have 1 extra share event on one contact.
        assert logs[0]["member_rows"] == 20
        assert logs[3]["member_rows"] == 1
        assert logs[5]["member_rows"] == 1
        assert logs[1]["member_rows"] == 0 and logs[2]["member_rows"] == 0
        assert logs[4]["member_rows"] == 0 and logs[6]["member_rows"] == 0

        # Each day wrote its own run-log row, so row counts/day are on record.
        logged_dates = session.scalars(
            select(AggregationRunLog.stat_date).where(
                AggregationRunLog.status == "success"
            ).order_by(AggregationRunLog.stat_date)
        ).all()
        assert start in logged_dates and end in logged_dates


def test_lease_contention_skips_without_writing(session, ac_fixture):
    """A second run while the advisory lock is held must skip cleanly."""
    from sqlalchemy import text as sql_text
    from activity_daily import config

    # Hold the lease from a separate connection to simulate a live worker.
    with session.get_bind().connect() as other:
        got = other.execute(
            sql_text("SELECT pg_try_advisory_lock(:k)"), {"k": config.ADVISORY_LOCK_KEY}
        ).scalar_one()
        assert got is True
        result = aggregate.aggregate_day(
            session, ac_fixture["target"], site_id=SITE, org_id=ORG
        )
        other.execute(
            sql_text("SELECT pg_advisory_unlock(:k)"), {"k": config.ADVISORY_LOCK_KEY}
        )
        other.commit()

    assert result["status"] == "skipped_locked"
    assert result["member_rows"] == 0
    # The skipped run wrote no summary rows but did record a run-log entry.
    assert session.execute(
        select(func.count()).select_from(MemberDailyActivity)
    ).scalar_one() == 0
    assert session.scalars(
        select(AggregationRunLog.status)
    ).all() == ["skipped_locked"]


def test_failure_rolls_back_and_alerts(session, ac_fixture, monkeypatch):
    """A mid-run failure must leave prior results intact and fire the alert."""
    target = ac_fixture["target"]
    first = aggregate.aggregate_day(session, target, site_id=SITE, org_id=ORG)
    assert first["status"] == "success"
    snap_before = _snapshot(session, target)

    alerts: list[str] = []
    monkeypatch.setattr(aggregate, "default_alert", lambda m: alerts.append(m))

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic failure for AC/lease test")

    monkeypatch.setattr(aggregate, "_compute_member_rows", boom)
    try:
        aggregate.aggregate_day(session, target, site_id=SITE, org_id=ORG)
        raise AssertionError("expected the synthetic failure to propagate")
    except RuntimeError:
        pass

    assert alerts and "synthetic failure" in alerts[0]
    # Prior rows intact; run-log has one success + one failed entry.
    assert _snapshot(session, target) == snap_before
    statuses = session.scalars(
        select(AggregationRunLog.status).order_by(AggregationRunLog.started_at)
    ).all()
    assert statuses == ["success", "failed"]
