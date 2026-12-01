"""Tests for gx git subprocess library."""

import pytest
import typer
from nclutils import pp
from nclutils.pp.constants import Verbosity
from nclutils.sh import ShellCommandTimeoutError

from gx.lib.git import (
    GIT_TIMEOUT_RETURNCODE,
    _is_read_only,
    check_git_installed,
    check_git_repo,
    get_dry_run,
    git,
    raise_on_error,
    set_dry_run,
)
from tests.unit.conftest import _completed


class TestRaiseOnError:
    """Tests for the raise_on_error helper."""

    def test_returns_result_on_success(self):
        """Verify raise_on_error returns the passed-in result when ok."""
        result = _completed(returncode=0, stdout="ok")
        assert raise_on_error(result) is result

    def test_exits_on_failure(self):
        """Verify raise_on_error raises typer.Exit on failure."""
        result = _completed(argv=("git", "push"), returncode=1, stderr="rejected")
        with pytest.raises(typer.Exit):
            raise_on_error(result)

    def test_prints_stderr(self, capsys):
        """Verify raise_on_error prints stderr."""
        result = _completed(argv=("git", "push"), returncode=1, stderr="access denied")
        with pytest.raises(typer.Exit):
            raise_on_error(result)
        assert "access denied" in capsys.readouterr().err

    def test_prints_command_when_no_stderr(self, capsys):
        """Verify raise_on_error falls back to the command line when stderr is empty."""
        result = _completed(argv=("git", "push"), returncode=128)
        with pytest.raises(typer.Exit):
            raise_on_error(result)
        assert "git push" in capsys.readouterr().err


class TestDryRunState:
    """Tests for dry-run getter/setter."""

    def test_default_dry_run_is_false(self):
        """Verify dry-run is False by default."""
        assert get_dry_run() is False

    def test_set_dry_run_true(self):
        """Verify setting dry-run to True."""
        set_dry_run(enabled=True)
        assert get_dry_run() is True

    def test_set_dry_run_false(self):
        """Verify setting dry-run back to False."""
        set_dry_run(enabled=True)
        set_dry_run(enabled=False)
        assert get_dry_run() is False


class TestReadOnlyClassification:
    """Tests for read-only command detection."""

    @pytest.mark.parametrize(
        "args",
        [
            ("status",),
            ("log", "--oneline", "-5"),
            ("diff", "--quiet"),
            ("show", "HEAD"),
            ("rev-parse", "--is-inside-work-tree"),
            ("remote",),
            ("remote", "-v"),
            ("remote", "get-url", "origin"),
            ("config", "--get", "user.name"),
            ("ls-files",),
            ("describe", "--tags"),
        ],
    )
    def test_read_only_commands(self, args: tuple[str, ...]):
        """Verify known read-only commands are classified correctly."""
        assert _is_read_only(args) is True

    @pytest.mark.parametrize(
        "args",
        [
            ("push", "origin", "main"),
            ("pull",),
            ("merge", "feature"),
            ("commit", "-m", "msg"),
            ("checkout", "-b", "new"),
            ("branch", "-d", "old"),
            ("tag", "v1.0"),
            ("stash", "pop"),
            ("reset", "--hard"),
            ("rebase", "main"),
            ("remote", "add", "upstream", "https://example.com/repo.git"),
            ("remote", "set-url", "origin", "https://example.com/repo.git"),
            ("config", "user.name", "someone"),
            ("config", "--unset", "user.name"),
            ("symbolic-ref", "HEAD", "refs/heads/main"),
            ("stash",),
        ],
    )
    def test_mutating_commands(self, args: tuple[str, ...]):
        """Verify mutating commands are classified correctly."""
        assert _is_read_only(args) is False

    def test_empty_args(self):
        """Verify empty args are classified as mutating (safe default)."""
        assert _is_read_only(()) is False

    @pytest.mark.parametrize(
        "args",
        [
            ("branch", "--merged"),
            ("branch", "--merged", "main"),
            ("branch", "-vv"),
            ("branch", "--list"),
            ("branch", "-l"),
            ("branch", "-a"),
            ("branch", "-r"),
            ("worktree", "list"),
            ("worktree", "list", "--porcelain"),
            ("merge-base", "main", "feature"),
            ("for-each-ref", "refs/heads"),
            ("rev-list", "--count", "main..feature"),
        ],
    )
    def test_compound_read_only_commands(self, args: tuple[str, ...]):
        """Verify compound and new simple read-only commands are classified correctly."""
        assert _is_read_only(args) is True

    @pytest.mark.parametrize(
        "args",
        [
            ("branch", "-d", "old"),
            ("branch", "-D", "old"),
            ("branch", "new-branch"),
            ("worktree", "add", ".worktrees/feat", "-b", "feat"),
            ("worktree", "remove", ".worktrees/feat"),
            ("worktree", "prune"),
            ("branch", "-r", "-d", "origin/old"),
            ("branch", "-a", "--delete", "old"),
            ("branch", "--list", "--set-upstream-to=origin/main"),
        ],
    )
    def test_compound_mutating_commands(self, args: tuple[str, ...]):
        """Verify compound mutating commands are classified correctly."""
        assert _is_read_only(args) is False


