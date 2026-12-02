"""Backfill CLI: python -m activity_daily.cli backfill --start 2026-11-01 --end 2026-11-07

Also runnable as ``backfill`` after ``pip install`` (see pyproject scripts).
Prints one line per processed day with row counts so operators can verify the
range; the same lines land in verification records.
"""
from __future__ import annotations

import argparse
import sys
import uuid
from datetime import date, datetime, timezone

from . import aggregate, config, db


def _parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"bad date {value!r}, want YYYY-MM-DD") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="activity-daily-backfill")
    parser.add_argument("--start", type=_parse_date, required=True, help="first stat_date (UTC, inclusive)")
    parser.add_argument("--end", type=_parse_date, required=True, help="last stat_date (UTC, inclusive)")
    parser.add_argument("--site-id", default=config.DEFAULT_SITE_ID)
    parser.add_argument("--org-id", default=config.DEFAULT_ORG_ID)
    args = parser.parse_args(argv)

    if args.end < args.start:
        parser.error(f"backfill range inverted: {args.start} > {args.end}")

    engine = db.make_engine()
    with db.make_session_factory(engine)() as session:
        logs = aggregate.aggregate_range(
            session, args.start, args.end, site_id=args.site_id, org_id=args.org_id,
        )
    for entry in logs:
        print(
            f"{entry['stat_date']} status={entry['status']} "
            f"member_rows={entry['member_rows']} company_rows={entry['company_rows']} "
            f"duration_ms={entry['duration_ms']}"
        )
    ok = all(e["status"] == "success" for e in logs)
    print(f"backfill complete: {len(logs)} day(s), all_success={ok}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
