"""Update subcommand for gx."""

from __future__ import annotations

import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from nclutils.git import NotARepoError
from nclutils.sh import ShellCommandError

from gx.lib.config import config
from gx.lib.errors import SyncError
from gx.lib.git import set_dry_run
from gx.lib.nclutils_logging import set_verbosity
from gx.lib.options import DRY_RUN_OPTION, VERBOSE_OPTION
from gx.lib.update import (
    FETCHED_DETAIL,
    RepoOutcome,
    RepoResult,
    failed_result,
    failure_line,
    fetch_target,
    find_repositories,
    resolve_target,
    update_repository,
    update_strategy,
)
from gx.lib.update_report import UpdateReporter, display_path

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from gx.lib.sync import Strategy
    from gx.lib.update import UpdateTarget

MISSING_FOLDER_MESSAGE = "does not exist"
UNREADABLE_FOLDER_MESSAGE = "cannot be read"

# Most repositories resolved and fetched at once
FETCH_WORKERS = 8

# Errors that fail one repository without stopping the run
REPOSITORY_ERRORS = (SyncError, NotARepoError, ShellCommandError, OSError)

# A command group stops parsing options at the first argument, which would read every option
# after a FOLDER as another folder
CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"], "allow_interspersed_args": True}

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


FOLDERS_ARGUMENT: list[Path] | None = typer.Argument(
    None,
    help="Folders to search. Replaces update.directories for this run.",
    show_default=False,
)

DEPTH_OPTION: int | None = typer.Option(
    None,
    "--depth",
    min=1,
    help="How many folder levels to search. Overrides update.depth.",
    show_default=False,
)

FILTER_OPTION: str | None = typer.Option(
    None,
    "--filter",
    help="Update only repositories whose path, relative to the searched folder, matches this regex.",
    show_default=False,
)

FETCH_ONLY_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--fetch-only",
    help="Fetch every repository. Change nothing else.",
)

LOG_OPTION: bool | None = typer.Option(
    None,
    "--log/--no-log",
    help="Plain, timestamped lines for cron and log files. Default: on when output is not a terminal.",
    show_default=False,
)

QUIET_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--quiet",
    "-q",
    help="Print nothing unless a repository fails.",
)


def _compile_filter(pattern: str | None, *, reporter: UpdateReporter) -> re.Pattern[str] | None:
    """Compile --filter so a bad pattern stops the run before any repository is touched.

    Raises:
        typer.Exit: If the pattern is not a valid regular expression.
    """
    if pattern is None:
        return None
    try:
        return re.compile(pattern)
    except re.error as err:
        reporter.error(f"Invalid --filter pattern '{pattern}': {err}")
        raise typer.Exit(1) from err


def _search_folders(folders: list[Path] | None) -> list[Path]:
    """Pick the folders to search: the arguments, else update.directories, else the current folder.

    Makes each folder absolute so a relative argument shows as a full path in the report. Symlinks
    are kept, so the report shows the path the user gave.
    """
    chosen = folders or [Path(directory) for directory in config.update_directories]
    return [folder.expanduser().absolute() for folder in chosen] or [Path.cwd()]


def _discover(
    search: list[Path], *, depth: int, pattern: re.Pattern[str] | None, reporter: UpdateReporter
) -> tuple[Path, ...]:
    """Find the repositories to update, warning about folders that cannot be searched.

    Raises:
        typer.Exit: If no folder exists or no repository was found.
    """
    discovery = find_repositories(folders=search, depth=depth, path_filter=pattern)
    for folder in discovery.missing_folders:
        reporter.warning(path=folder, message=MISSING_FOLDER_MESSAGE)
    for folder in discovery.unreadable_folders:
        reporter.warning(path=folder, message=UNREADABLE_FOLDER_MESSAGE)
    # Quiet mode hides the warnings above, so each error names the folders itself
    searched = ", ".join(display_path(folder) for folder in search)
    if len(discovery.missing_folders) == len(search):
        reporter.error(f"None of the folders to search exist: {searched}")
        raise typer.Exit(1)
    if not discovery.repositories:
        reporter.error(f"No git repositories found within {depth} folder level(s) of: {searched}")
        raise typer.Exit(1)
    return discovery.repositories


def _fail_on_error[T](repo: Path, step: Callable[[], T]) -> T | RepoResult:
    """Run one step for a repository, failing only that repository on an unexpected error.

    Keeps the run going when git or the file system fails in a way the engine does not handle.
    """
    try:
        return step()
    except REPOSITORY_ERRORS as err:
        return failed_result(repo=repo, details=(failure_line(str(err)) or type(err).__name__,))