class TestGitFunction:
    """Tests for the git() function."""

    def test_successful_command(self, mocker):
        """Verify git() returns the CompletedCommand with captured output."""
        # Given a mocked run_command that succeeds
        mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "status"), returncode=0, stdout="on branch main"),
        )

        # When running a git command
        result = git("status")

        # Then the result captures the output
        assert result.ok is True
        assert result.stdout == "on branch main"
        assert result.argv == ("git", "status")

    def test_failed_command(self, mocker):
        """Verify git() captures non-zero exit codes."""
        # Given a mocked run_command that fails
        mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "push"), returncode=1, stderr="rejected"),
        )

        # When running a git command
        result = git("push", "origin", "main")

        # Then the result captures the failure
        assert result.ok is False
        assert result.stderr == "rejected"

    def test_passes_timeout(self, mocker):
        """Verify git() passes timeout to run_command."""
        # Given a mocked run_command
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "status")),
        )

        # When running with a custom timeout
        git("status", timeout=60)

        # Then run_command receives the timeout
        _, kwargs = mock_run.call_args
        assert kwargs["timeout"] == 60

    def test_default_timeout(self, mocker):
        """Verify git() uses 30 second default timeout."""
        # Given a mocked run_command
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "status")),
        )

        # When running without explicit timeout
        git("status")

        # Then run_command receives 30s timeout
        _, kwargs = mock_run.call_args
        assert kwargs["timeout"] == 30

    def test_timeout_returns_failed_result(self, mocker):
        """Verify a timed-out command becomes a failed result instead of raising."""
        # Given run_command times out after git wrote some stderr
        partial = _completed(argv=("git", "push"), returncode=-9, stderr="Enumerating objects")
        mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            side_effect=ShellCommandTimeoutError(result=partial, timeout=5),
        )

        # When running the command
        result = git("push", timeout=5)

        # Then the failure carries the partial output and a timeout message
        assert result.ok is False
        assert result.returncode == GIT_TIMEOUT_RETURNCODE
        assert "Enumerating objects" in result.stderr
        assert "timed out after 5s" in result.stderr

    def test_dry_run_skips_mutating_command(self):
        """Verify dry-run returns synthetic result for mutating commands."""
        # Given dry-run is active
        set_dry_run(enabled=True)

        # When running a mutating command
        result = git("push", "origin", "main")

        # Then a synthetic success result is returned without calling subprocess
        assert result.ok is True
        assert result.stdout == ""
        assert result.stderr == ""
        assert result.argv == ("git", "push", "origin", "main")

    def test_dry_run_executes_read_only_command(self, mocker):
        """Verify dry-run still executes read-only commands."""
        # Given dry-run is active
        set_dry_run(enabled=True)

        # Given a mocked run_command
        mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "status"), returncode=0, stdout="on branch main"),
        )

        # When running a read-only command
        result = git("status")

        # Then the command is actually executed
        assert result.stdout == "on branch main"

    def test_dry_run_executes_command_marked_run_in_dry_run(self, mocker):
        """Verify dry-run executes a mutating command passed run_in_dry_run=True."""
        # Given dry-run is active
        set_dry_run(enabled=True)

        # Given a mocked run_command
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "fetch", "origin"), returncode=0),
        )

        # When running fetch marked to run in dry-run
        git("fetch", "origin", run_in_dry_run=True)

        # Then the command is actually executed
        mock_run.assert_called_once()
        assert mock_run.call_args.args[0] == ["git", "fetch", "origin"]

    def test_dry_run_calls_dryrun_helper(self, mocker):
        """Verify dry-run uses dryrun() helper for skipped commands."""
        # Given dry-run is active
        set_dry_run(enabled=True)

        # Given pp.dryrun() is mocked
        mock_dryrun = mocker.patch.object(pp, "dryrun", autospec=True)

        # When running a mutating command
        git("push", "origin", "main")

        # Then pp.dryrun() is called with the command string
        mock_dryrun.assert_called_once_with("git push origin main")

    def test_dry_run_no_doubling_at_debug_verbosity(self, capsys):
        """Verify skipped command is printed exactly once with -v."""
        # Given dry-run is active and verbosity is DEBUG
        set_dry_run(enabled=True)
        pp.configure(verbosity=Verbosity.DEBUG)

        # When running a mutating command
        git("push", "origin", "main")

        # Then the command string appears exactly once in stdout
        captured = capsys.readouterr()
        assert captured.out.count("git push origin main") == 1

    def test_trace_passes_stream_true(self, mocker):
        """Verify git() asks run_command to stream output at TRACE verbosity."""
        # Given verbosity is TRACE
        pp.configure(verbosity=Verbosity.TRACE)

        # Given a mocked run_command
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "log")),
        )

        # When running a command
        git("log", "--oneline")

        # Then run_command is told to stream
        _, kwargs = mock_run.call_args
        assert kwargs["stream"] is True

    def test_info_passes_stream_false(self, mocker):
        """Verify git() does not stream at INFO verbosity."""
        # Given verbosity is INFO (default)
        pp.configure(verbosity=Verbosity.INFO)

        # Given a mocked run_command
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "log")),
        )

        # When running a command
        git("log", "--oneline")

        # Then run_command is not told to stream
        _, kwargs = mock_run.call_args
        assert kwargs["stream"] is False


