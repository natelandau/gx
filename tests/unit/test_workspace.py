"""Tests for gx.lib.workspace primitives."""

from __future__ import annotations

import pytest
import typer
from nclutils.sh import CompletedCommand

from gx.lib.workspace import has_submodules, rollback, stash_if_dirty

from .conftest import _ok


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


class TestStashIfDirty:
    """Tests for the stash_if_dirty helper function."""

    @pytest.mark.parametrize(
        ("tip_after", "expected"),
        [("new-stash", True), ("older-stash", False)],
        ids=["stash-created", "nothing-stashed"],
    )
    def test_reports_whether_a_stash_entry_was_created(self, mocker, tip_after, expected):
        """Verify a dirty tree counts as stashed only when git created a stash entry."""
        # Given a dirty tree, an existing stash entry, and a stash that may save nothing
        mocker.patch("gx.lib.workspace.is_dirty", autospec=True, return_value=True)
        mocker.patch(
            "gx.lib.workspace.git",
            autospec=True,
            side_effect=[_ok(stdout="older-stash"), _ok(), _ok(stdout=tip_after)],
        )

        # When / Then
        assert stash_if_dirty() is expected
