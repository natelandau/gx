"""Tests for gx.lib.workspace primitives."""

from __future__ import annotations

import pytest
import typer
from nclutils.sh import CompletedCommand

from gx.lib.errors import StashRestoreError, SubmoduleUpdateError
from gx.lib.workspace import (
    has_submodules,
    pop_stash,
    rollback,
    run_submodule_update,
    stash_changes,
    stash_if_dirty,
    update_submodules,
)

from .conftest import _fail, _ok


class TestHasSubmodules:
    """Tests for the has_submodules helper function."""

    def test_true_when_gitmodules_exists(self, tmp_path, mocker):
        """Verify has_submodules returns True when .gitmodules file exists at repo root."""
        # Given a repo root that contains .gitmodules
        (tmp_path / ".gitmodules").touch()
        mocker.patch("gx.lib.workspace.repo_root", autospec=True, return_value=tmp_path)

        # When
        result = has_submodules()

        # Then
        assert result is True

    def test_false_when_no_gitmodules(self, tmp_path, mocker):
        """Verify has_submodules returns False when no .gitmodules file at repo root."""
        # Given a repo root with no .gitmodules
        mocker.patch("gx.lib.workspace.repo_root", autospec=True, return_value=tmp_path)

        # When
        result = has_submodules()

        # Then
        assert result is False


class TestRollback:
    """Tests for the rollback helper function."""

    def test_reports_failed_stash_restore(self, mocker, capsys):
        """Verify rollback reports git's error when the stash cannot be restored."""
        # Given a stash pop that fails
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            return_value=CompletedCommand(
                argv=("git", "stash", "pop"),
                returncode=1,
                stdout="",
                stderr="CONFLICT in app.py",
                duration=0.0,
                cwd=None,
            ),
        )

        # When rolling back after stashing
        with pytest.raises(typer.Exit):
            rollback(stashed=True)

        # Then the failure reaches the user
        assert "CONFLICT in app.py" in capsys.readouterr().err


class TestStash:
    """Tests for stashing and restoring local changes."""

    @pytest.mark.parametrize(
        ("tip_after", "expected"),
        [("new-stash", True), ("older-stash", False)],
        ids=["stash-created", "nothing-stashed"],
    )
    def test_stash_changes_reports_whether_a_stash_entry_was_created(
        self, mocker, tip_after, expected
    ):
        """Verify a dirty tree counts as stashed only when git created a stash entry."""
        # Given a dirty tree, an existing stash entry, and a stash that may save nothing
        mocker.patch("gx.lib.workspace.is_dirty", autospec=True, return_value=True)
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            side_effect=[_ok(stdout="older-stash"), _ok(), _ok(stdout=tip_after)],
        )

        # When / Then
        assert stash_changes() is expected

    def test_stash_if_dirty_returns_stash_result(self, mocker):
        """Verify the interactive wrapper returns the engine's result."""
        mocker.patch("gx.lib.workspace.is_dirty", autospec=True, return_value=True)
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            side_effect=[_ok(stdout="older-stash"), _ok(), _ok(stdout="new-stash")],
        )

        assert stash_if_dirty() is True

    def test_stash_if_dirty_exits_with_git_stderr_when_stash_fails(self, mocker, capsys):
        """Verify a failed stash stops the command with exit 1 and shows git's error."""
        # Given a dirty tree whose stash fails
        mocker.patch("gx.lib.workspace.is_dirty", autospec=True, return_value=True)
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            side_effect=[
                _ok(stdout="older-stash"),
                _fail("fatal: index.lock exists", argv=("git", "stash")),
            ],
        )

        # When
        with pytest.raises(typer.Exit) as excinfo:
            stash_if_dirty()

        # Then
        assert excinfo.value.exit_code == 1
        assert "fatal: index.lock exists" in capsys.readouterr().err

    def test_pop_stash_raises_with_git_stderr(self, mocker):
        """Verify a failed pop raises an error that carries git's stderr."""
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            return_value=_fail("CONFLICT in app.py", argv=("git", "stash", "pop")),
        )

        with pytest.raises(StashRestoreError) as excinfo:
            pop_stash()

        assert excinfo.value.stderr == "CONFLICT in app.py"


class TestRunSubmoduleUpdate:
    """Tests for the submodule update engine function."""

    def test_raises_on_failure(self, tmp_path, mocker):
        """Verify a failed submodule update raises with git's stderr."""
        (tmp_path / ".gitmodules").touch()
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            return_value=_fail("fatal: bad url", argv=("git", "submodule", "update")),
        )

        with pytest.raises(SubmoduleUpdateError) as excinfo:
            run_submodule_update(repo=tmp_path)

        assert excinfo.value.stderr == "fatal: bad url"

    def test_update_submodules_shows_git_error(self, tmp_path, mocker, capsys):
        """Verify a command stopped by a failed submodule update shows git's reason."""
        (tmp_path / ".gitmodules").touch()
        mocker.patch("gx.lib.workspace.repo_root", autospec=True, return_value=tmp_path)
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            return_value=_fail("fatal: bad url", argv=("git", "submodule", "update")),
        )

        with pytest.raises(typer.Exit):
            update_submodules(stashed=False)

        assert "fatal: bad url" in capsys.readouterr().err

    def test_skips_without_gitmodules(self, tmp_path, mocker):
        """Verify no git command runs when the repository has no submodules."""
        mock_git = mocker.patch("gx.lib.workspace.git", autospec=True)

        run_submodule_update(repo=tmp_path)

        mock_git.assert_not_called()
