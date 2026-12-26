"""Container startup DB wait: bounded timeout with retries so Neon can wake."""

from __future__ import annotations

import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import StartupDatabaseError, wait_for_database_ready


def main() -> int:
    configure_logging(get_settings().log_level)
    try:
        wait_for_database_ready()
    except StartupDatabaseError as exc:
        print(f"Database startup check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
