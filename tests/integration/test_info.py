"""Integration tests for gx info command."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from gx.cli import app
from tests.conftest import create_tmp_commit, create_tmp_worktree

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


class TestInfoCommand:
    """Integration tests for gx info."""

    def test_info_shows_repository_panel(self, tmp_git_repo: Path):
        """Verify info command shows Repository panel."""
        result = runner.invoke(app, ["info"])
        assert result.exit_code == 0
        assert "Repository" in result.output

    def test_info_shows_branches_panel(self, tmp_git_repo: Path):
        """Verify info command shows Branches panel."""
        result = runner.invoke(app, ["info"])
        assert result.exit_code == 0
        assert "Branches" in result.output

    def test_info_shows_working_tree_panel(self, tmp_git_repo: Path):
        """Verify info command shows Working Tree panel."""
        result = runner.invoke(app, ["info"])
        assert result.exit_code == 0
        assert "Working Tree" in result.output

    def test_info_shows_recent_commits(self, tmp_git_repo: Path):
        """Verify info command shows Recent Commits panel."""
        result = runner.invoke(app, ["info"])
        assert result.exit_code == 0
        assert "Recent Commits" in result.output

    @pytest.mark.parametrize("args", [[], ["-v"], ["info", "-v"]])
    def test_dashboard_entry_points(self, tmp_git_repo: Path, args: list[str]):
        """Verify bare gx and the -v flag at either level all show the dashboard."""
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output
        assert "Repository" in result.output

    def test_info_from_subdirectory_reads_repo_metadata(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Verify repo age comes from the first commit and disk size resolves from a subdirectory."""
        # Given a newest commit dated in the future and a cwd below the repo root
        monkeypatch.setenv("GIT_AUTHOR_DATE", "2099-01-01T00:00:00")
        monkeypatch.setenv("GIT_COMMITTER_DATE", "2099-01-01T00:00:00")
        create_tmp_commit(tmp_git_repo)
        monkeypatch.delenv("GIT_AUTHOR_DATE")
        monkeypatch.delenv("GIT_COMMITTER_DATE")
        subdir = tmp_git_repo / "src"
        subdir.mkdir()
        monkeypatch.chdir(subdir)

        # When
        result = runner.invoke(app, ["info"])

        # Then
        assert result.exit_code == 0, result.output
        lines = result.output.splitlines()
        age_line = next(line for line in lines if "Repo age" in line)
        disk_line = next(line for line in lines if "Disk size" in line)
        assert "ago" in age_line
        assert "future" not in age_line
        assert "—" not in disk_line

    def test_status_still_works(self, tmp_git_repo: Path):
        """Verify gx status still works independently."""
        result = runner.invoke(app, ["status"])
        assert result.exit_code == 0


class TestInfoEmptyRepo:
    """Tests for info command in a brand-new repo with no commits."""

    def test_info_handles_repo_with_no_commits(self, empty_git_repo: Path):
        """Verify info exits cleanly in an unborn-HEAD repo instead of crashing."""
        # Given a freshly initialized repo with no commits (empty_git_repo fixture)
        # When running info
        result = runner.invoke(app, ["info"])

        # Then it succeeds and reports the empty state without a traceback
        assert result.exit_code == 0, result.output
        assert result.exception is None
        assert "no commits yet" in result.output.lower()

    def test_default_command_handles_no_commits(self, empty_git_repo: Path):
        """Verify bare gx exits cleanly in an unborn-HEAD repo."""
        # Given a freshly initialized repo with no commits (empty_git_repo fixture)
        # When running the default command
        result = runner.invoke(app, [])

        # Then it succeeds without a traceback
        assert result.exit_code == 0, result.output
        assert result.exception is None

    def test_status_handles_no_commits(self, empty_git_repo: Path):
        """Verify status exits cleanly in an unborn-HEAD repo instead of crashing."""
        # Given a freshly initialized repo with no commits (empty_git_repo fixture)
        # When running status
        result = runner.invoke(app, ["status"])

        # Then it succeeds without a traceback
        assert result.exit_code == 0, result.output
        assert result.exception is None


class TestInfoOutsideGitRepo:
    """Tests for info command outside a git repo."""

    def test_shows_error_outside_repo(self, tmp_path, monkeypatch):
        """Verify error when not in a git repo."""
        monkeypatch.chdir(tmp_path)
        result = runner.invoke(app, ["info"])
        assert result.exit_code != 0


class TestInfoMissingWorktree:
    """Integration tests for gx info with a worktree folder removed by hand."""

    def test_info_survives_hand_deleted_worktree(self, tmp_git_repo: Path):
        """Verify info does not crash when a worktree folder no longer exists."""
        worktree = create_tmp_worktree(tmp_git_repo, "feat/gone-dir")
        shutil.rmtree(worktree)

        result = runner.invoke(app, ["info"])

        assert result.exception is None, result.output
        assert result.exit_code == 0
        assert "1 missing worktree: git worktree prune" in result.output
