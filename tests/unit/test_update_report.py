"""Tests for the gx update log format and strategy rule."""

from __future__ import annotations

from datetime import datetime

import pytest

from gx.lib.sync import Strategy
from gx.lib.update import update_strategy
from gx.lib.update_report import format_log_line, join_log_details

TIMESTAMP = datetime(2026, 12, 6, 8, 0, 1)  # noqa: DTZ001


@pytest.mark.parametrize(
    ("status", "path", "detail", "expected"),
    [
        pytest.param(
            "updated",
            "~/repos/gx",
            "fast-forward 3 commits",
            "2026-12-06T08:00:01 updated     ~/repos/gx  fast-forward 3 commits",
            id="with-detail",
        ),
        pytest.param(
            "up-to-date",
            "~/repos/nclutils",
            "",
            "2026-12-06T08:00:01 up-to-date  ~/repos/nclutils",
            id="without-detail",
        ),
        pytest.param(
            "summary",
            "1 updated, 1 up-to-date, 1 skipped, 1 failed",
            "",
            "2026-12-06T08:00:01 summary     1 updated, 1 up-to-date, 1 skipped, 1 failed",
            id="summary",
        ),
    ],
)
def test_format_log_line(status: str, path: str, detail: str, expected: str) -> None:
    """Verify log lines match the documented format for grep and log tools."""
    assert format_log_line(timestamp=TIMESTAMP, status=status, path=path, detail=detail) == expected


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        pytest.param(
            ("First detail", "Second detail. Run 'gx x' here"),
            "first detail; second detail. Run 'gx x' here",
            id="lowercases-each-detail",
        ),
        pytest.param(("HEAD is odd",), "HEAD is odd", id="keeps-leading-acronym"),
        pytest.param((), "", id="no-details"),
    ],
)
def test_join_log_details(details: tuple[str, ...], expected: str) -> None:
    """Verify joined details read as one lowercase phrase, keeping acronyms and commands."""
    assert join_log_details(details) == expected


@pytest.mark.parametrize(
    ("config_strategy", "expected"),
    [
        ("rebase", Strategy.REBASE),
        ("ask", Strategy.REBASE),
        ("merge", Strategy.MERGE),
        ("ff-only", Strategy.FF_ONLY),
    ],
)
def test_update_strategy(config_strategy: str, expected: Strategy) -> None:
    """Verify gx update never prompts: ask falls back to rebase."""
    assert update_strategy(config_strategy) is expected
