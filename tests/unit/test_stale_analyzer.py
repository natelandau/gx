"""Tests for StaleAnalyzer and stale reason helpers."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from gx.lib.config import config
from gx.lib.stale_analyzer import StaleAnalyzer, _stale_reason
from gx.lib.worktree import WorktreeInfo

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.fixture(autouse=True)
def _no_checked_out_branches(mocker: MockerFixture) -> None:
    """Keep the analyzer from reading the real repository's worktree registrations."""
    mocker.patch("gx.lib.stale_analyzer.checked_out_branches", return_value=frozenset())
    mocker.patch("gx.lib.stale_analyzer.read_worktree_entries", return_value=[])
    mocker.patch("gx.lib.stale_analyzer.history_refs", return_value=("main",))


def _worktree(
    path: str = "/repo/.worktrees/feat/1",
    branch: str | None = "feat/1",
    commit: str = "abc123",
    is_bare: bool = False,  # noqa: FBT002
    is_main: bool = False,  # noqa: FBT002
    is_merged: bool = False,  # noqa: FBT002
    is_gone: bool = False,  # noqa: FBT002
    is_empty: bool = False,  # noqa: FBT002
) -> WorktreeInfo:
    """Build a WorktreeInfo for testing."""
    return WorktreeInfo(
        path=Path(path),
        branch=branch,
        commit=commit,
        is_bare=is_bare,
        is_main=is_main,
        is_merged=is_merged,
        is_gone=is_gone,
        is_empty=is_empty,
    )


