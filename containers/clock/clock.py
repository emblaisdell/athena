"""Clock container: current UTC time for Marv's Ontolog time algebra.

Exposes `CurrentTime` as an ACE calculation so that the Ontolog rewrite
`(CurrentTime) ~> (UTC <bytes>)` resolves to the real wall-clock time. The
returned string is a timezone-naive UTC timestamp (ISO-8601, seconds), which
Marv's time evaluator parses when computing trigger times.
"""

from datetime import datetime, timezone

from ace_py import calculation, run


@calculation
def currentTime() -> str:
    """Current UTC time as a timezone-naive ISO-8601 second-resolution string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


if __name__ == "__main__":
    run()
