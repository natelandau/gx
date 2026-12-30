"""Run git commands with dry-run and verbosity-aware streaming.

Provides the shared ``git()`` invocation and the ``raise_on_error()`` helper that
gx commands use instead of calling ``subprocess`` or ``run_command`` directly.

Usage:
    check_git_repo()
    raise_on_error(git("push", "origin", "main"))

    # git diff --quiet returns 1 specifically to signal "changes present" -- not an
    # error, so inspect the returncode rather than checking .ok.
    result = git("diff", "--quiet")
    if result.returncode == 1:
        info("Working tree has changes")
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import typer
from nclutils import pp
from nclutils.git import is_git_installed, is_git_repo
from nclutils.pp.constants import Verbosity
from nclutils.sh import CompletedCommand, ShellCommandTimeoutError, run_command

from gx.constants import (
    MUTATING_GIT_COMPOUND_FLAGS,
    READ_ONLY_BARE_GIT_COMMANDS,
    READ_ONLY_GIT_COMMANDS,
    READ_ONLY_GIT_COMPOUND_COMMANDS,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from nclutils.sh import OutputLine

    from gx.lib.errors import SyncError

# Matches coreutils `timeout`, so a killed command reads as a timeout rather than a git error
GIT_TIMEOUT_RETURNCODE = 124

READ_ONLY_GIT_TIMEOUT_SECONDS = 30

_dry_run: bool = False


def set_dry_run(*, enabled: bool) -> None:
    """Set the global dry-run mode."""
    global _dry_run  # noqa: PLW0603
    _dry_run = enabled


def get_dry_run() -> bool:
    """Return whether dry-run mode is active."""
    return _dry_run


def _is_read_only(args: tuple[str, ...]) -> bool:
    """Return True if the git subcommand is read-only.

    Supports simple commands (always read-only like `status`, `log`), bare listing
    commands (`remote`), and compound commands (read-only only with specific
    subcommands/flags like `branch --merged`, but not `branch -d` or `branch -r -d`).
    """
    if not args:
        return False

    cmd = args[0]

    if cmd in READ_ONLY_GIT_COMMANDS:
        return True

    if len(args) == 1:
        return cmd in READ_ONLY_BARE_GIT_COMMANDS

    if args[1] not in READ_ONLY_GIT_COMPOUND_COMMANDS.get(cmd, frozenset()):
        return False

    mutating_flags = MUTATING_GIT_COMPOUND_FLAGS.get(cmd, frozenset())
    return not any(arg.split("=", 1)[0] in mutating_flags for arg in args[2:])


def git(
    *args: str,
    cwd: Path | None = None,
    run_in_dry_run: bool = False,
    on_line: Callable[[OutputLine], None] | None = None,
) -> CompletedCommand:
    """Execute a git command and return the nclutils :class:`CompletedCommand`.

    With -vv, stream output to the terminal as it arrives instead of buffering.
    In dry-run mode, mutating commands are skipped and a synthetic success result
    is returned; read-only commands always execute. A read-only command that runs
    longer than READ_ONLY_GIT_TIMEOUT_SECONDS is killed and returned as a failed result so callers
    report it like any other git failure. Mutating commands have no timeout,
    because hooks, network transfers, and large checkouts have no predictable
    duration.

    Args:
        *args: Git subcommand and arguments (e.g., "push", "origin", "main").
        cwd: Working directory for the command. Defaults to None (uses process cwd).
        run_in_dry_run: Execute even in dry-run mode. Use for a command such as
            `fetch` that changes only remote-tracking refs, or one that writes only
            objects no ref points at, so a dry-run preview reads the same state a real
            run would. Defaults to False.
        on_line: Called with each line of output as it arrives, from a background thread,
            for example to show progress. Not called with -vv, which already shows every
            line, or for a command that dry-run mode skips. Defaults to None.
    """
    argv = ("git", *args)
    read_only = _is_read_only(args)

    if _dry_run and not run_in_dry_run and not read_only:
        pp.dryrun(" ".join(argv))
        return CompletedCommand(
            argv=argv, returncode=0, stdout="", stderr="", duration=0.0, cwd=cwd
        )

    stream = pp.get_default().verbosity >= Verbosity.TRACE

    try:
        return run_command(
            list(argv),
            timeout=READ_ONLY_GIT_TIMEOUT_SECONDS if read_only else None,
            cwd=cwd,
            check=False,
            stream=stream,
            on_line=None if stream else on_line,
        )
    except ShellCommandTimeoutError as e:
        partial = e.result
        stderr = "\n".join(
            filter(None, [partial.stderr, f"{partial.command_line} timed out after {e.timeout}s"])
        )
        return CompletedCommand(
            argv=partial.argv,
            returncode=GIT_TIMEOUT_RETURNCODE,
            stdout=partial.stdout,
            stderr=stderr,
            duration=partial.duration,
            cwd=partial.cwd,
        )


def raise_on_error(result: CompletedCommand) -> CompletedCommand:
    """Print stderr and exit if a CompletedCommand failed; otherwise return it.

    Use to bail on a single command without writing a manual if/error/exit at every
    call site. Returns the passed-in result so it can be chained.

    Raises:
        typer.Exit: When ``result.ok`` is False.
    """
    if not result.ok:
        pp.error(result.stderr or f"Command failed: {result.command_line}")
        raise typer.Exit(1)
    return result


def _repo_label(repo: Path | None) -> str:
    """Name a repository in an error message, so a failure in the process folder still says where."""
    return "current folder" if repo is None else str(repo)


def check_result(
    result: CompletedCommand,
    error_cls: type[SyncError],
    *,
    repo: Path | None,
    stderr: str | None = None,
) -> None:
    """Raise a typed sync error when a git command failed, so engine code needs no if/raise.

    The message names the command, the repository, and the exit code against the expected 0.

    Args:
        result: The finished git command.
        error_cls: The error to raise on failure.
        repo: Repository the command ran in. None means the current folder.
        stderr: Text to store as the error's stderr. Defaults to None, which uses git's stderr.

    Raises:
        SyncError: The given `error_cls`, when `result` failed.
    """
    if result.ok:
        return
    msg = (
        f"'{result.command_line}' failed in {_repo_label(repo)}: "
        f"expected exit code 0, got {result.returncode}"
    )
    raise error_cls(msg, stderr=result.stderr if stderr is None else stderr)


def repo_root() -> Path:
    """Return the repository root path.

    Raises:
        typer.Exit: If not inside a git repository.
    """
    result = raise_on_error(git("rev-parse", "--show-toplevel"))
    return Path(result.stdout)


def check_git_installed() -> None:
    """Bail with a friendly error if git is not installed."""
    if not is_git_installed():
        pp.error("git is not installed or not found in PATH.")
        raise typer.Exit(1)


def check_git_repo() -> None:
    """Bail with a friendly error if not inside a git repository."""
    if not is_git_repo():
        pp.error("Not a git repository.")
        raise typer.Exit(1)
