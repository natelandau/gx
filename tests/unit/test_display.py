"""Tests for gx.lib.display shared rendering helpers."""

from __future__ import annotations

import time

import pytest
from rich.console import Console, RenderableType
from rich.text import Text

from gx.lib.branch import BranchRow
from gx.lib.display import format_age, kv_grid, render_branch_panel, render_working_tree_panel

_TWO_HOURS_AGO = int(time.time()) - 2 * 3600


def _branch_row(
    branch: str = "feat/test",
    target: str = "main",
    ahead_target: int = 0,
    behind_target: int = 0,
    ahead_remote: int | None = None,
    behind_remote: int | None = None,
    staged: int = 0,
    modified: int = 0,
    unmerged: int = 0,
    untracked: int = 0,
    stashes: int = 0,
    is_current: bool = False,  # noqa: FBT002
    is_worktree: bool = False,  # noqa: FBT002
    tracking_ref: str | None = None,
    upstream_gone: bool = False,  # noqa: FBT002
    is_merged: bool = False,  # noqa: FBT002
    last_commit_time: int | None = _TWO_HOURS_AGO,
) -> BranchRow:
    """Build a BranchRow for testing."""
    return BranchRow(
        branch=branch,
        target=target,
        ahead_target=ahead_target,
        behind_target=behind_target,
        ahead_remote=ahead_remote,
        behind_remote=behind_remote,
        staged=staged,
        modified=modified,
        unmerged=unmerged,
        untracked=untracked,
        stashes=stashes,
        is_current=is_current,
        is_worktree=is_worktree,
        tracking_ref=tracking_ref,
        upstream_gone=upstream_gone,
        is_merged=is_merged,
        last_commit_time=last_commit_time,
    )


def _to_text(renderable: RenderableType, width: int = 120) -> str:
    """Render a Rich renderable to plain text at the given terminal width."""
    console = Console(width=width, record=True, no_color=True, highlight=False)
    console.print(renderable)
    return console.export_text()


def _render(rows: list[BranchRow], width: int = 120) -> str:
    """Render the branch panel to plain text at the given terminal width."""
    panel = render_branch_panel(rows)
    assert panel is not None
    return _to_text(panel, width=width)


def _branch_line(output: str, branch: str) -> str:
    """Return the panel line for one branch, without the border and marker."""
    line = next(line for line in output.splitlines() if branch in line)
    return line.strip("│ *")


class TestFormatAge:
    """Tests for format_age."""

    @pytest.mark.parametrize(
        ("elapsed", "expected"),
        [
            (-30, "0s ago"),
            (45, "45s ago"),
            (90, "1m ago"),
            (3 * 3600, "3h ago"),
            (5 * 86400, "5d ago"),
            (75 * 86400, "2mo ago"),
            (800 * 86400, "2y ago"),
        ],
    )
    def test_picks_the_coarsest_unit(self, elapsed, expected):
        """Verify the age uses the largest unit that fits and clamps future times to now."""
        now = 1_800_000_000
        assert format_age(now - elapsed, now=now) == expected


class TestKvGrid:
    """Tests for kv_grid key-value grid builder."""

    def test_builds_grid_with_string_values(self):
        """Verify a grid is returned and contains the expected rows."""
        from rich.table import Table

        rows = [("Name", "Alice"), ("Branch", "main")]
        grid = kv_grid(rows)
        assert isinstance(grid, Table)
        assert grid.row_count == 2

    def test_builds_grid_with_text_values(self):
        """Verify Text objects are accepted as values."""
        from rich.table import Table

        value = Text("styled value", style="bold")
        rows = [("Label", value)]
        grid = kv_grid(rows)
        assert isinstance(grid, Table)
        assert grid.row_count == 1

    def test_string_values_render_literally(self):
        """Verify bracketed strings are shown as written, not parsed as Rich markup."""
        from rich.console import Console

        console = Console(width=120, record=True)
        console.print(kv_grid([("Description", "Use [/path] or [bold]x")]))
        assert "Use [/path] or [bold]x" in console.export_text()

    def test_empty_rows(self):
        """Verify an empty grid is returned for no input rows."""
        from rich.table import Table

        grid = kv_grid([])
        assert isinstance(grid, Table)
        assert grid.row_count == 0

    def test_mixed_string_and_text_values(self):
        """Verify a mix of str and Text values is accepted."""
        from rich.table import Table

        rows = [("Key1", "plain"), ("Key2", Text("rich"))]
        grid = kv_grid(rows)
        assert isinstance(grid, Table)
        assert grid.row_count == 2


