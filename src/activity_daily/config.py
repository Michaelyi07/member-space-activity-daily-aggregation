"""Configuration - env-only (platform convention: no secrets in code)."""
import os


def database_url() -> str:
    url = os.environ.get("ACTIVITY_DAILY_DATABASE_URL")
    if not url:
        raise RuntimeError(
            "ACTIVITY_DAILY_DATABASE_URL is not set "
            "(example: postgresql+psycopg://<user>:<password>@<db-host>:5432/activity_daily)"
        )
    return url


# Default org/site context for the S2-CRM stub stage. Real org/site scoping
# arrives with the multi-tenant authz ticket; until then the job accepts and
# persists org/site as-is from the caller (documented stub limitation).
DEFAULT_ORG_ID = os.environ.get("ACTIVITY_DAILY_DEFAULT_ORG_ID", "org-demo-0000")
DEFAULT_SITE_ID = os.environ.get("ACTIVITY_DAILY_DEFAULT_SITE_ID", "site-demo-0000")

# Advisory lock key: a stable 64-bit signed integer derived from the job name.
# Two worker processes contending for this key will not both run.
ADVISORY_LOCK_KEY = int(os.environ.get("ACTIVITY_DAILY_LOCK_KEY", "80422633"))
