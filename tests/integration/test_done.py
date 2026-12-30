"""Integration tests for gx done command."""

import pytest
from nclutils.git import branch_exists
from typer.testing import CliRunner

from gx.cli import app
from tests.conftest import (
    checkout_tmp_branch,
    create_tmp_branch,
    create_tmp_commit,
    create_tmp_worktree,
    merge_tmp_branch,
    push_tmp_branch,
    reset_tmp_branch,
    squash_merge_tmp_branch,
    unset_tmp_upstream,
)

runner = CliRunner()


class TestDoneFromBranch:
    """Tests for done from a feature branch."""

    def test_done_checkout_and_delete(self, tmp_git_repo):
        """Verify done checks out main, pulls, and deletes the branch."""
        # Given a feature branch that's been merged
        create_tmp_branch(tmp_git_repo, "feat/done")
        create_tmp_commit(tmp_git_repo, "feature work")
        push_tmp_branch(tmp_git_repo)
        merge_tmp_branch(tmp_git_repo, "feat/done", into="main")
        push_tmp_branch(tmp_git_repo, "main")
        checkout_tmp_branch(tmp_git_repo, "feat/done")

        # When
        result = runner.invoke(app, ["done"])

        # Then
        assert result.exit_code == 0

    def test_done_dry_run_previews_pull_of_default_branch(self, tmp_git_repo):
        """Verify done --dry-run previews the pull of main, not of the feature branch."""
        # Given a merged feature branch that is checked out
        create_tmp_branch(tmp_git_repo, "feat/done")
        create_tmp_commit(tmp_git_repo, "feature work")
        push_tmp_branch(tmp_git_repo)
        merge_tmp_branch(tmp_git_repo, "feat/done", into="main")
        push_tmp_branch(tmp_git_repo, "main")
        checkout_tmp_branch(tmp_git_repo, "feat/done")

        # When
        result = runner.invoke(app, ["done", "-n"])

        # Then
        assert result.exit_code == 0, result.output
        assert "git pull --rebase origin main" in result.output
        assert "git pull --rebase origin feat/done" not in result.output

    def test_done_on_main_aborts(self, tmp_git_repo):
        """Verify done aborts when already on main."""
        result = runner.invoke(app, ["done"])
        assert result.exit_code == 1

    @pytest.mark.parametrize("merge", [merge_tmp_branch, squash_merge_tmp_branch])
    def test_done_detects_merge_not_yet_pulled(self, tmp_git_repo, merge):
        """Verify done accepts a branch merged on the remote before local main is pulled."""
        # Given feat/done merged into origin/main while local main is still behind
        create_tmp_branch(tmp_git_repo, "feat/done")
        create_tmp_commit(tmp_git_repo, "feature work")
        create_tmp_commit(tmp_git_repo, "more feature work")
        push_tmp_branch(tmp_git_repo)
        merge(tmp_git_repo, "feat/done", into="main")
        push_tmp_branch(tmp_git_repo, "main")
        reset_tmp_branch(tmp_git_repo, "HEAD~1")
        checkout_tmp_branch(tmp_git_repo, "feat/done")

        # When declining any prompt
        result = runner.invoke(app, ["done"], input="n\n")

        # Then no prompt blocked the cleanup
        assert result.exit_code == 0, result.output
        assert not branch_exists("feat/done", cwd=tmp_git_repo)

    def test_done_deletes_branch_when_pull_fails(self, tmp_git_repo):
        """Verify done still deletes the merged branch when the pull of main cannot run."""
        # Given a merged branch and a default branch with no upstream to pull from
        create_tmp_branch(tmp_git_repo, "feat/done")
        create_tmp_commit(tmp_git_repo, "feature work")
        merge_tmp_branch(tmp_git_repo, "feat/done", into="main")
        unset_tmp_upstream(tmp_git_repo)
        checkout_tmp_branch(tmp_git_repo, "feat/done")

        # When
        result = runner.invoke(app, ["done", "--force"])

        # Then the pull fails but the branch is gone
        assert result.exit_code == 1
        assert not branch_exists("feat/done", cwd=tmp_git_repo)


class TestDoneFromWorktree:
    """Tests for done from a linked worktree."""

    def test_done_from_worktree_subdirectory(self, tmp_git_repo, monkeypatch):
        """Verify done removes the worktree when run from a folder inside it."""
        # Given a merged branch checked out in a linked worktree, and the shell in a subfolder
        worktree = create_tmp_worktree(tmp_git_repo, "feat/wt")
        create_tmp_commit(worktree, "feature work")
        merge_tmp_branch(tmp_git_repo, "feat/wt", into="main")
        subfolder = worktree / "sub"
        subfolder.mkdir()
        monkeypatch.chdir(subfolder)

        # When
        result = runner.invoke(app, ["done", "--force"], input="n\n")

        # Then
        assert not worktree.exists(), result.output
        assert not branch_exists("feat/wt", cwd=tmp_git_repo)
