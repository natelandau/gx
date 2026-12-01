"""Tests for GitHub CLI helpers."""

from __future__ import annotations

import pytest
from nclutils.sh import ShellCommandTimeoutError

from gx.lib.config import GxConfig
from gx.lib.github import gh_available, is_github_remote, pr_state
from tests.unit.conftest import _completed


class TestGhAvailable:
    """Tests for gh CLI availability detection."""

    def test_available_when_on_path(self, mocker):
        """Verify returns True when gh is on PATH."""
        mocker.patch("gx.lib.github.which", return_value="/usr/bin/gh")
        assert gh_available() is True

    def test_unavailable_when_not_on_path(self, mocker):
        """Verify returns False when gh is not on PATH."""
        mocker.patch("gx.lib.github.which", return_value=None)
        assert gh_available() is False


class TestIsGithubRemote:
    """Tests for GitHub remote detection."""

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("git@github.com:user/repo.git", True),
            ("https://github.com/user/repo.git", True),
            ("ssh://git@ssh.github.com:443/user/repo.git", True),
            ("git@github.com-work:user/repo.git", True),
            ("git@gitlab.com:user/repo.git", False),
            ("git@gitlab.com:mirrors/github.com-tools.git", False),
            ("https://notgithub.com/user/repo.git", False),
            ("/srv/git/github.com/repo.git", False),
            ("", False),
        ],
    )
    def test_matches_github_host(self, url, expected):
        """Verify only remotes whose host is GitHub are detected."""
        assert is_github_remote(url) is expected


class TestPrState:
    """Tests for pr_state() helper that queries gh for a branch's PR state."""

    @pytest.fixture
    def github_remote(self, mocker):
        """Make gh available and point the configured remote at GitHub."""
        mocker.patch("gx.lib.github.gh_available", autospec=True, return_value=True)
        return mocker.patch(
            "gx.lib.github.git",
            autospec=True,
            return_value=_completed(returncode=0, stdout="git@github.com:user/repo.git"),
        )

    def test_returns_none_when_gh_unavailable(self, mocker):
        """Verify None when gh CLI is not on PATH."""
        # Given gh is not available
        mocker.patch("gx.lib.github.gh_available", autospec=True, return_value=False)
        mock_run = mocker.patch("gx.lib.github.run_command", autospec=True)

        # When / Then
        assert pr_state("feature-x") is None
        mock_run.assert_not_called()

    @pytest.mark.parametrize(
        "remote_url",
        [
            _completed(returncode=0, stdout="git@gitlab.com:user/repo.git"),
            _completed(returncode=2, stderr="error: No such remote 'origin'"),
        ],
        ids=["non-github", "no-such-remote"],
    )
    def test_returns_none_without_github_remote(self, mocker, remote_url):
        """Verify None, without calling gh, when the configured remote is not on GitHub."""
        # Given a configured remote that is missing or not on GitHub
        mocker.patch("gx.lib.github.gh_available", autospec=True, return_value=True)
        mocker.patch("gx.lib.github.git", autospec=True, return_value=remote_url)
        mock_run = mocker.patch("gx.lib.github.run_command", autospec=True)

        # When / Then
        assert pr_state("feature-x") is None
        mock_run.assert_not_called()

    def test_reads_the_configured_remote(self, mocker, github_remote):
        """Verify the GitHub check uses the configured remote, not the first one listed."""
        # Given a configured remote name
        mocker.patch("gx.lib.github.config", GxConfig(remote_name="upstream"))
        mocker.patch(
            "gx.lib.github.run_command",
            autospec=True,
            return_value=_completed(returncode=0, stdout="MERGED"),
        )

        # When
        pr_state("feature-x")

        # Then
        github_remote.assert_called_once_with("remote", "get-url", "upstream")

    @pytest.mark.parametrize(
        ("gh_result", "expected"),
        [
            (_completed(returncode=0, stdout="MERGED"), "MERGED"),
            (_completed(returncode=0, stdout="OPEN"), "OPEN"),
            (_completed(returncode=0, stdout="CLOSED"), "CLOSED"),
            (_completed(returncode=0, stdout="DRAFT"), None),
            (_completed(returncode=1, stderr="no pull requests found"), None),
        ],
    )
    def test_returns_gh_state(self, mocker, github_remote, gh_result, expected):
        """Verify the PR state gh reports, or None when gh gives no known state."""
        # Given gh returns a result
        mocker.patch("gx.lib.github.run_command", autospec=True, return_value=gh_result)

        # When / Then
        assert pr_state("feature-x") == expected

    def test_returns_none_when_gh_times_out(self, mocker, github_remote):
        """Verify a gh call that times out yields None instead of crashing."""
        # Given a gh call that exceeds its timeout
        mocker.patch(
            "gx.lib.github.run_command",
            autospec=True,
            side_effect=ShellCommandTimeoutError(result=_completed(returncode=-9), timeout=15),
        )

        # When / Then
        assert pr_state("feature-x") is None
