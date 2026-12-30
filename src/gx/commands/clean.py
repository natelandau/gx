"""Clean subcommand for gx."""

from __future__ import annotations

from typing import NamedTuple

import typer
from nclutils import pp
from nclutils.git import current_branch
from rich.prompt import Confirm

from gx.lib.config import config
from gx.lib.git import check_git_repo, get_dry_run, git, raise_on_error, set_dry_run
from gx.lib.nclutils_logging import set_verbosity
from gx.lib.options import DRY_RUN_OPTION, VERBOSE_OPTION
from gx.lib.stale_analyzer import CleanCandidate, StaleAnalyzer
from gx.lib.worktree import remove_worktree

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


def _fetch() -> None:
    """Fetch from remote with prune to update tracking refs."""
    with pp.step("Fetch with prune"):
        raise_on_error(git("fetch", "--prune", run_in_dry_run=True))


def _prune_worktrees() -> None:
    """Drop registrations of worktrees whose folder is gone.

    A branch stays locked to a missing worktree until it is pruned, so deleting it would fail.
    """
    raise_on_error(git("worktree", "prune"))


def _display_candidates(
    worktree_candidates: list[CleanCandidate],
    branch_candidates: list[CleanCandidate],
    skipped: list[CleanCandidate],
) -> None:
    """Print the summary of items to be cleaned."""
    total = len(worktree_candidates) + len(branch_candidates)
    if total > 0:
        subs: list[str] = []
        if worktree_candidates:
            subs.append("Worktrees:")
            subs.extend(
                f"  {c.worktree.path}  (branch: {c.branch}, {c.reason})"
                for c in worktree_candidates
                if c.worktree is not None
            )
        if branch_candidates:
            subs.append("Branches:")
            subs.extend(f"  {c.branch}  ({c.reason})" for c in branch_candidates)
        pp.success(f"Find {total} stale item{'s' if total != 1 else ''}", details=subs)

    if skipped:
        pp.warning(
            "Skipped (dirty worktree, use --force):",
            details=[
                f"{c.worktree.path}  (branch: {c.branch}, {c.reason})"
                for c in skipped
                if c.worktree is not None
            ],
        )


class RemovalCounts(NamedTuple):
    """Outcome counts of a cleanup run."""

    worktrees_removed: int
    branches_removed: int
    failures: int


def _remove_candidates(
    worktree_candidates: list[CleanCandidate],
    branch_candidates: list[CleanCandidate],
    *,
    force: bool,
) -> RemovalCounts:
    """Remove stale worktrees and branches.

    Returns:
        RemovalCounts: How many worktrees and branches were removed, and how many failed.
    """
    wt_removed = 0
    br_removed = 0
    failures = 0

    for c in worktree_candidates:
        if c.worktree is None:
            continue
        result = remove_worktree(c.worktree.path, force=force)
        if result.ok:
            wt_removed += 1
            br_result = git("branch", "-D", c.branch)
            if br_result.ok:
                br_removed += 1
            else:
                pp.warning(
                    f"Worktree removed but failed to delete branch {c.branch}: {br_result.stderr}"
                )
                failures += 1
        else:
            pp.warning(f"Failed to remove worktree {c.worktree.path}: {result.stderr}")
            failures += 1

    for c in branch_candidates:
        result = git("branch", "-D", c.branch)
        if result.ok:
            br_removed += 1
        else:
            pp.warning(f"Failed to delete branch {c.branch}: {result.stderr}")
            failures += 1

    return RemovalCounts(
        worktrees_removed=wt_removed, branches_removed=br_removed, failures=failures
    )


def _print_removal_summary(wt_removed: int, br_removed: int) -> None:
    """Print a human-readable summary of what was removed."""
    parts: list[str] = []
    if wt_removed:
        parts.append(f"{wt_removed} worktree{'s' if wt_removed != 1 else ''}")
    if br_removed:
        parts.append(f"{br_removed} branch{'es' if br_removed != 1 else ''}")

    if parts:
        verb = "Would remove" if get_dry_run() else "Remove"
        pp.success(f"{verb} {' and '.join(parts)}")


FORCE_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--force",
    "-f",
    help="Include worktrees with uncommitted changes. Without this flag, dirty worktrees are skipped.",
)

YES_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--yes",
    "-y",
    help="Skip the confirmation prompt and delete immediately.",
)


@app.callback(invoke_without_command=True)
def clean(
    ctx: typer.Context,  # noqa: ARG001
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,  # noqa: FBT001
    force: bool = FORCE_OPTION,  # noqa: FBT001
    yes: bool = YES_OPTION,  # noqa: FBT001
) -> None:
    """Remove branches and worktrees that are no longer needed.

    Fetches with --prune to update remote tracking state, then identifies branches that are stale for any of these reasons:

    [bold]Stale branch criteria:[/bold]

    - [bold]merged[/bold] -- fully merged into the default branch
    - [bold]squash-merged[/bold] -- all of its changes landed on the default branch as one commit
    - [bold]gone[/bold] -- upstream tracking branch was deleted on the remote
    - [bold]empty[/bold] -- zero commits ahead of the default branch

    The current branch, the default branch, and the protected branches (main, master, and develop by default) are never cleaned up. Only branches with a configured upstream are considered (except for "gone" branches, where the upstream was already deleted).

    Registrations of worktrees whose folder was deleted are pruned first. Worktrees are checked next, then standalone branches. Dirty worktrees are skipped unless --force is used. Locked worktrees, and branches that a worktree has checked out, are always skipped. A confirmation prompt lists everything that will be removed before any deletion happens.

    [bold]Examples:[/bold]

      gx clean             Find and remove stale branches interactively
      gx clean -y          Remove stale branches without prompting
      gx clean -f          Include dirty worktrees in cleanup
      gx clean -n          Preview what would be removed
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)
    check_git_repo()

    _fetch()
    _prune_worktrees()

    cur = current_branch()
    protected = config.protected_branches | (frozenset({cur}) if cur else frozenset())

    analyzer = StaleAnalyzer(protected, force=force)
    analysis = analyzer.analyze()

    if not analysis.worktrees and not analysis.branches:
        if analysis.skipped:
            _display_candidates([], [], analysis.skipped)
        else:
            pp.success("Nothing to clean")
        return

    _display_candidates(analysis.worktrees, analysis.branches, analysis.skipped)

    if get_dry_run():
        return

    if not yes and not Confirm.ask("Delete these items?", default=False):
        return

    removal = _remove_candidates(analysis.worktrees, analysis.branches, force=force)

    _print_removal_summary(removal.worktrees_removed, removal.branches_removed)

    if removal.failures and not removal.worktrees_removed and not removal.branches_removed:
        raise typer.Exit(1)
