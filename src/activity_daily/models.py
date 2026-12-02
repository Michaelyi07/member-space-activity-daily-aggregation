"""ORM models (SQLAlchemy 2 typed style).

Platform-wide business-table columns (verbatim from the ticket convention):
id (UUID), org_id, site_id, created_at, created_by, updated_at, deleted_at
(soft delete). Both summary tables carry all eight.

member_daily_activity spec fields (verbatim from the ticket):
    stat_date, site_id, contact_id, company_id, active, launch_count,
    page_views, resource_views, resource_publishes, connect_requests,
    event_views, event_registers, event_checkins, faq_asks, shares

company_daily_activity aggregates from that company's contacts; active_contacts
is the number of that company's contacts with active=true on the stat_date.
"""
import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, new_uuid


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=new_uuid)


class OrgSiteMixin:
    org_id: Mapped[str] = mapped_column(String(64), nullable=False, default="org-demo-0000")
    site_id: Mapped[str] = mapped_column(String(64), nullable=False, default="site-demo-0000")


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TrackEventStub(TimestampMixin, OrgSiteMixin, Base):
    """Dependency stub: raw event rows sourced from the tracking ingest ticket.

    Per the ticket, integration points are stubbed pending the real schema;
    README documents the bound fields. contact_id IS NULL means a pre-auth
    (anonymous) event; attribution to a contact happens via track_identity_link.
    Reading is append-only; the raw row is never rewritten.
    """

    __tablename__ = "track_event"
    __table_args__ = (
        Index("ix_track_event_site_ts", "site_id", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    anon_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class TrackIdentityLinkStub(TimestampMixin, OrgSiteMixin, Base):
    """Dependency stub: one anon_id links to at most one contact.

    Written by the authentication ticket when a visitor first signs in after
    anonymous browsing. UNIQUE(anon_id) enforces single attribution.
    """

    __tablename__ = "track_identity_link"
    __table_args__ = (
        UniqueConstraint("anon_id", name="uq_track_identity_link_anon_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    anon_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="auth")


class CrmContactStub(TimestampMixin, OrgSiteMixin, Base):
    """Dependency stub for S2-CRM core objects.

    Only the fields the aggregation needs are modelled: contact_id -> company_id
    mapping. Real CRM columns land with the S2-CRM ticket; README lists the
    integration contract.
    """

    __tablename__ = "crm_contact"

    id: Mapped[uuid.UUID] = _uuid_pk()
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="fictional-contact")


class MemberDailyActivity(TimestampMixin, OrgSiteMixin, Base):
    """One row per (stat_date, site_id, contact_id). Fifteen spec fields.

    active = had any counted event on the stat_date (including pre-auth events
    later attributed via track_identity_link). All ten event-type counts are
    plain counters; a day with zero events writes no row.
    """

    __tablename__ = "member_daily_activity"
    __table_args__ = (
        UniqueConstraint("stat_date", "site_id", "contact_id", name="uq_mda_date_site_contact"),
        Index("ix_mda_stat_date_site", "stat_date", "site_id"),
        Index("ix_mda_company", "company_id", "stat_date"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    # spec fields ----------------------------------------------------------
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    active: Mapped[bool] = mapped_column(nullable=False, default=False)
    launch_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resource_views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resource_publishes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    connect_requests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    event_views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    event_registers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    event_checkins: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    faq_asks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    shares: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class CompanyDailyActivity(TimestampMixin, OrgSiteMixin, Base):
    """One row per (stat_date, site_id, company_id).

    Aggregated from member_daily_activity rows of the company's contacts.
    active_contacts = count of those contacts whose active flag is true that
    day; company_event_count = sum of all member event counters that day.
    """

    __tablename__ = "company_daily_activity"
    __table_args__ = (
        UniqueConstraint("stat_date", "site_id", "company_id", name="uq_cda_date_site_company"),
        Index("ix_cda_stat_date_site", "stat_date", "site_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    company_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    active_contacts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    member_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AggregationRunLog(TimestampMixin, OrgSiteMixin, Base):
    """One row per run (daily job, re-run, or individual backfill day).

    status is one of: success | failed | skipped_locked. Lock contention that
    causes us to skip writes 'skipped_locked' so operators can see the lease
    held. duration_ms is wall time of the aggregate_day() call for that row.
    """

    __tablename__ = "aggregation_run_log"
    __table_args__ = (
        Index("ix_run_log_started_at", "started_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    member_rows_written: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    company_rows_written: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duration_ms: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
