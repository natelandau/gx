"""Integration tests for gx CLI."""

import logging

import pytest
from nclutils import pp
from typer.testing import CliRunner

from gx import __version__
from gx.cli import app
from gx.lib.git import get_dry_run
from tests.conftest import _run_git, create_tmp_branch, create_tmp_commit

runner = CliRunner()


class TestVerbosityFlag:
    """Tests for -v/--verbose flag wiring."""

    def test_default_verbosity_is_info(self, tmp_git_repo):
        """Verify no flags results in INFO verbosity."""
        result = runner.invoke(app, ["pull", "-n"])
        assert result.exit_code == 0
        assert pp.get_default().verbosity.value == 0

    def test_single_v_sets_debug(self, tmp_git_repo):
        """Verify -v sets DEBUG verbosity."""
        result = runner.invoke(app, ["-v", "pull", "-n"])
        assert result.exit_code == 0
        assert pp.get_default().verbosity.value == 1

    def test_double_v_sets_trace(self, tmp_git_repo):
        """Verify -vv sets TRACE verbosity."""
        result = runner.invoke(app, ["-vv", "pull", "-n"])
        assert result.exit_code == 0
        assert pp.get_default().verbosity.value == 2

    def test_verbose_long_form(self, tmp_git_repo):
        """Verify --verbose sets DEBUG verbosity."""
        result = runner.invoke(app, ["--verbose", "pull", "-n"])
        assert result.exit_code == 0
        assert pp.get_default().verbosity.value == 1

    @pytest.mark.parametrize("args", [["pull", "-v", "-n"], ["status", "-v"]])
    def test_v_after_subcommand(self, tmp_git_repo, args):
        """Verify -v works after the subcommand name."""
        result = runner.invoke(app, args)
        assert result.exit_code == 0
        assert pp.get_default().verbosity.value == 1
        assert logging.getLogger("nclutils").level == logging.DEBUG

    def test_vv_after_subcommand(self, tmp_git_repo):
        """Verify -vv works after the subcommand name."""
        runner.invoke(app, ["pull", "-vv", "-n"])
        assert pp.get_default().verbosity.value == 2


class TestVersionFlag:
    """Tests for --version/-V flag."""

    def test_version_long_flag(self):
        """Verify --version prints version and exits."""
        result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert result.output.strip() == f"gx {__version__}"

    def test_version_short_flag(self):
        """Verify -V prints version and exits."""
        result = runner.invoke(app, ["-V"])
        assert result.exit_code == 0
        assert result.output.strip() == f"gx {__version__}"


class TestHelpOutput:
    """Tests for help text output."""

    def test_help_flag(self):
        """Verify --help flag prints help text."""
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "push" in result.output
        assert "status" in result.output


class TestDryRunFlag:
    """Tests for --dry-run/-n flag wiring."""

    def test_default_dry_run_is_false(self, tmp_git_repo):
        """Verify no flags results in dry-run False."""
        result = runner.invoke(app, ["status"])
        assert result.exit_code == 0
        assert get_dry_run() is False

    def test_dry_run_long_form(self, tmp_git_repo):
        """Verify --dry-run sets dry-run True."""
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "test work")
        result = runner.invoke(app, ["push", "--dry-run"])
        assert result.exit_code == 0
        assert get_dry_run() is True

    def test_dry_run_short_form(self, tmp_git_repo):
        """Verify -n sets dry-run True."""
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "test work")
        result = runner.invoke(app, ["push", "-n"])
        assert result.exit_code == 0
        assert get_dry_run() is True

    def test_dry_run_on_pull(self, tmp_git_repo):
        """Verify --dry-run works on pull subcommand."""
        runner.invoke(app, ["pull", "--dry-run"])
        assert get_dry_run() is True

    def test_dry_run_on_feat(self, tmp_git_repo):
        """Verify --dry-run works on feat subcommand."""
        result = runner.invoke(app, ["feat", "--dry-run"])
        assert result.exit_code == 0
        assert get_dry_run() is True

    def test_dry_run_on_clean(self, tmp_git_repo):
        """Verify --dry-run works on clean subcommand."""
        result = runner.invoke(app, ["clean", "--dry-run"])
        assert result.exit_code == 0
        assert get_dry_run() is True


@pytest.mark.parametrize(
    "args", [["status"], ["info"], ["clean", "-n"], ["done", "-n"], ["done", "-f"]]
)
def test_default_branch_without_local_branch(tmp_git_repo, mocker, args):
    """Verify commands compare against the remote default branch when no local copy exists."""
    # Given origin/HEAD names main, and the local main branch was deleted
    mocker.patch("gx.commands.done.Confirm.ask", autospec=True, return_value=True)
    mocker.patch("gx.commands.done.pr_state", autospec=True, return_value=None)
    _run_git("remote", "set-head", "origin", "main", cwd=tmp_git_repo)
    create_tmp_branch(tmp_git_repo, "feat/work")
    create_tmp_commit(tmp_git_repo, "work")
    _run_git("branch", "-D", "main", cwd=tmp_git_repo)

    # When
    result = runner.invoke(app, args)

    # Then
    assert result.exit_code == 0, result.output


def test_integrate_registered() -> None:
    """Verify the integrate command shows in help."""
    # When asking for help
    result = runner.invoke(app, ["-h"])
    # Then integrate is listed
    assert "integrate" in result.output


def test_int_alias_registered() -> None:
    """Verify the int alias routes to the integrate command."""
    # When invoking the int alias with help
    result = runner.invoke(app, ["int", "-h"])
    # Then the alias succeeds and shows integrate-specific help
    assert result.exit_code == 0
    assert "reconcile" in result.output.lower()


def test_clean_shows_help():
    """Verify clean command is registered and shows help."""
    result = runner.invoke(app, ["clean", "--help"])
    assert result.exit_code == 0
    assert "Remove branches and worktrees" in result.output


def test_done_shows_help():
    """Verify done command is registered and shows help."""
    result = runner.invoke(app, ["done", "--help"])
    assert result.exit_code == 0
    assert "Switch back to the default branch" in result.output


def test_dry_run_on_done(tmp_git_repo):
    """Verify --dry-run works on done subcommand."""
    runner.invoke(app, ["done", "--dry-run"])
    assert get_dry_run() is True


class TestDryRunOutput:
    """Tests for dry-run output content."""

    def test_dry_run_push_shows_dryrun_prefix(self, tmp_git_repo):
        """Verify dry-run push output contains the dry-run prefix."""
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "test work")
        result = runner.invoke(app, ["push", "-n"])
        assert "[dry-run]" in result.output
        assert "git push" in result.output
