"""Pull-the-remote flow helpers.

Reusable primitives for fetching, rebasing, and reporting on remote-sync
operations against the current branch's upstream.
"""

from __future__ import annotations

import sys
from enum import Enum
from typing import TYPE_CHECKING, Literal, NoReturn

import typer
from nclutils import pp
from nclutils.git import (
    ahead_behind,
    branch_exists,
    current_branch,
    is_rebase_in_progress,
    tracking_branch,
)
from rich.prompt import Prompt

from gx.lib.branch import is_remote_ref, ref_exists, upstream_ref_name
from gx.lib.config import config
from gx.lib.display import commit_text
from gx.lib.errors import (
    FastForwardError,
    FetchError,
    ReconcileError,
    ReconcileFailedError,
    ReconcileStoppedError,
    SyncError,
)
from gx.lib.git import check_result, get_dry_run, git
from gx.lib.workspace import rollback

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from nclutils.sh import CompletedCommand

type ReconcileOperation = Literal["rebase", "merge"]


class SyncState(Enum):
    """Relationship of the current branch to a target ref."""

    UP_TO_DATE = "up_to_date"  # equal, or only ahead of the target
    FAST_FORWARD = "fast_forward"  # behind only, no local-only commits
    DIVERGED = "diverged"  # both ahead of and behind the target


class Strategy(Enum):
    """How to reconcile a diverged branch."""

    REBASE = "rebase"
    MERGE = "merge"
    FF_ONLY = "ff-only"


def classify_sync_state(ahead: int, behind: int) -> SyncState:
    """Classify how the current branch relates to a target from ahead/behind counts.

    Kept pure (no git calls) so callers can compute the counts once and both
    branch on the state and report the numbers.

    Args:
        ahead: Number of commits the current branch is ahead of the target.
        behind: Number of commits the current branch is behind the target.

    Returns:
        SyncState: The relationship between the current branch and target.
    """
    if behind == 0:
        return SyncState.UP_TO_DATE
    if ahead == 0:
        return SyncState.FAST_FORWARD
    return SyncState.DIVERGED


def resolve_strategy(
    *, rebase: bool, merge: bool, ff_only: bool, config_strategy: str
) -> Strategy | None:
    """Resolve the reconcile strategy by precedence: explicit flag, then config.

    Returns None only when nothing selects a strategy (no flag and config is
    "ask"), signaling the caller to prompt interactively.

    Args:
        rebase: Whether the rebase flag is set.
        merge: Whether the merge flag is set.
        ff_only: Whether the ff-only flag is set.
        config_strategy: The configured default strategy (rebase, merge, ff-only, or ask).

    Returns:
        Strategy | None: The selected strategy, or None to prompt the user.
    """
    if rebase:
        return Strategy.REBASE
    if merge:
        return Strategy.MERGE
    if ff_only:
        return Strategy.FF_ONLY
    if config_strategy != "ask":
        return Strategy(config_strategy)
    return None


