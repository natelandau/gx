"""Tests for LogPanel and LogEntry."""

from __future__ import annotations

from io import StringIO
from typing import TYPE_CHECKING

import pytest
from rich.console import Console

from gx.lib.config import GxConfig
from gx.lib.log_panel import LogPanel, _parse_entries, _remote_head_ref
from gx.lib.refs import GITHUB_GLYPH, GITLAB_GLYPH, REMOTE_FALLBACK

if TYPE_CHECKING:
    from unittest.mock import MagicMock

REMOTES = frozenset({"origin", "upstream"})


class TestParseLogEntries:
    """Tests for parsing git log output into LogEntry objects."""

    def test_parses_default_format(self):
        """Verify parsing of SOH/null-delimited format without body."""
        # Given
        raw = (
            "\x019c96da2\x003 days ago\x00bump release\x00Nate Landau\x00HEAD -> main, origin/main"
            "\x01cdd86d0\x003 days ago\x00add version flag\x00Nate Landau\x00"
        )
        # When
        entries = _parse_entries(raw, has_body=False, remotes=REMOTES)
        # Then
        assert len(entries) == 2
        assert entries[0].sha == "9c96da2"
        assert entries[0].relative_time == "3 days ago"
        assert entries[0].subject == "bump release"
        assert entries[0].author == "Nate Landau"
        assert entries[0].branches == ("main",)
        assert entries[0].tags == ()
        assert entries[0].is_head is True
        assert entries[0].body == ""
        assert entries[1].sha == "cdd86d0"
        assert entries[1].branches == ()
        assert entries[1].tags == ()
        assert entries[1].is_head is False

    def test_parses_tags(self):
        """Verify tag refs are parsed into tags list."""
        # Given
        raw = "\x01abc1234\x002 hours ago\x00bump\x00Author\x00tag: v1.0, tag: v1.0.1"
        # When
        entries = _parse_entries(raw, has_body=False, remotes=frozenset())
        # Then
        assert entries[0].tags == ("v1.0", "v1.0.1")
        assert entries[0].branches == ()

    def test_parses_branches_with_slashes(self):
        """Verify local branches with slashes are not treated as remotes."""
        # Given
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00feat/my-feature"
        # When
        entries = _parse_entries(raw, has_body=False, remotes=frozenset())
        # Then
        assert entries[0].branches == ("feat/my-feature",)

    def test_filters_out_remotes(self):
        """Verify remote refs are excluded."""
        # Given
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00main, origin/main, upstream/main"
        # When
        entries = _parse_entries(raw, has_body=False, remotes=REMOTES)
        # Then
        assert entries[0].branches == ("main",)
        assert "origin/main" not in entries[0].branches
        assert "upstream/main" not in entries[0].branches

    def test_filters_out_head(self):
        """Verify HEAD and HEAD -> branch are excluded from branches list."""
        # Given
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00HEAD -> main, HEAD"
        # When
        entries = _parse_entries(raw, has_body=False, remotes=frozenset())
        # Then
        assert entries[0].branches == ("main",)
        assert entries[0].is_head is True

    def test_parses_full_format_with_body(self):
        """Verify parsing of format with multi-line commit body."""
        # Given
        raw = (
            "\x019c96da2\x003 days ago\x00bump release\x00Nate\x00HEAD -> main\x00"
            "Line one\nLine two\n"
            "\x01cdd86d0\x003 days ago\x00add flag\x00Nate\x00\x00"
        )
        # When
        entries = _parse_entries(raw, has_body=True, remotes=frozenset())
        # Then
        assert len(entries) == 2
        assert entries[0].body == "Line one\nLine two"
        assert entries[1].body == ""

    def test_empty_output(self):
        """Verify empty list for empty git output."""
        # When
        entries = _parse_entries("", has_body=False, remotes=frozenset())
        # Then
        assert entries == []

    def test_flags_remote_head(self):
        """Verify the commit matching the remote default ref is flagged."""
        # Given a commit decorated with the remote default branch
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00main, origin/main"
        # When parsing with that ref as the remote default
        entries = _parse_entries(
            raw, has_body=False, remote_default_ref="origin/main", remotes=REMOTES
        )
        # Then the commit is flagged as the remote head, remote ref still hidden
        assert entries[0].is_remote_head is True
        assert entries[0].branches == ("main",)

    def test_non_default_remote_not_flagged(self):
        """Verify a remote ref other than the default does not flag remote head."""
        # Given a commit decorated only with a non-default remote ref
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00upstream/main"
        # When parsing with a different ref as the remote default
        entries = _parse_entries(
            raw, has_body=False, remote_default_ref="origin/main", remotes=REMOTES
        )
        # Then the commit is not flagged
        assert entries[0].is_remote_head is False

    def test_collects_remote_branches(self):
        """Verify remote refs are collected as full remote/branch names."""
        # Given a commit decorated with several remote branches
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00main, origin/main, upstream/feature"
        # When parsing
        entries = _parse_entries(raw, has_body=False, remotes=REMOTES)
        # Then remote refs land in remote_branches, local stays in branches
        assert entries[0].remote_branches == ("origin/main", "upstream/feature")
        assert entries[0].branches == ("main",)

    def test_excludes_symbolic_remote_head(self):
        """Verify symbolic remote HEAD aliases (origin/HEAD) are not collected."""
        # Given a commit decorated with a remote branch and its HEAD alias
        raw = "\x01abc1234\x002 hours ago\x00fix\x00Author\x00origin/main, origin/HEAD"
        # When parsing
        entries = _parse_entries(raw, has_body=False, remotes=REMOTES)
        # Then the symbolic HEAD alias is dropped
        assert entries[0].remote_branches == ("origin/main",)


