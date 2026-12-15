#!/usr/bin/env python3
"""Shared ISO-8601 timestamp parsing.

One parser for core and transport: GitHub timestamps arrive as
ISO strings with a Z suffix; parse them to aware UTC datetimes,
or None when the text is missing or unparseable.
Python 3 standard library only."""

from datetime import datetime, timezone


def parse_ts(text):
    """Parse an ISO timestamp to aware UTC, or None."""
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
    except ValueError:
        return None
