"""Tests for gx status command."""

from __future__ import annotations

import pytest
import typer
from typer.core import TyperCommand

from gx.lib.branch import collect_branch_data
from gx.lib.log_context import BranchRefs

from .conftest import _ok


class TestCollectBranchData:
    """Tests for collecting branch dashboard data."""

    @pytest.fixture
    def _branches(self, mocker) -> None:
        """Mock a repo where only feat/login, the current branch, has changes."""
        mocker.patch("gx.lib.branch.current_branch", return_value="feat/login")
        mocker.patch("gx.lib.branch.default_branch", return_value="main")
        mocker.patch("gx.lib.branch.comparison_ref", return_value="main")
        mocker.patch(
            "gx.lib.log_context.read_branch_refs",
            return_value=BranchRefs(
                tips={"main": "a", "feat/login": "b", "old-branch": "c"},
                current="feat/login",
                head_sha="b",
            ),
        )
        mocker.patch("gx.lib.worktree.list_worktrees", return_value=[])
        mocker.patch("gx.lib.branch.stash_counts", return_value={})
        mocker.patch("gx.lib.branch.ahead_behind", return_value=(0, 0))
        mocker.patch("gx.lib.branch.git", return_value=_ok(stdout=" M file.py"))

    @pytest.mark.usefixtures("_branches")
    @pytest.mark.parametrize(
        ("show_all", "expected"),
        [(False, ["feat/login"]), (True, ["feat/login", "main", "old-branch"])],
    )
    def test_inactive_branches_shown_only_with_all(self, show_all, expected):
        """Verify branches with nothing to report appear only when show_all is set."""
        rows = collect_branch_data(show_all=show_all)
        assert [r.branch for r in rows] == expected


class TestStatusCommand:
    """Tests for the status command callback."""

    def test_files_and_branches_mutually_exclusive(self, mocker, capsys):
        """Verify error when both --files and --branches are passed."""
        mocker.patch("gx.commands.status.check_git_repo", autospec=True)
        from gx.commands.status import status

        ctx = typer.Context(TyperCommand("status"))
        with pytest.raises(typer.Exit):
            status(ctx=ctx, files=True, branches=True, show_all=False, verbose=0)
        captured = capsys.readouterr()
        assert "mutually exclusive" in captured.err.lower() or "cannot" in captured.err.lower()


class TestStatusEdgeCases:
    """Tests for status command edge cases."""

    def test_working_tree_clean_message(
        self, mocker, mock_status_check_git_repo, mock_status_git, mock_status_repo_root, capsys
    ):
        """Verify 'Working tree clean' shown when --files requested with no changes."""
        # Given
        mock_status_git.return_value = _ok(stdout="")
        mocker.patch("gx.commands.status.current_branch", return_value="main")

        # When
        from gx.commands.status import status

        ctx = typer.Context(TyperCommand("status"))
        status(ctx=ctx, files=True, branches=False, show_all=False, verbose=0)

        # Then
        captured = capsys.readouterr()
        assert "Working tree clean" in captured.out

    def test_files_only_flag(
        self, mocker, mock_status_check_git_repo, mock_status_git, mock_status_repo_root, capsys
    ):
        """Verify --files shows only the file tree panel."""
        # Given
        mock_status_git.return_value = _ok(stdout=" M file.py")
        mocker.patch("gx.commands.status.current_branch", return_value="feat/test")

        # When
        from gx.commands.status import status

        ctx = typer.Context(TyperCommand("status"))
        status(ctx=ctx, files=True, branches=False, show_all=False, verbose=0)

        # Then: should show file tree panel, no branch table
        captured = capsys.readouterr()
        assert "feat/test" in captured.out
        assert "Branch Status" not in captured.out

    def test_branches_only_flag(self, mocker, mock_status_check_git_repo, mock_status_git, capsys):
        """Verify --branches shows only the branch table."""
        # Given
        mock_status_git.return_value = _ok(stdout=" M file.py")
        mocker.patch("gx.lib.branch.current_branch", return_value="feat/test")
        mocker.patch("gx.lib.branch.default_branch", return_value="main")
        mocker.patch("gx.lib.branch.comparison_ref", return_value="main")
        mocker.patch(
            "gx.lib.log_context.read_branch_refs",
            return_value=BranchRefs(
                tips={"main": "a", "feat/test": "b"}, current="feat/test", head_sha="b"
            ),
        )
        mocker.patch("gx.lib.worktree.list_worktrees", return_value=[])
        mocker.patch("gx.lib.branch.stash_counts", return_value={})
        mocker.patch("gx.lib.branch.ahead_behind", return_value=(1, 0))

        # When
        from gx.commands.status import status

        ctx = typer.Context(TyperCommand("status"))
        status(ctx=ctx, files=False, branches=True, show_all=False, verbose=0)

        # Then: should show branch table, no file tree
        captured = capsys.readouterr()
        assert "Branches" in captured.out