def is_merge_in_progress(repo: Path | None = None) -> bool:
    """Return True if a merge is mid-flight (MERGE_HEAD exists).

    Args:
        repo: Repository to check. Defaults to None, which uses the current folder.
    """
    return git("rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=repo).ok


def preview_divergence(current: str, target_ref: str, ahead: int, behind: int) -> None:
    """Show the commits unique to each side so the user can choose informed.

    Args:
        current: The current branch name.
        target_ref: The ref being integrated in.
        ahead: Commits on current not on target_ref.
        behind: Commits on target_ref not on current.
    """
    pp.info(f"'{current}' and '{target_ref}' have diverged: {ahead} ahead, {behind} behind.")

    yours = git("log", "--oneline", f"{target_ref}..HEAD")
    if yours.ok and yours.stdout:
        pp.info("Your commits:", details=[commit_text(c) for c in yours.stdout.splitlines()])

    theirs = git("log", "--oneline", f"HEAD..{target_ref}")
    if theirs.ok and theirs.stdout:
        pp.info(
            f"Commits on {target_ref}:",
            details=[commit_text(c) for c in theirs.stdout.splitlines()],
        )


def report_conflict(operation: str) -> None:
    """Print numbered steps to resolve an in-progress rebase or merge conflict.

    Args:
        operation: Either "rebase" or "merge".
    """
    pp.error(
        f"{operation.capitalize()} conflict detected",
        details=[
            "1. Fix the conflicts in the affected files",
            "2. Stage the resolved files with 'git add'",
            f"3. Continue with 'git {operation} --continue'",
            f"Or abort with 'git {operation} --abort'",
        ],
    )


def has_unmerged_paths(repo: Path | None = None) -> bool:
    """Return True if the index holds conflicted paths, telling a conflict apart from a stopped operation.

    Args:
        repo: Repository to check. Defaults to None, which uses the current folder.
    """
    result = git("ls-files", "--unmerged", cwd=repo)
    return result.ok and bool(result.stdout)


def _is_operation_in_progress(repo: Path | None = None) -> bool:
    """Return True if a rebase or merge is stopped in the working tree."""
    return is_rebase_in_progress(repo) or is_merge_in_progress(repo)


def _is_stopped_by_hook(
    operation: ReconcileOperation, stdout: str, *, repo: Path | None = None
) -> bool:
    """Return True if a git hook, not a conflict, stopped an in-progress rebase or merge."""
    # Only a pre-merge-commit or commit-msg hook leaves an operation in progress without a
    # conflict; no hook stops a rebase midway. rerere.autoUpdate can stage every conflicted
    # path, so the CONFLICT lines git prints are checked as well as the index.
    return operation == "merge" and "CONFLICT" not in stdout and not has_unmerged_paths(repo)


def _check_reconcile_result(
    operation: ReconcileOperation, result: CompletedCommand, *, repo: Path | None
) -> None:
    """Raise the error for a rebase or merge that did not finish, leaving a stopped one in place.

    Args:
        operation: Which operation ran.
        result: The git command that ran it.
        repo: Repository the operation ran in. None means the current folder.

    Raises:
        ReconcileStoppedError: If git left the operation in progress.
        ReconcileFailedError: If the command failed and left nothing in progress.
    """
    if not result.ok and _is_operation_in_progress(repo):
        stopped_by_hook = _is_stopped_by_hook(operation=operation, stdout=result.stdout, repo=repo)
        reason = "a git hook" if stopped_by_hook else "a conflict"
        msg = f"'{result.command_line}' stopped by {reason}: expected it to finish"
        raise ReconcileStoppedError(
            msg, operation=operation, stopped_by_hook=stopped_by_hook, stderr=result.stderr
        )
    check_result(result=result, error_cls=ReconcileFailedError, repo=repo)


def conflicted_paths(*, repo: Path | None = None) -> tuple[str, ...]:
    """List the paths a stopped rebase or merge left in conflict, before an abort clears them.

    Args:
        repo: Repository to check. Defaults to None, which uses the current folder.

    Returns:
        tuple[str, ...]: Conflicted paths, in git's order.

    Raises:
        SyncError: If `git diff` fails.
    """
    result = git("diff", "--name-only", "--diff-filter=U", cwd=repo)
    check_result(result=result, error_cls=SyncError, repo=repo)
    return tuple(result.stdout.splitlines())


def abort_operation(operation: ReconcileOperation, *, repo: Path | None = None) -> None:
    """Abort a stopped rebase or merge so the branch is back where it started.

    Args:
        operation: Which operation to abort.
        repo: Repository to abort in. Defaults to None, which uses the current folder.

    Raises:
        SyncError: If the abort fails.
    """
    check_result(result=git(operation, "--abort", cwd=repo), error_cls=SyncError, repo=repo)


def report_hook_stop(operation: str, stderr: str) -> None:
    """Explain that a git hook stopped a rebase or merge, and how to get past it.

    Args:
        operation: Either "rebase" or "merge".
        stderr: The git command's error output, which carries the hook's own message.
    """
    pp.error(
        f"A git hook stopped the {operation}",
        details=[
            *stderr.splitlines(),
            f"Abort with 'git {operation} --abort', fix what the hook reported, and try again",
            "Or abort, then re-run with --no-verify to skip the hook",
        ],
    )


def _exit_on_reconcile_error(
    err: ReconcileError, *, failure_message: str, stashed: bool
) -> NoReturn:
    """Explain a failed rebase or merge and exit, leaving a stopped operation for the user to finish.

    A stash is never popped while the operation is in progress (git would refuse);
    instead the user is warned the stash is still there so they can pop it themselves.

    Args:
        err: The engine error for the failed operation.
        failure_message: The error to show when git did not leave the operation in progress.
        stashed: Whether local changes were stashed, used for rollback.

    Raises:
        typer.Exit: Always.
    """
    if not isinstance(err, ReconcileStoppedError):
        pp.error(f"{failure_message}: {err.stderr}")
        rollback(stashed=stashed)

    if err.stopped_by_hook:
        report_hook_stop(operation=err.operation, stderr=err.stderr)
    else:
        report_conflict(err.operation)
    if stashed:
        pp.warning(
            "Your local changes remain stashed. "
            f"Run 'git stash pop' after you finish or abort the {err.operation}."
        )
    rollback(stashed=False)


def fast_forward_to(target_ref: str, *, repo: Path | None = None) -> None:
    """Fast-forward the current branch to target_ref so a caller can update without a prompt.

    Args:
        target_ref: The ref to fast-forward to.
        repo: Repository to update. Defaults to None, which uses the current folder.

    Raises:
        FastForwardError: If `git merge --ff-only` fails.
    """
    check_result(
        result=git("merge", "--ff-only", target_ref, cwd=repo),
        error_cls=FastForwardError,
        repo=repo,
    )


def fast_forward(target_ref: str, *, stashed: bool = False) -> None:
    """Fast-forward the current branch to target_ref.

    Args:
        target_ref: The ref to fast-forward to.
        stashed: Whether local changes were stashed, used for rollback.
    """
    with pp.step(f"Fast-forward to {target_ref}"):
        try:
            fast_forward_to(target_ref)
        except FastForwardError as err:
            pp.error(f"Failed to fast-forward to {target_ref}: {err.stderr}")
            rollback(stashed=stashed)


def run_reconcile(
    strategy: Strategy,
    target_ref: str,
    *,
    repo: Path | None = None,
    no_verify: bool = False,
) -> None:
    """Rebase or merge onto target_ref so a caller can reconcile a diverged branch.

    Args:
        strategy: Strategy.REBASE or Strategy.MERGE.
        target_ref: The ref to integrate in.
        repo: Repository to reconcile. Defaults to None, which uses the current folder.
        no_verify: Whether to skip the pre-rebase, pre-merge-commit, and commit-msg hooks.

    Raises:
        ReconcileFailedError: If the operation failed and left nothing in progress.
        ReconcileStoppedError: If a conflict or a hook stopped the operation, which stays in
            progress for the caller to finish or abort.
    """
    verify_args = ["--no-verify"] if no_verify else []
    operation: ReconcileOperation
    if strategy is Strategy.REBASE:
        operation, args = "rebase", ["rebase", *verify_args, target_ref]
    else:
        operation, args = "merge", ["merge", "--no-edit", *verify_args, target_ref]

    _check_reconcile_result(operation=operation, result=git(*args, cwd=repo), repo=repo)


def execute_reconcile(
    strategy: Strategy, target_ref: str, *, stashed: bool = False, no_verify: bool = False
) -> None:
    """Run a rebase or merge, reporting conflicts and rolling back if needed.

    On a conflict or a hook stop, the operation is left in progress so the user can finish or abort it.

    Args:
        strategy: Strategy.REBASE or Strategy.MERGE.
        target_ref: The ref to integrate in.
        stashed: Whether local changes were stashed, used for rollback.
        no_verify: Whether to skip the pre-rebase, pre-merge-commit, and commit-msg hooks.
    """
    operation = "rebase" if strategy is Strategy.REBASE else "merge"
    with pp.step(f"{operation.capitalize()} onto {target_ref}"):
        try:
            run_reconcile(strategy=strategy, target_ref=target_ref, no_verify=no_verify)
        except ReconcileError as err:
            _exit_on_reconcile_error(
                err, failure_message=f"Failed to {operation} onto {target_ref}", stashed=stashed
            )


def ensure_one_strategy_flag(*, rebase: bool, merge: bool, ff_only: bool) -> None:
    """Exit with an error if more than one strategy flag was supplied.

    Raises:
        typer.Exit: If two or more of the strategy flags are set.
    """
    if sum((rebase, merge, ff_only)) > 1:
        pp.error("Choose at most one of --rebase, --merge, --ff-only.")
        raise typer.Exit(1)


def needs_force_push(upstream_ref: str) -> bool:
    """Return True if a normal push would be rejected (upstream not an ancestor).

    Args:
        upstream_ref: The upstream tracking ref, e.g. "origin/feature".
    """
    return not git("merge-base", "--is-ancestor", upstream_ref, "HEAD").ok


def warn_if_stale_base(target_ref: str) -> None:
    """Warn when integrating a local branch that trails its own upstream.

    Skips remote refs (which are freshly fetched) and untracked local branches.

    Args:
        target_ref: The ref being integrated in.
    """
    if is_remote_ref(target_ref):  # a remote ref like origin/main is already fresh
        return
    tracking = tracking_branch(target_ref)
    if tracking is None:
        return
    upstream_ref = upstream_ref_name(*tracking)
    if not ref_exists(upstream_ref):  # upstream deleted and pruned, nothing to compare
        return
    _, behind = ahead_behind(target_ref, upstream_ref)
    if behind > 0:
        pp.warning(
            f"'{target_ref}' is {behind} commit(s) behind {upstream_ref}; "
            "consider updating it first."
        )


def announce_push_hint() -> None:
    """Hint the user to push if the branch now leads its upstream."""
    branch = current_branch()
    if branch is None:
        return
    tracking = tracking_branch()
    if tracking is None or tracking[0] == ".":  # a local upstream is never pushed to
        return
    upstream_ref = upstream_ref_name(*tracking)
    if not ref_exists(upstream_ref):  # upstream deleted and pruned, nothing to compare
        return
    ahead, _ = ahead_behind(branch, upstream_ref)
    if ahead == 0:
        return
    if needs_force_push(upstream_ref):
        pp.warning("Your branch has diverged from its upstream. Push with: gx push -f")
    else:
        pp.info("Your branch is ahead of its upstream. Push with: gx push")


def prompt_strategy(*, stashed: bool = False) -> Strategy:
    """Ask whether to rebase or merge; exit cleanly when not interactive.

    Args:
        stashed: Whether local changes were stashed, used for rollback.

    Raises:
        typer.Exit: If stdin is not a TTY, since no choice can be gathered.
    """
    if not sys.stdin.isatty():
        pp.error(
            "Branch has diverged and no strategy was given.",
            details=[
                "Pass --rebase or --merge, or set integrate.strategy in your config.",
            ],
        )
        rollback(stashed=stashed)
    choice = Prompt.ask(
        "Branches have diverged. Reconcile by", choices=["rebase", "merge"], default="rebase"
    )
    return Strategy.REBASE if choice == "rebase" else Strategy.MERGE


def reconcile_divergence(  # noqa: PLR0913
    current: str,
    target_ref: str,
    ahead: int,
    behind: int,
    *,
    rebase: bool,
    merge: bool,
    ff_only: bool,
    stashed: bool = False,
    no_verify: bool = False,
) -> None:
    """Guide a diverged branch to reconciliation via the resolved strategy.

    Shows the diverged commits, resolves the strategy (flag, then config, then
    prompt), errors on an impossible ff-only, and executes the rebase or merge.

    Args:
        current: The current branch name.
        target_ref: The ref to integrate in.
        ahead: Commits on current not on target_ref.
        behind: Commits on target_ref not on current.
        rebase: The --rebase flag.
        merge: The --merge flag.
        ff_only: The --ff-only flag.
        stashed: Whether local changes were stashed, used for rollback.
        no_verify: Whether to skip the pre-rebase, pre-merge-commit, and commit-msg hooks.

    Raises:
        typer.Exit: On an impossible ff-only reconcile.
    """
    preview_divergence(current, target_ref, ahead, behind)

    strategy = resolve_strategy(
        rebase=rebase, merge=merge, ff_only=ff_only, config_strategy=config.integrate_strategy
    )
    if strategy is None:
        strategy = prompt_strategy(stashed=stashed)

    if strategy is Strategy.FF_ONLY:
        pp.error(f"Cannot fast-forward: '{current}' has diverged from {target_ref}.")
        rollback(stashed=stashed)

    execute_reconcile(strategy, target_ref, stashed=stashed, no_verify=no_verify)


def validate_branch(branch: str | None = None) -> tuple[str, str, str]:
    """Validate a branch's upstream so a sync knows where to fetch and rebase from.

    Args:
        branch: The branch to validate. Defaults to None, which validates the current branch.

    Returns:
        tuple[str, str, str]: The branch, its upstream remote, and the upstream branch name.

    Raises:
        typer.Exit: If HEAD is detached when no branch is given, or the branch has no upstream configured.
    """
    if branch is None:
        branch = current_branch()
        if branch is None:
            pp.error("Cannot sync - HEAD is detached.")
            raise typer.Exit(1)

    tracking = tracking_branch(branch)
    # Dry run skips the checkout that would create the branch from, and track, its remote copy
    if (
        tracking is None
        and get_dry_run()
        and not branch_exists(branch)
        and ref_exists(upstream_ref_name(config.remote_name, branch))
    ):
        tracking = (config.remote_name, branch)
    if tracking is None:
        pp.error(f"Branch '{branch}' has no upstream tracking branch configured.")
        raise typer.Exit(1)

    remote, remote_branch = tracking
    return branch, remote, remote_branch


def fetch(remote: str, *, repo: Path | None = None, config_overrides: Sequence[str] = ()) -> None:
    """Fetch from a remote so later comparisons read fresh remote-tracking refs.

    Runs in dry run too, so a preview compares against fresh remote refs.

    Args:
        remote: The remote name to fetch from.
        repo: Repository to fetch in. Defaults to None, which uses the current folder.
        config_overrides: `name=value` settings passed to git with `-c` for this fetch only,
            such as an SSH command that never prompts. Defaults to none.

    Raises:
        FetchError: If `git fetch` fails.
    """
    config_args = [arg for setting in config_overrides for arg in ("-c", setting)]
    result = git(*config_args, "fetch", remote, cwd=repo, run_in_dry_run=True)
    check_result(result=result, error_cls=FetchError, repo=repo)


def fetch_remote(remote: str, *, stashed: bool) -> None:
    """Fetch from a remote, restoring stashed changes and exiting on failure.

    Args:
        remote: The remote name to fetch from.
        stashed: Whether local changes were stashed, used for rollback.
    """
    with pp.step(f"Fetch from {remote}"):
        try:
            fetch(remote)
        except FetchError as err:
            pp.error(f"Failed to fetch from {remote}: {err.stderr}")
            rollback(stashed=stashed)


def pull_rebase(remote: str, remote_branch: str, *, repo: Path | None = None) -> None:
    """Pull with rebase so a caller can update a branch that tracks a remote branch.

    A stopped rebase is left in progress for the user to finish.

    Args:
        remote: The remote name to pull from.
        remote_branch: The remote branch to rebase onto.
        repo: Repository to update. Defaults to None, which uses the current folder.

    Raises:
        ReconcileFailedError: If the pull failed and left no rebase in progress.
        ReconcileStoppedError: If a conflict stopped the rebase.
    """
    _check_reconcile_result(
        operation="rebase",
        result=git("pull", "--rebase", remote, remote_branch, cwd=repo),
        repo=repo,
    )


def pull_with_rebase(remote: str, remote_branch: str, *, stashed: bool) -> None:
    """Pull with rebase, leaving a conflicted rebase in progress for the user to resolve.

    Args:
        remote: The remote name to pull from.
        remote_branch: The remote branch to rebase onto.
        stashed: Whether local changes were stashed, used for rollback.
    """
    upstream_ref = upstream_ref_name(remote, remote_branch)
    with pp.step(f"Pull with rebase from {upstream_ref}"):
        try:
            pull_rebase(remote=remote, remote_branch=remote_branch)
        except ReconcileError as err:
            _exit_on_reconcile_error(
                err, failure_message=f"Failed to pull from {upstream_ref}", stashed=stashed
            )


def fetch_and_rebase(remote: str, remote_branch: str, *, stashed: bool) -> None:
    """Fetch from remote and pull with rebase.

    Args:
        remote: The remote name to fetch from.
        remote_branch: The remote branch to rebase onto.
        stashed: Whether local changes were stashed, used for rollback.
    """
    fetch_remote(remote, stashed=stashed)
    pull_with_rebase(remote, remote_branch, stashed=stashed)


def print_pull_summary(head_before: str | None, remote: str, remote_branch: str) -> None:
    """Print a summary of the commits that arrived from the remote.

    Counts commits against the remote-tracking ref rather than HEAD. A
    reconciling rebase rewrites the SHAs of local commits, so a ``head_before..HEAD``
    range would wrongly report the user's own commits as newly pulled; measuring
    against ``remote/branch`` isolates only what actually came from the remote.

    Args:
        head_before: The commit SHA before the pull, or None when the branch had no commits.
        remote: The remote name.
        remote_branch: The remote branch name.
    """
    upstream_ref = upstream_ref_name(remote, remote_branch)
    remote_tip = git("rev-parse", upstream_ref)
    if head_before == remote_tip.stdout:
        pp.success("Already up to date")
        return

    verb = "Would pull" if get_dry_run() else "Pull"
    log_range = f"{head_before}..{upstream_ref}" if head_before else upstream_ref
    log_result = git("log", "--oneline", log_range)
    if log_result.ok and not log_result.stdout:  # the branch was only ahead of its upstream
        pp.success("Already up to date")
    elif log_result.ok:
        commits = log_result.stdout.splitlines()
        pp.success(
            f"{verb} {len(commits)} new commit(s) from {upstream_ref}",
            details=[commit_text(c) for c in commits],
        )
    else:
        pp.success(f"Would pull from {upstream_ref}" if get_dry_run() else "Pull complete")
