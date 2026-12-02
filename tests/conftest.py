"""Test fixtures: real PostgreSQL 16 (alembic migrations only, no create_all).

The event/counter fixture set for the 1000-event AC1/AC3 suite is built
deterministically (fictional UUIDs derived from a seed) and hand-computed in
the test that consumes it, so the aggregation is compared against an
independent count, not against itself.
"""
import os
import sys
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

TEST_DB = "activity_daily_test"


def _test_db_url() -> str:
    base = os.environ.get("ACTIVITY_DAILY_TEST_BASE_URL")
    if not base:
        raise RuntimeError(
            "ACTIVITY_DAILY_TEST_BASE_URL is not set "
            "(example: postgresql+psycopg://<user>@<db-host>:5432/postgres)"
        )
    from sqlalchemy.engine.url import make_url
    return make_url(base).set(database=TEST_DB).render_as_string(hide_password=False)


def _ensure_database() -> None:
    from sqlalchemy.engine.url import make_url
    base = make_url(os.environ["ACTIVITY_DAILY_TEST_BASE_URL"])
    admin = create_engine(base.render_as_string(hide_password=False), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": TEST_DB}
        ).first()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    admin.dispose()


def _run_migrations() -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def migrated_database():
    if "ACTIVITY_DAILY_DATABASE_URL" not in os.environ:
        os.environ["ACTIVITY_DAILY_DATABASE_URL"] = _test_db_url()
    _ensure_database()
    admin = create_engine(
        os.environ["ACTIVITY_DAILY_DATABASE_URL"], isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    admin.dispose()
    _run_migrations()
    yield


@pytest.fixture()
def engine(migrated_database):
    eng = create_engine(os.environ["ACTIVITY_DAILY_DATABASE_URL"])
    yield eng
    eng.dispose()


@pytest.fixture()
def clean_tables(engine):
    with engine.begin() as conn:
        conn.execute(text(
            "TRUNCATE track_event, track_identity_link, crm_contact, "
            "member_daily_activity, company_daily_activity, aggregation_run_log CASCADE"
        ))
    yield engine


@pytest.fixture()
def session(clean_tables):
    from sqlalchemy.orm import Session
    with Session(clean_tables) as s:
        yield s


# ---------------------------------------------------------------------------
# Deterministic fictional fixture data (no real persons/companies).
# ---------------------------------------------------------------------------

SITE = "site-demo-0000"
ORG = "org-demo-0000"


def _stable_uuid(label: str) -> uuid.UUID:
    """Fictional UUID derived from a label; stable across runs."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"//fiction/{label}")


# Ten spec event types, verbatim strings used by the aggregator.
EVENT_TYPES = [
    "launch", "page_view", "resource_view", "resource_publish",
    "connect_request", "event_view", "event_register", "event_checkin",
    "faq_ask", "share",
]

FIELD_BY_EVENT = {
    "launch": "launch_count", "page_view": "page_views",
    "resource_view": "resource_views", "resource_publish": "resource_publishes",
    "connect_request": "connect_requests", "event_view": "event_views",
    "event_register": "event_registers", "event_checkin": "event_checkins",
    "faq_ask": "faq_asks", "share": "shares",
}


def _build_plan() -> dict:
    """Deterministic event plan for AC1: 4 companies x 5 contacts, 1000 events.

    Of the 1000 events, 120 are anonymous pre-auth events split across four
    anon_ids that later link to specific contacts; 880 are post-auth events
    carrying contact_id directly. All event ids/times are derived from a
    fixed fictional seed, so the expected per-contact counts can be hand-
    computed here and asserted against the aggregator output.
    """
    target = date(2026, 11, 20)
    companies = {i: _stable_uuid(f"company-{i}") for i in range(4)}
    contacts: dict[tuple[int, int], uuid.UUID] = {}
    contact_company: dict[uuid.UUID, uuid.UUID] = {}
    for ci in range(4):
        for kj in range(5):
            cid = _stable_uuid(f"contact-{ci}-{kj}")
            contacts[(ci, kj)] = cid
            contact_company[cid] = companies[ci]

    # anon_ids: four fictional pre-auth identities; three will link, one will
    # not (covers the unattributed-anon edge without inventing extra rows).
    anons = {
        "alpha": _stable_uuid("anon-alpha"),
        "beta": _stable_uuid("anon-beta"),
        "gamma": _stable_uuid("anon-gamma"),
        "delta-unlinked": _stable_uuid("anon-delta"),
    }
    link_target = {
        anons["alpha"]: contacts[(0, 0)],
        anons["beta"]: contacts[(1, 1)],
        anons["gamma"]: contacts[(2, 2)],
        # delta intentionally has no link -> its events must stay unattributed.
    }

    plan_events: list[dict] = []
    day_start = datetime.combine(target, dtime.min, tzinfo=timezone.utc)
    # 880 authenticated events: contact cycles through all 20; event type
    # cycles through the 10 spec types; spread minutes evenly across the day
    # so every event lands inside the target window.
    for i in range(880):
        ci, kj = (i // 5) % 4, i % 5
        cid = contacts[(ci, kj)]
        et = EVENT_TYPES[i % len(EVENT_TYPES)]
        ts = day_start + timedelta(minutes=i % (24 * 60 - 1))
        plan_events.append({
            "event_type": et, "anon_id": _stable_uuid(f"unused-{i}"),
            "contact_id": cid, "occurred_at": ts,
        })
    # 120 anonymous events: 30 per anon_id; types cycle the same way.
    for j in range(120):
        which = list(anons.keys())[j % 4]
        aid = anons[which]
        et = EVENT_TYPES[(j // 4) % len(EVENT_TYPES)]
        ts = day_start + timedelta(minutes=(j * 11) % (24 * 60 - 1))
        plan_events.append({
            "event_type": et, "anon_id": aid, "contact_id": None,
            "occurred_at": ts,
        })

    assert len(plan_events) == 1000

    # Manual expected counts, computed the same way the AC says: per contact,
    # count events whose effective contact is that contact (direct or via
    # link) and whose event_type maps to a spec counter.
    expected: dict[uuid.UUID, dict] = {}
    for ev in plan_events:
        cid = ev["contact_id"] if ev["contact_id"] is not None else link_target.get(ev["anon_id"])
        if cid is None:
            continue  # unattributed anon: contributes nowhere.
        row = expected.setdefault(cid, {f: 0 for f in FIELD_BY_EVENT.values()} | {"active": False})
        row[FIELD_BY_EVENT[ev["event_type"]]] += 1
        row["active"] = True

    return {
        "target": target,
        "companies": companies,
        "contacts": contacts,
        "contact_company": contact_company,
        "anons": anons,
        "link_target": link_target,
        "events": plan_events,
        "expected_member": expected,
    }


@pytest.fixture()
def ac_fixture(session):
    """Load the plan into the stub tables and hand back the expectations."""
    from activity_daily.models import CrmContactStub, TrackEventStub, TrackIdentityLinkStub

    plan = _build_plan()
    for (ci, kj), cid in plan["contacts"].items():
        session.add(CrmContactStub(
            id=cid, company_id=plan["contact_company"][cid],
            display_name=f"fiction-contact-{ci}-{kj}",
            org_id=ORG, site_id=SITE, created_by="fixture",
        ))
    for anon, cid in plan["link_target"].items():
        session.add(TrackIdentityLinkStub(
            id=uuid.uuid4(), anon_id=anon, contact_id=cid, source="auth",
            linked_at=datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc),
            org_id=ORG, site_id=SITE, created_by="fixture",
        ))
    for ev in plan["events"]:
        session.add(TrackEventStub(
            id=uuid.uuid4(), event_type=ev["event_type"], anon_id=ev["anon_id"],
            contact_id=ev["contact_id"], occurred_at=ev["occurred_at"],
            org_id=ORG, site_id=SITE, created_by="fixture",
        ))
    session.commit()
    return plan