class TestLogPanelRender:
    """Tests for LogPanel rendering output."""

    @pytest.fixture(autouse=True)
    def read_remotes_mock(self, mocker) -> MagicMock:
        """Stub the remote lookup so render never reaches real git."""
        return mocker.patch(
            "gx.lib.log_panel.read_remotes",
            autospec=True,
            return_value={
                "origin": "git@github.com:a/b.git",
                "upstream": "https://example.com/b.git",
            },
        )

    def test_renders_sha_and_subject(self, mocker):
        """Verify panel output contains SHA and subject text."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump release\x00Nate\x00",
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert "9c96da2" in output
        assert "bump release" in output

    def test_renders_branch_badge(self, mocker):
        """Verify branch names appear in panel output."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00HEAD -> main",
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert "main" in output

    def test_renders_pull_request_ref_as_branch_badge(self, mocker):
        """Verify a refs/pull decoration still shows as a branch badge."""
        # Given a commit decorated with a pull request ref
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00refs/pull/1/head",
            ),
        )
        # When
        panel = LogPanel(count=5).render()
        # Then
        buf = StringIO()
        Console(file=buf, width=120).print(panel)
        assert "refs/pull/1/head" in buf.getvalue()

    def test_slash_remote_gets_its_own_glyph(self, mocker, read_remotes_mock):
        """Verify a remote named with a slash is matched whole for the glyph lookup."""
        # Given remotes "team" (generic host) and "team/fork" (GitLab)
        read_remotes_mock.return_value = {
            "team": "https://example.com/t.git",
            "team/fork": "git@gitlab.com:a/b.git",
        }
        mocker.patch("gx.lib.log_panel._remote_head_ref", autospec=True, return_value=(None, ""))
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout=(
                    "\x019c96da2\x002 days ago\x00bump\x00Nate\x00team/fork/main, team/fork/HEAD"
                    "\x01cdd86d0\x003 days ago\x00feat\x00Nate\x00team/dev"
                ),
            ),
        )
        # When
        panel = LogPanel(count=5).render()
        # Then the GitLab glyph labels team/fork/main, and team/fork/HEAD is dropped
        buf = StringIO()
        Console(file=buf, width=200).print(panel)
        output = buf.getvalue()
        assert f"{GITLAB_GLYPH} team/fork/main" in output
        assert "team/fork/HEAD" not in output
        assert "team/dev" in output

    def test_renders_tag_badge(self, mocker):
        """Verify tag names appear with icon in panel output."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00tag: v1.0",
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert "v1.0" in output
        assert "\U0001f3f7" in output  # 🏷

    def test_renders_remote_head_badge(self, mocker):
        """Verify the host glyph appears for the remote default branch commit."""
        # Given a remote resolving to origin/main with the GitHub glyph
        mocker.patch(
            "gx.lib.log_panel._remote_head_ref",
            autospec=True,
            return_value=("origin/main", GITHUB_GLYPH),
        )
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00HEAD -> main, origin/main",
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert GITHUB_GLYPH in output

    def test_single_remote_branch_shows_icon_not_label(self, mocker):
        """Verify a lone remote default branch stays icon-only with no text label."""
        # Given a single remote branch in the log
        mocker.patch(
            "gx.lib.log_panel._remote_head_ref",
            autospec=True,
            return_value=("origin/main", GITHUB_GLYPH),
        )
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00HEAD -> main, origin/main",
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then the icon shows but the remote ref name does not
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert GITHUB_GLYPH in output
        assert "origin/main" not in output

    def test_renders_labeled_remote_badges(self, mocker):
        """Verify each remote branch renders a labeled badge when several exist."""
        # Given two commits carrying different remote branches
        mocker.patch(
            "gx.lib.log_panel._remote_head_ref",
            autospec=True,
            return_value=("origin/main", GITHUB_GLYPH),
        )
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout=(
                    "\x019c96da2\x002 days ago\x00bump\x00Nate\x00HEAD -> main, origin/main"
                    "\x01cdd86d0\x003 days ago\x00feat\x00Nate\x00upstream/feature"
                ),
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then both refs render with their full remote/branch label
        buf = StringIO()
        console = Console(file=buf, width=200)
        console.print(panel)
        output = buf.getvalue()
        assert "origin/main" in output
        assert "upstream/feature" in output

    def test_remote_badge_uses_ascii_fallback_when_disabled(self, mocker):
        """Verify the remote badge renders an ASCII token when nerd fonts are off."""
        # Given nerd fonts disabled and a single remote default branch
        mocker.patch("gx.lib.refs.config", GxConfig(nerd_font=False))
        mocker.patch(
            "gx.lib.log_panel._remote_head_ref",
            autospec=True,
            return_value=("origin/main", REMOTE_FALLBACK),
        )
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00HEAD -> main, origin/main",
            ),
        )
        panel_obj = LogPanel(count=5)
        # When
        panel = panel_obj.render()
        # Then the ASCII symbol shows and no Private-Use-Area glyph leaks through
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert REMOTE_FALLBACK in output
        assert GITHUB_GLYPH not in output

    def test_renders_body_when_enabled(self, mocker):
        """Verify commit body appears when show_body is True."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00\x00Detailed body",
            ),
        )
        panel_obj = LogPanel(count=5, show_body=True)
        # When
        panel = panel_obj.render()
        # Then
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert "Detailed body" in output

    def test_returns_none_on_no_commits(self, mocker):
        """Verify None when git returns no output."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(success=True, stdout=""),
        )
        panel_obj = LogPanel(count=5)
        # When
        result = panel_obj.render()
        # Then
        assert result is None

    def test_returns_none_on_git_failure(self, mocker):
        """Verify None when git command fails."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(ok=False, stdout="", stderr="fatal: bad revision"),
        )
        panel_obj = LogPanel(count=5)
        # When
        result = panel_obj.render()
        # Then
        assert result is None

    def test_custom_title(self, mocker):
        """Verify panel uses custom title."""
        # Given
        mocker.patch(
            "gx.lib.log_panel.git",
            autospec=True,
            return_value=mocker.Mock(
                success=True,
                stdout="\x019c96da2\x003 days ago\x00bump\x00Nate\x00",
            ),
        )
        panel_obj = LogPanel(count=5, title="My Log")
        # When
        panel = panel_obj.render()
        # Then
        buf = StringIO()
        console = Console(file=buf, width=120)
        console.print(panel)
        output = buf.getvalue()
        assert "My Log" in output


class TestRemoteHeadRef:
    """Choosing the remote whose default branch gets the icon-only badge."""

    def test_prefers_origin_over_earlier_sorted_remote(self, mocker):
        """Verify origin wins over a remote that sorts before it."""
        # Given remotes "fork" and "origin", with both advertising a default branch
        mocker.patch(
            "gx.lib.log_panel.remote_default_branch",
            autospec=True,
            side_effect=lambda remote: {"fork": "dev", "origin": "main"}[remote],
        )
        remotes = {"fork": "https://example.com/f.git", "origin": "git@github.com:a/b.git"}

        # When / Then
        assert _remote_head_ref(remotes)[0] == "origin/main"

    def test_falls_back_to_a_remote_with_a_resolved_head(self, mocker):
        """Verify a remote whose HEAD is unset is skipped for one that resolves."""
        # Given origin with no HEAD symref and an upstream that has one
        mocker.patch(
            "gx.lib.log_panel.remote_default_branch",
            autospec=True,
            side_effect=lambda remote: {"origin": None, "upstream": "main"}[remote],
        )
        remotes = {"origin": "git@github.com:a/b.git", "upstream": "https://example.com/b.git"}

        # When / Then
        assert _remote_head_ref(remotes)[0] == "upstream/main"