class TestStaleWorktrees:
    """Tests for StaleAnalyzer worktree detection."""

    def test_finds_gone_worktree(self, mocker):
        """Verify a gone worktree is identified as a candidate."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(is_gone=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.is_dirty", return_value=False)
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _br_candidates, skipped = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 1
        assert wt_candidates[0].branch == "feat/1"
        assert wt_candidates[0].reason == "gone"
        assert len(skipped) == 0

    def test_skips_main_worktree(self, mocker):
        """Verify the main worktree is never a candidate."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main", is_merged=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _, skipped = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 0
        assert len(skipped) == 0

    def test_skips_locked_worktree(self, mocker):
        """Verify a locked worktree is never a candidate, since git refuses to remove it."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                WorktreeInfo(
                    path=Path("/repo/.worktrees/feat/1"),
                    branch="feat/1",
                    commit="abc123",
                    is_bare=False,
                    is_main=False,
                    is_merged=False,
                    is_gone=True,
                    is_empty=False,
                    is_locked=True,
                ),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.is_dirty", return_value=False)
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _, skipped = analyzer.analyze()

        # Then
        assert wt_candidates == []
        assert skipped == []

    def test_skips_bare_worktree(self, mocker):
        """Verify bare worktrees are skipped."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(is_bare=True, is_gone=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _, _ = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 0

    def test_skips_detached_head_worktree(self, mocker):
        """Verify detached HEAD worktrees are skipped."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(branch=None, is_gone=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _, _ = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 0

    def test_skips_protected_branch_worktree(self, mocker):
        """Verify worktrees on protected branches are skipped."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(path="/repo/.worktrees/develop", branch="develop", is_merged=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _, _ = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 0

    def test_dirty_worktree_skipped_without_force(self, mocker):
        """Verify dirty worktrees are skipped and reported when force=False."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(is_gone=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.is_dirty", return_value=True)
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=("origin", "x"))
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches, force=False)
        wt_candidates, _, skipped = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 0
        assert len(skipped) == 1
        assert skipped[0].branch == "feat/1"

    def test_dirty_worktree_included_with_force(self, mocker):
        """Verify dirty worktrees are included when force=True."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(is_gone=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.is_dirty", return_value=True)
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=("origin", "x"))
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches, force=True)
        wt_candidates, _, skipped = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 1
        assert len(skipped) == 0

    def test_skips_local_only_worktree(self, mocker):
        """Verify worktrees on branches without upstream are never candidates."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(is_merged=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=None)
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.all_local_branches", return_value=frozenset({"main"}))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        wt_candidates, _, _ = analyzer.analyze()

        # Then
        assert len(wt_candidates) == 0


class TestStaleBranches:
    """Tests for StaleAnalyzer branch detection."""

    def test_finds_gone_branch(self, mocker):
        """Verify a gone branch is identified as a candidate."""
        # Given
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/1", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset({"feat/1"}))
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 1
        assert br_candidates[0].branch == "feat/1"
        assert br_candidates[0].reason == "gone"

    def test_skips_branch_checked_out_in_unlisted_worktree(self, mocker):
        """Verify a branch held by a worktree list_worktrees leaves out is never a candidate."""
        # Given a gone branch checked out in a locked worktree whose folder is missing
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch(
            "gx.lib.stale_analyzer.checked_out_branches", return_value=frozenset({"feat/1"})
        )
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/1", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset({"feat/1"}))
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert br_candidates == []

    def test_finds_merged_branch_with_upstream(self, mocker):
        """Verify a merged branch with upstream is a candidate."""
        # Given
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/2", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch(
            "gx.lib.stale_analyzer.merged_branches", return_value=frozenset({"main", "feat/2"})
        )
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=("origin", "x"))

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 1
        assert br_candidates[0].branch == "feat/2"
        assert br_candidates[0].reason == "merged"

    def test_excludes_branch_covered_by_worktree(self, mocker):
        """Verify branches already covered by a stale worktree are excluded."""
        # Given
        mocker.patch(
            "gx.lib.stale_analyzer.list_worktrees",
            return_value=[
                _worktree(is_main=True, path="/repo", branch="main"),
                _worktree(is_gone=True),
            ],
        )
        mocker.patch("gx.lib.stale_analyzer.is_dirty", return_value=False)
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/1", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset({"feat/1"}))
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 0

    def test_excludes_protected_branches(self, mocker):
        """Verify protected branches are never candidates."""
        # Given
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"main", "develop"}),
        )
        mocker.patch(
            "gx.lib.stale_analyzer.gone_branches", return_value=frozenset({"main", "develop"})
        )
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 0

    def test_excludes_current_branch(self, mocker):
        """Verify the current branch is never a candidate."""
        # Given
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/1", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset({"feat/1"}))
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())

        # When: feat/1 is the current branch, so include it in protected
        protected_with_current = config.protected_branches | frozenset({"feat/1"})
        analyzer = StaleAnalyzer(protected=protected_with_current)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 0

    def test_excludes_local_only_merged_branch(self, mocker):
        """Verify merged branches without upstream are excluded."""
        # Given
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/local", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch(
            "gx.lib.stale_analyzer.merged_branches", return_value=frozenset({"feat/local"})
        )
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=None)

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 0

    def test_finds_empty_branch_with_upstream(self, mocker):
        """Verify an empty branch with upstream is a candidate."""
        # Given
        mocker.patch("gx.lib.stale_analyzer.list_worktrees", return_value=[])
        mocker.patch("gx.lib.stale_analyzer.default_branch", return_value="main")
        mocker.patch("gx.lib.stale_analyzer.gone_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.merged_branches", return_value=frozenset())
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=("origin", "x"))
        mocker.patch(
            "gx.lib.stale_analyzer.all_local_branches",
            return_value=frozenset({"feat/empty", "main"}),
        )
        mocker.patch("gx.lib.stale_analyzer.is_empty_branch", return_value=True)

        # When
        analyzer = StaleAnalyzer(protected=config.protected_branches)
        _, br_candidates, _ = analyzer.analyze()

        # Then
        assert len(br_candidates) == 1
        assert br_candidates[0].branch == "feat/empty"
        assert br_candidates[0].reason == "empty"


class TestStaleReason:
    """Tests for _stale_reason()."""

    @pytest.mark.parametrize(
        ("is_gone", "is_merged", "expected"),
        [(True, True, "gone"), (False, True, "merged"), (False, False, "empty")],
    )
    def test_reports_highest_priority_reason(self, mocker, is_gone, is_merged, expected):
        """Verify a branch that is stale in several ways gets one reason, by priority."""
        mocker.patch("gx.lib.stale_analyzer.tracking_branch", return_value=("origin", "x"))

        reason = _stale_reason(
            "feat/1", ("main",), is_gone=is_gone, is_merged=is_merged, is_empty=True
        )

        assert reason == expected
