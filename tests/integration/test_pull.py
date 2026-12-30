"""Integration tests for gx pull command."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from gx.cli import app
from gx.lib.git import git
from tests.conftest import (
    _run_git,
    create_tmp_branch,
    create_tmp_commit,
    delete_tmp_remote_branch,
    install_tmp_rejecting_hook,
    make_tmp_dirty,
    push_tmp_branch,
    push_tmp_remote_commit,
)

runner = CliRunner()


class TestPullIntegration:
    """Tests for pull command against real repo."""

    def test_pull_new_commits(self, tmp_git_repo: Path) -> None:
        """Verify pull fetches and shows new commits."""
        push_tmp_remote_commit(tmp_git_repo)
        result = runner.invoke(app, ["pull"])
        assert result.exit_code == 0
        assert "1 new commit(s)" in result.output

    def test_pull_already_up_to_date(self, tmp_git_repo: Path) -> None:
        """Verify pull shows up-to-date when nothing new."""
        result = runner.invoke(app, ["pull"])
        assert result.exit_code == 0
        assert "Already up to date" in result.output

    def test_pull_with_only_local_commits_is_up_to_date(self, tmp_git_repo: Path) -> None:
        """Verify a branch that is only ahead of its upstream reports nothing pulled."""
        create_tmp_commit(tmp_git_repo, "local only")
        result = runner.invoke(app, ["pull"])
        assert result.exit_code == 0
        assert "Already up to date" in result.output

    def test_pull_deleted_upstream_errors_and_restores_stash(self, tmp_git_repo: Path) -> None:
        """Verify pull explains a deleted upstream and puts stashed changes back."""
        # Given a dirty branch whose upstream was deleted on the remote and pruned
        create_tmp_branch(tmp_git_repo, "feat/gone")
        create_tmp_commit(tmp_git_repo, "work")
        push_tmp_branch(tmp_git_repo)
        delete_tmp_remote_branch(tmp_git_repo, "feat/gone")
        make_tmp_dirty(tmp_git_repo)

        # When
        result = runner.invoke(app, ["pull"])

        # Then
        assert result.exit_code == 1
        assert "does not exist" in result.output
        assert (tmp_git_repo / "dirty.txt").exists()

    def test_pull_into_branch_with_no_commits(self, tmp_git_repo: Path) -> None:
        """Verify pull fills a branch that has no commits yet from its upstream."""
        # Given an unborn branch that tracks origin/main, as a clone of an empty repo has
        _run_git("checkout", "--orphan", "fresh", cwd=tmp_git_repo)
        _run_git("rm", "-rfq", ".", cwd=tmp_git_repo)
        _run_git("config", "branch.fresh.remote", "origin", cwd=tmp_git_repo)
        _run_git("config", "branch.fresh.merge", "refs/heads/main", cwd=tmp_git_repo)
        # A fresh clone has no index file yet, and git refuses to pull into an unborn branch with one
        (tmp_git_repo / ".git" / "index").unlink()

        # When
        result = runner.invoke(app, ["pull"])

        # Then
        assert result.exit_code == 0
        assert git("rev-parse", "HEAD").stdout == git("rev-parse", "origin/main").stdout

    def test_pull_stashes_dirty_tree(self, tmp_git_repo: Path) -> None:
        """Verify pull stashes and restores dirty working tree."""
        push_tmp_remote_commit(tmp_git_repo)
        make_tmp_dirty(tmp_git_repo)
        result = runner.invoke(app, ["pull"])
        assert result.exit_code == 0
        assert (tmp_git_repo / "dirty.txt").exists()


class TestPullDivergence:
    """Pull routes into the reconcile flow when local and remote diverge."""

    def test_pull_diverged_rebase(self, tmp_git_repo: Path) -> None:
        """Verify pull reconciles a diverged main via --rebase."""
        # Given origin/main and local main have both advanced
        push_tmp_remote_commit(tmp_git_repo)
        create_tmp_commit(tmp_git_repo)
        # When pulling with an explicit rebase strategy
        result = runner.invoke(app, ["pull", "--rebase"])
        # Then it succeeds and reports the divergence was handled
        assert result.exit_code == 0
        assert "diverged" in result.output.lower()

    def test_pull_names_files_that_conflict_with_stash(self, tmp_git_repo: Path) -> None:
        """Verify pull names the conflicting file when stashed changes do not apply."""
        # Given a local edit to a file that the pulled commit also changes
        shared = tmp_git_repo / "shared.txt"
        create_tmp_commit(tmp_git_repo, "add shared", "shared.txt")
        shared.write_text("remote edit\n")
        _run_git("commit", "-am", "edit shared", cwd=tmp_git_repo)
        push_tmp_branch(tmp_git_repo)
        _run_git("reset", "--hard", "HEAD~1", cwd=tmp_git_repo)
        shared.write_text("local edit\n")

        # When
        result = runner.invoke(app, ["pull"])

        # Then
        assert result.exit_code == 1
        assert "Merge conflict in shared.txt" in result.output

    def test_pull_diverged_ask_non_tty_restores_stash(self, tmp_git_repo: Path) -> None:
        """Verify a diverged pull with no strategy restores the stash before exiting."""
        # Given origin/main and local main have diverged, and the tree is dirty
        push_tmp_remote_commit(tmp_git_repo)
        create_tmp_commit(tmp_git_repo)
        make_tmp_dirty(tmp_git_repo)
        # When pulling with no strategy flag (config default is "ask", stdin is non-tty)
        result = runner.invoke(app, ["pull"])
        # Then it errors, but the stashed changes are restored to disk
        assert result.exit_code == 1
        assert (tmp_git_repo / "dirty.txt").exists()

    def test_pull_diverged_pushes_hint(self, tmp_git_repo: Path) -> None:
        """Verify pull hints to push after reconciling a diverged branch."""
        # Given origin/main and local main have diverged
        push_tmp_remote_commit(tmp_git_repo)
        create_tmp_commit(tmp_git_repo)
        # When pulling with an explicit rebase strategy
        result = runner.invoke(app, ["pull", "--rebase"])
        # Then it succeeds and hints that a push is needed
        assert result.exit_code == 0
        assert "gx push" in result.output

    @pytest.mark.parametrize(
        ("strategy_flag", "hook_name"),
        [("--rebase", "pre-rebase"), ("--merge", "pre-merge-commit")],
    )
    def test_pull_diverged_no_verify_skips_hook(
        self, tmp_git_repo: Path, strategy_flag: str, hook_name: str
    ) -> None:
        """Verify --no-verify reconciles past a hook that would reject the rebase or merge."""
        # Given origin/main and local main have diverged, and a hook rejects the operation
        push_tmp_remote_commit(tmp_git_repo)
        create_tmp_commit(tmp_git_repo)
        install_tmp_rejecting_hook(repo=tmp_git_repo, hook_name=hook_name)
        blocked = runner.invoke(app, ["pull", strategy_flag])
        assert blocked.exit_code == 1
        assert "hook" in blocked.output.lower()
        # Abort the merge a hook leaves in progress; a no-op after a refused rebase
        _run_git("reset", "--merge", cwd=tmp_git_repo)

        # When
        result = runner.invoke(app, ["pull", strategy_flag, "--no-verify"])

        # Then the remote commit is now in the local branch
        assert result.exit_code == 0
        assert git("merge-base", "--is-ancestor", "origin/main", "HEAD").ok
