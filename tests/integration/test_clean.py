"""Integration tests for gx clean command."""

import shutil
from pathlib import Path

import pytest
from nclutils.git import all_local_branches
from typer.testing import CliRunner

from gx.cli import app
from tests.conftest import (
    _run_git,
    checkout_tmp_branch,
    create_tmp_branch,
    create_tmp_commit,
    create_tmp_worktree,
    delete_tmp_remote_branch,
    merge_tmp_branch,
    push_tmp_branch,
    reset_tmp_branch,
    squash_merge_tmp_branch,
    unset_tmp_upstream,
)

runner = CliRunner()


class TestCleanIntegration:
    """Tests for clean command against real repo."""

    def test_nothing_to_clean(self, tmp_git_repo):
        """Verify clean reports nothing when repo is clean."""
        result = runner.invoke(app, ["clean", "-y"])
        assert result.exit_code == 0
        assert "Nothing to clean" in result.output

    def test_cleans_gone_branch(self, tmp_git_repo):
        """Verify clean removes a branch whose remote was deleted."""
        create_tmp_branch(tmp_git_repo, "feat/old")
        create_tmp_commit(tmp_git_repo, "old work")
        push_tmp_branch(tmp_git_repo)
        checkout_tmp_branch(tmp_git_repo, "main")
        delete_tmp_remote_branch(tmp_git_repo, "feat/old")

        result = runner.invoke(app, ["clean", "-y"])
        assert result.exit_code == 0
        assert "feat/old" in result.output

    def test_cleans_merged_branch(self, tmp_git_repo):
        """Verify clean removes a branch that's been merged."""
        create_tmp_branch(tmp_git_repo, "feat/merged")
        create_tmp_commit(tmp_git_repo, "feature")
        push_tmp_branch(tmp_git_repo)
        merge_tmp_branch(tmp_git_repo, "feat/merged", into="main")
        push_tmp_branch(tmp_git_repo, "main")

        result = runner.invoke(app, ["clean", "-y"])
        assert result.exit_code == 0
        assert "feat/merged" in result.output

    def test_dry_run_does_not_delete(self, tmp_git_repo):
        """Verify clean --dry-run shows candidates without deleting."""
        create_tmp_branch(tmp_git_repo, "feat/old")
        create_tmp_commit(tmp_git_repo, "work")
        push_tmp_branch(tmp_git_repo)
        checkout_tmp_branch(tmp_git_repo, "main")
        delete_tmp_remote_branch(tmp_git_repo, "feat/old")

        result = runner.invoke(app, ["clean", "-n"])
        assert result.exit_code == 0
        assert "feat/old" in result.output

        # Branch should still exist
        assert "feat/old" in all_local_branches()

    def test_dry_run_sees_remote_deletion_since_last_fetch(self, tmp_git_repo):
        """Verify clean --dry-run fetches, so a branch deleted on the remote is listed."""
        # Given a pushed branch deleted on the remote without a local fetch
        create_tmp_branch(tmp_git_repo, "feat/old")
        create_tmp_commit(tmp_git_repo, "work")
        push_tmp_branch(tmp_git_repo)
        checkout_tmp_branch(tmp_git_repo, "main")
        _run_git("branch", "-D", "feat/old", cwd=tmp_git_repo.parent / "remote.git")

        # When
        result = runner.invoke(app, ["clean", "-n"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/old" in result.output


class TestCleanEmptyRepo:
    """Tests for gx clean in a brand-new repo with no commits."""

    def test_clean_handles_repo_with_no_commits(self, empty_git_repo):
        """Verify clean exits cleanly in an unborn-HEAD repo instead of crashing."""
        # Given a freshly initialized repo with no commits (empty_git_repo fixture)
        # When running clean
        result = runner.invoke(app, ["clean", "-y"])

        # Then it succeeds with nothing to clean and no traceback
        assert result.exit_code == 0, result.output
        assert result.exception is None
        assert "Nothing to clean" in result.output


class TestCleanSafety:
    """Tests for gx clean edge cases that must never offer or crash."""

    def test_default_branch_never_offered(self, tmp_git_repo):
        """Verify an unprotected default branch name is not offered for deletion."""
        # Given a default branch named trunk, with another branch checked out
        _run_git("branch", "-m", "main", "trunk", cwd=tmp_git_repo)
        _run_git("push", "-u", "origin", "trunk", cwd=tmp_git_repo)
        _run_git("remote", "set-head", "origin", "trunk", cwd=tmp_git_repo)
        create_tmp_branch(tmp_git_repo, "feat/work")

        # When
        result = runner.invoke(app, ["clean", "-n"])

        # Then
        assert result.exit_code == 0, result.output
        assert "trunk" not in result.output

    def test_survives_hand_deleted_worktree(self, tmp_git_repo):
        """Verify clean does not crash when a worktree folder was removed by hand."""
        # Given a worktree whose folder is deleted without `git worktree remove`
        worktree = create_tmp_worktree(tmp_git_repo, "feat/gone-dir")
        push_tmp_branch(tmp_git_repo, "feat/gone-dir")
        shutil.rmtree(worktree)

        # When
        result = runner.invoke(app, ["clean", "-n"])

        # Then
        assert result.exception is None, result.output
        assert result.exit_code == 0

    def test_removes_branch_of_hand_deleted_worktree(self, tmp_git_repo):
        """Verify a merged branch is deleted even when its worktree folder was removed by hand."""
        # Given a merged, pushed branch whose worktree folder is gone
        worktree = create_tmp_worktree(tmp_git_repo, "feat/merged-wt")
        create_tmp_commit(worktree, "feature")
        push_tmp_branch(worktree)
        merge_tmp_branch(tmp_git_repo, "feat/merged-wt", into="main")
        push_tmp_branch(tmp_git_repo, "main")
        shutil.rmtree(worktree)

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/merged-wt" not in all_local_branches()

    def test_keeps_unmerged_branch_without_local_default_branch(self, tmp_git_repo):
        """Verify unmerged work is not called empty when only the remote has the default branch."""
        # Given an unmerged, pushed branch and no local copy of the default branch
        _run_git("remote", "set-head", "origin", "main", cwd=tmp_git_repo)
        create_tmp_branch(tmp_git_repo, "feat/wip")
        create_tmp_commit(tmp_git_repo, "work")
        push_tmp_branch(tmp_git_repo)
        create_tmp_branch(tmp_git_repo, "feat/current")
        _run_git("branch", "-D", "main", cwd=tmp_git_repo)

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/wip" in all_local_branches()


class TestCleanSquashMerged:
    """Tests for gx clean on branches that landed on the default branch as one commit."""

    @staticmethod
    def _create_pushed_branch(repo: Path) -> None:
        """Push a branch of two commits, so no single commit matches its squash commit."""
        create_tmp_branch(repo, "feat/squashed")
        create_tmp_commit(repo, "first", filename="first.txt")
        create_tmp_commit(repo, "second", filename="second.txt")
        push_tmp_branch(repo)

    def test_removes_squash_merged_branch(self, tmp_git_repo):
        """Verify a squash-merged branch is deleted while its remote branch still exists."""
        # Given a squash-merged branch, with later work on the default branch
        self._create_pushed_branch(tmp_git_repo)
        squash_merge_tmp_branch(tmp_git_repo, "feat/squashed", into="main")
        create_tmp_commit(tmp_git_repo, "later work")

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/squashed" not in all_local_branches()

    def test_removes_squash_merged_worktree(self, tmp_git_repo):
        """Verify a worktree is removed with its squash-merged branch."""
        # Given
        worktree = create_tmp_worktree(tmp_git_repo, "feat/squashed")
        create_tmp_commit(worktree, "first")
        create_tmp_commit(worktree, "second")
        push_tmp_branch(worktree)
        squash_merge_tmp_branch(tmp_git_repo, "feat/squashed", into="main")

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert not worktree.exists()
        assert "feat/squashed" not in all_local_branches()

    @pytest.mark.parametrize("merge", [merge_tmp_branch, squash_merge_tmp_branch])
    @pytest.mark.parametrize("in_worktree", [False, True])
    def test_removes_branch_merged_on_remote_before_pull(self, tmp_git_repo, merge, in_worktree):
        """Verify a branch merged on the remote is deleted before the default branch is pulled."""
        # Given a branch merged into origin/main while local main is still behind
        if in_worktree:
            worktree = create_tmp_worktree(tmp_git_repo, "feat/squashed")
            create_tmp_commit(worktree, "first")
            push_tmp_branch(worktree)
        else:
            self._create_pushed_branch(tmp_git_repo)
        merge(tmp_git_repo, "feat/squashed", into="main")
        push_tmp_branch(tmp_git_repo, "main")
        reset_tmp_branch(tmp_git_repo, "HEAD~1")

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/squashed" not in all_local_branches()

    def test_dry_run_lists_squash_merged_branch(self, tmp_git_repo):
        """Verify the preview lists a squash-merged branch and keeps it."""
        # Given
        self._create_pushed_branch(tmp_git_repo)
        squash_merge_tmp_branch(tmp_git_repo, "feat/squashed", into="main")

        # When
        result = runner.invoke(app, ["clean", "-n"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/squashed" in result.output
        assert "feat/squashed" in all_local_branches()

    def test_keeps_branch_with_unmerged_whitespace_change(self, tmp_git_repo):
        """Verify an indentation fix made after the squash merge is not deleted."""
        # Given a squash-merged branch whose later commit changes only whitespace
        create_tmp_branch(tmp_git_repo, "feat/squashed")
        create_tmp_commit(tmp_git_repo, "add", filename="a.py", content="if x:\n    a()\n    b()\n")
        push_tmp_branch(tmp_git_repo)
        squash_merge_tmp_branch(tmp_git_repo, "feat/squashed", into="main")
        checkout_tmp_branch(tmp_git_repo, "feat/squashed")
        create_tmp_commit(tmp_git_repo, "dedent", filename="a.py", content="if x:\n    a()\nb()\n")
        checkout_tmp_branch(tmp_git_repo, "main")

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/squashed" in all_local_branches()

    def test_keeps_worktree_when_tag_shares_branch_name(self, tmp_git_repo):
        """Verify a squash-merged tag does not mark newer work on a same-named branch as merged."""
        # Given a tag at the squash-merged commit and a newer commit on the branch
        worktree = create_tmp_worktree(tmp_git_repo, "feat/squashed")
        create_tmp_commit(worktree, "first")
        push_tmp_branch(worktree)
        squash_merge_tmp_branch(tmp_git_repo, "feat/squashed", into="main")
        _run_git("tag", "feat/squashed", "refs/heads/feat/squashed", cwd=tmp_git_repo)
        create_tmp_commit(worktree, "after the merge")

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert worktree.exists()

    @pytest.mark.parametrize("case", ["not merged", "new commit", "no upstream", "no net change"])
    def test_keeps_branch_not_proven_merged(self, tmp_git_repo, case):
        """Verify a branch is kept unless all its work landed and it was pushed."""
        # Given
        self._create_pushed_branch(tmp_git_repo)
        if case == "no net change":
            _run_git("revert", "--no-edit", "HEAD~2..HEAD", cwd=tmp_git_repo)
        if case in {"not merged", "no net change"}:
            checkout_tmp_branch(tmp_git_repo, "main")
            create_tmp_commit(tmp_git_repo, "unrelated")
            _run_git("commit", "--allow-empty", "-m", "empty", cwd=tmp_git_repo)
        else:
            squash_merge_tmp_branch(tmp_git_repo, "feat/squashed", into="main")
        if case == "new commit":
            checkout_tmp_branch(tmp_git_repo, "feat/squashed")
            create_tmp_commit(tmp_git_repo, "after the merge")
            checkout_tmp_branch(tmp_git_repo, "main")
        if case == "no upstream":
            unset_tmp_upstream(tmp_git_repo, "feat/squashed")

        # When
        result = runner.invoke(app, ["clean", "-y"])

        # Then
        assert result.exit_code == 0, result.output
        assert "feat/squashed" in all_local_branches()