class TestGitCwd:
    """Tests for the cwd parameter on git()."""

    def test_git_passes_cwd_to_subprocess(self, mocker, tmp_path):
        """Verify git() passes cwd to run_command when provided."""
        # Given
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "status")),
        )

        # When
        git("status", cwd=tmp_path)

        # Then
        _, kwargs = mock_run.call_args
        assert kwargs["cwd"] == tmp_path

    def test_git_cwd_defaults_to_none(self, mocker):
        """Verify git() does not pass cwd when not provided."""
        # Given
        mock_run = mocker.patch(
            "gx.lib.git.run_command",
            autospec=True,
            return_value=_completed(argv=("git", "status")),
        )

        # When
        git("status")

        # Then
        _, kwargs = mock_run.call_args
        assert kwargs.get("cwd") is None


class TestCheckGitRepo:
    """Tests for check_git_repo()."""

    def test_succeeds_in_git_repo(self, mocker):
        """Verify check_git_repo() passes when inside a git repo."""
        mocker.patch("gx.lib.git.is_git_repo", autospec=True, return_value=True)
        check_git_repo()

    def test_exits_outside_git_repo(self, mocker):
        """Verify check_git_repo() raises typer.Exit outside a git repo."""
        mocker.patch("gx.lib.git.is_git_repo", autospec=True, return_value=False)
        with pytest.raises(typer.Exit):
            check_git_repo()

    def test_prints_error_outside_git_repo(self, mocker, capsys):
        """Verify check_git_repo() prints error message outside a git repo."""
        mocker.patch("gx.lib.git.is_git_repo", autospec=True, return_value=False)
        with pytest.raises(typer.Exit):
            check_git_repo()
        assert "Not a git repository" in capsys.readouterr().err


class TestCheckGitInstalled:
    """Tests for check_git_installed()."""

    def test_passes_when_git_found(self, mocker):
        """Verify check_git_installed() passes when git is on PATH."""
        # Given git is found on PATH
        mocker.patch("gx.lib.git.is_git_installed", autospec=True, return_value=True)

        # When checking for git
        # Then no exception is raised
        check_git_installed()

    def test_exits_when_git_not_found(self, mocker):
        """Verify check_git_installed() raises typer.Exit when git is missing."""
        # Given git is not found on PATH
        mocker.patch("gx.lib.git.is_git_installed", autospec=True, return_value=False)

        # When checking for git
        # Then typer.Exit is raised
        with pytest.raises(typer.Exit):
            check_git_installed()

    def test_prints_error_when_git_not_found(self, mocker, capsys):
        """Verify check_git_installed() prints error message when git is missing."""
        # Given git is not found on PATH
        mocker.patch("gx.lib.git.is_git_installed", autospec=True, return_value=False)

        # When checking for git
        with pytest.raises(typer.Exit):
            check_git_installed()

        # Then an error message is printed
        captured = capsys.readouterr()
        assert "git is not installed" in captured.err