class TestRenderBranchPanel:
    """Tests for render_branch_panel."""

    def test_returns_none_for_empty_rows(self):
        """Verify None is returned when no branch rows are provided."""
        assert render_branch_panel([]) is None

    def test_marks_only_the_current_branch(self):
        """Verify every branch is listed and only the current one has the * marker."""
        output = _render(
            [_branch_row(branch="feat/current", is_current=True), _branch_row(branch="feat/other")]
        )
        assert "* feat/current" in output
        assert "* feat/other" not in output
        assert "feat/other" in output

    def test_arrows_against_default_branch_and_upstream(self):
        """Verify commits ahead/behind main and the upstream show as separate arrows."""
        rows = [
            _branch_row(
                branch="feat/x",
                ahead_target=5,
                behind_target=2,
                ahead_remote=3,
                behind_remote=1,
                tracking_ref="origin/feat/x",
            )
        ]
        line = _branch_line(_render(rows), "feat/x")
        assert line.split()[1:6] == ["↑5", "↓2", "↑3", "↓1", "2h"]

    @pytest.mark.parametrize(
        ("row_kwargs", "expected"),
        [
            ({"tracking_ref": "origin/feat/x", "ahead_remote": 0, "behind_remote": 0}, "✓"),
            ({"tracking_ref": None, "upstream_gone": True}, "gone"),
            ({"tracking_ref": None}, "none"),
        ],
    )
    def test_remote_state(self, row_kwargs, expected):
        """Verify the remote column shows in sync, gone, or never pushed."""
        line = _branch_line(_render([_branch_row(branch="feat/x", **row_kwargs)]), "feat/x")
        assert line.split()[1] == expected

    @pytest.mark.parametrize(
        ("modified", "expected"),
        [(0, "merged"), (2, "~2")],
    )
    def test_merged_shown_only_without_changes(self, modified, expected):
        """Verify a merged branch shows "merged" unless it has uncommitted changes."""
        rows = [_branch_row(branch="feat/x", is_merged=True, modified=modified)]
        line = _branch_line(_render(rows), "feat/x")
        assert expected in line
        assert ("merged" in line) == (modified == 0)

    def test_narrow_terminal_shortens_names_not_counts(self):
        """Verify a narrow terminal truncates the branch name and keeps every count whole."""
        rows = [
            _branch_row(
                branch="feat/a-really-long-branch-name-for-width-testing",
                ahead_target=12,
                behind_target=34,
                modified=5,
                tracking_ref="origin/feat/x",
                ahead_remote=0,
                behind_remote=0,
            )
        ]
        output = _render(rows, width=45)
        assert "…" in output
        for value in ("↑12", "↓34", "✓", "~5", "2h ago"):
            assert value in output

    @pytest.mark.parametrize(
        ("row_kwargs", "expected", "absent"),
        [
            ({"staged": 2, "modified": 1, "untracked": 3}, "+2 ~1 ?3", "!"),
            ({"unmerged": 1, "stashes": 2}, "!1 ≡2", "+"),
            ({}, "", "≡"),
        ],
    )
    def test_changes_column(self, row_kwargs, expected, absent):
        """Verify the changes column lists only non-zero file and stash counts."""
        line = _branch_line(_render([_branch_row(branch="feat/x", **row_kwargs)]), "feat/x")
        assert expected in line
        assert absent not in line


class TestRenderWorkingTreePanel:
    """Tests for render_working_tree_panel."""

    @pytest.mark.parametrize(
        ("counts", "expected", "absent"),
        [
            ((0, 0, 0, 0), ["Clean"], ["staged"]),
            ((3, 2, 0, 1), ["+3 staged", "~2 modified", "?1 untracked"], ["Clean", "unmerged"]),
            ((0, 0, 4, 0), ["!4 unmerged"], ["staged", "modified"]),
        ],
    )
    def test_shows_non_zero_counts_or_clean(self, counts, expected, absent):
        """Verify the panel lists each non-zero count, or Clean when all are zero."""
        staged, modified, unmerged, untracked = counts
        output = _to_text(
            render_working_tree_panel(
                staged=staged, modified=modified, unmerged=unmerged, untracked=untracked
            )
        )
        for text in expected:
            assert text in output
        for text in absent:
            assert text not in output