def _resolve_and_fetch(repo: Path) -> UpdateTarget | RepoResult:
    """Find what to update in a repository and fetch it. Runs in a worker thread, so never prints.

    Returns:
        UpdateTarget | RepoResult: The fetched target, or the result of a repository that was
            skipped or failed.
    """
    target = resolve_target(repo, remote_name=config.remote_name)
    if isinstance(target, RepoResult):
        return target
    return fetch_target(target) or target


def _prepare(repo: Path) -> UpdateTarget | RepoResult:
    return _fail_on_error(repo=repo, step=partial(_resolve_and_fetch, repo))


def _prepare_all(repositories: tuple[Path, ...]) -> list[UpdateTarget | RepoResult]:
    """Resolve and fetch every repository in parallel, keeping the input order for the report."""
    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        return list(pool.map(_prepare, repositories))


def _update_all(
    prepared: list[UpdateTarget | RepoResult],
    *,
    strategy: Strategy,
    fetch_only: bool,
    dry_run: bool,
    reporter: UpdateReporter,
) -> list[RepoResult]:
    """Update each fetched repository in order, reporting each result as soon as it is known."""
    results: list[RepoResult] = []
    for target in prepared:
        if isinstance(target, RepoResult):
            result = target
        elif fetch_only:
            result = RepoResult(
                repo=target.repo,
                outcome=RepoOutcome.UPDATED,
                details=(FETCHED_DETAIL.format(remote=target.remote),),
            )
        else:
            result = _fail_on_error(
                repo=target.repo,
                step=partial(update_repository, target, strategy=strategy, dry_run=dry_run),
            )
        reporter.result(result)
        results.append(result)
    return results


@contextmanager
def _git_never_prompts() -> Generator[None]:
    """Stop git asking for credentials, since the run is unattended and fetches in threads."""
    previous = os.environ.get("GIT_TERMINAL_PROMPT")
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    try:
        yield
    finally:
        if previous is None:
            del os.environ["GIT_TERMINAL_PROMPT"]
        else:
            os.environ["GIT_TERMINAL_PROMPT"] = previous


@app.callback(invoke_without_command=True)
def update(  # noqa: PLR0913
    ctx: typer.Context,  # noqa: ARG001
    *,
    folders: list[Path] | None = FOLDERS_ARGUMENT,
    depth: int | None = DEPTH_OPTION,
    path_filter: str | None = FILTER_OPTION,
    fetch_only: bool = FETCH_ONLY_OPTION,
    log: bool | None = LOG_OPTION,
    quiet: bool = QUIET_OPTION,
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,
) -> None:
    """Update the default branch of every repository in a set of folders.

    Searches the folders for git repositories, fetches them all in parallel, then brings each default branch up to date with its upstream. Never prompts and never stops at the first failure, so it is safe to run from cron. A failed repository is left as it was before the run.

    [bold]What happens:[/bold]

    1. Finds repositories in the given folders, or in update.directories, or in the current folder
    2. Fetches every repository in parallel
    3. On the default branch: stashes changes, fast-forwards or reconciles a divergence (integrate.strategy, rebase when it is ask), updates submodules, and restores the stash
    4. On a feature branch: fast-forwards the default branch without a checkout, or skips it when it has diverged
    5. Prints one line per repository and a summary

    On a conflict, gx aborts the rebase or merge and restores your changes. Run 'gx pull' in that repository to resolve it by hand. Exits 0 when every repository is updated, up to date, or skipped. Exits 1 when any repository failed, no folder exists, no repository was found, or --filter is not a valid regular expression.

    [bold]Examples:[/bold]

      gx update                   Update repositories in update.directories
      gx update ~/repos           Update repositories in ~/repos
      gx update --depth 2         Search two folder levels deep
      gx update --filter '^work/' Update only matching repositories
      gx update --fetch-only      Fetch without changing any branch
      gx update -q                Print only failures, for cron
      gx update -n                Preview what would happen
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)

    # A fetch-only run fetches for real in dry run too, so its results are not previews
    reporter = UpdateReporter(
        log_mode=not sys.stdout.isatty() if log is None else log,
        quiet=quiet,
        dry_run=dry_run and not fetch_only,
    )
    pattern = _compile_filter(pattern=path_filter, reporter=reporter)
    search = _search_folders(folders)
    with _git_never_prompts():
        repositories = _discover(
            search=search, depth=depth or config.update_depth, pattern=pattern, reporter=reporter
        )
        with reporter.fetch_step(len(repositories)):
            prepared = _prepare_all(repositories)
        results = _update_all(
            prepared,
            strategy=update_strategy(config.integrate_strategy),
            fetch_only=fetch_only,
            dry_run=dry_run,
            reporter=reporter,
        )

    reporter.summary(results)
    if any(result.outcome is RepoOutcome.FAILED for result in results):
        raise typer.Exit(1)
