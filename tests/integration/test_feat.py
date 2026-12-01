"""Integration tests for gx feat command."""

import shutil

from nclutils.git import branch_exists, tracking_branch
from typer.testing import CliRunner

from gx.cli import app
from tests.conftest import (
    checkout_tmp_branch,
    create_tmp_branch,
    create_tmp_commit,
    create_tmp_worktree,
    remove_tmp_remote,
)

runner = CliRunner()


class TestFeatBranch:
    """Tests for feat command branch creation against real repo."""

    def test_creates_auto_numbered_branch(self, tmp_git_repo):
        """Verify feat creates feat/1 when no feat branches exist."""
        result = runner.invoke(app, ["feat"])
        assert result.exit_code == 0
        assert "feat/1" in result.output

    def test_creates_named_branch(self, tmp_git_repo):
        """Verify feat <name> creates feat/<name>."""
        result = runner.invoke(app, ["feat", "login"])
        assert result.exit_code == 0
        assert "feat/login" in result.output

    def test_increments_number(self, tmp_git_repo):
        """Verify feat creates feat/2 when feat/1 exists."""
        create_tmp_branch(tmp_git_repo, "feat/1")
        create_tmp_commit(tmp_git_repo, "work on feat/1")
        checkout_tmp_branch(tmp_git_repo, "main")

        result = runner.invoke(app, ["feat"])
        assert result.exit_code == 0
        assert "feat/2" in result.output

    def test_branches_from_local_default_without_remote(self, tmp_git_repo):
        """Verify feat works in a repo with no remote by branching from the local default."""
        # Given a repo whose only remote was removed
        remove_tmp_remote(tmp_git_repo)

        # When
        result = runner.invoke(app, ["feat", "login"])

        # Then
        assert result.exit_code == 0, result.output
        assert branch_exists("feat/login")

    def test_new_branch_has_no_upstream(self, tmp_git_repo):
        """Verify feat creates branches without an upstream tracking ref.

        Regression: branching from origin/<default> previously auto-tracked
        the remote ref, which caused `git push` and `gh pr create` to target
        the default branch instead of creating a new remote branch.
        """
        # When creating a feat branch from origin/main
        result = runner.invoke(app, ["feat"])
        assert result.exit_code == 0

        # Then the new branch must not be tracking any upstream
        assert tracking_branch("feat/1") is None


class TestFeatWorktree:
    """Tests for feat command worktree creation against real repo."""

    def test_creates_worktree(self, tmp_git_repo):
        """Verify feat --worktree creates the first worktree before its base folder exists."""
        result = runner.invoke(app, ["feat", "--worktree"])
        assert result.exit_code == 0, result.output
        assert (tmp_git_repo / ".worktrees" / "feat" / "1").is_dir()

    def test_worktree_from_linked_worktree_lands_in_main_checkout(self, tmp_git_repo, monkeypatch):
        """Verify feat -w run inside a linked worktree creates the new one beside it, not nested."""
        # Given the shell is inside an existing linked worktree
        linked = create_tmp_worktree(tmp_git_repo, "other", tmp_git_repo / ".worktrees" / "other")
        monkeypatch.chdir(linked)

        # When
        result = runner.invoke(app, ["feat", "--worktree", "login"])

        # Then
        assert result.exit_code == 0, result.output
        assert (tmp_git_repo / ".worktrees" / "feat" / "login").is_dir()
        assert not (linked / ".worktrees").exists()

    def test_reuses_path_of_hand_deleted_worktree(self, tmp_git_repo):
        """Verify feat -w succeeds when its target path is still registered to a missing worktree."""
        # Given a worktree at the target path whose folder was removed by hand
        (tmp_git_repo / ".worktrees").mkdir()
        stale = create_tmp_worktree(
            tmp_git_repo, "other", tmp_git_repo / ".worktrees" / "feat" / "login"
        )
        shutil.rmtree(stale)

        # When
        result = runner.invoke(app, ["feat", "--worktree", "login"])

        # Then
        assert result.exit_code == 0, result.output
        assert stale.exists()

    def test_creates_named_worktree(self, tmp_git_repo):
        """Verify feat --worktree <name> creates named worktree."""
        (tmp_git_repo / ".worktrees").mkdir()
        result = runner.invoke(app, ["feat", "--worktree", "login"])
        assert result.exit_code == 0
        assert "feat/login" in result.output

    def test_new_worktree_branch_has_no_upstream(self, tmp_git_repo):
        """Verify feat -w creates branches without an upstream tracking ref.

        Regression: the worktree's new branch previously inherited tracking
        from origin/<default>, causing pushes from the worktree to target the
        default branch.
        """
        # When creating a worktree branch from origin/main
        (tmp_git_repo / ".worktrees").mkdir()
        result = runner.invoke(app, ["feat", "--worktree"])
        assert result.exit_code == 0

        # Then the worktree's branch must not be tracking any upstream
        assert tracking_branch("feat/1") is None


class TestFeatEmptyRepo:
    """Tests for gx feat in a brand-new repo with no commits."""

    def test_feat_reports_no_commits(self, empty_git_repo):
        """Verify feat errors with a clear message when the repo has no commits."""
        # Given a freshly initialized repo with no commits (empty_git_repo fixture)
        # When attempting to create a feature branch
        result = runner.invoke(app, ["feat", "login"])

        # Then it exits with a friendly error and no traceback
        assert result.exit_code != 0
        assert result.exception is None or isinstance(result.exception, SystemExit)
        assert "no commits yet" in result.output.lower()

    def test_feat_local_reports_no_commits(self, empty_git_repo):
        """Verify feat --local also errors clearly when the repo has no commits."""
        # Given a freshly initialized repo with no commits (empty_git_repo fixture)
        # When attempting to create a feature branch in local mode
        result = runner.invoke(app, ["feat", "--local", "login"])

        # Then it exits with a friendly error and no traceback
        assert result.exit_code != 0
        assert "no commits yet" in result.output.lower()
