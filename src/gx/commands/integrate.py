"""Integrate subcommand for gx."""

from __future__ import annotations

import typer
from nclutils import pp
from nclutils.git import ahead_behind, current_branch, is_dirty, tracking_branch

from gx.lib.branch import has_commits, remote_for_ref, upstream_ref_name
from gx.lib.git import check_git_repo, get_dry_run, git, raise_on_error, set_dry_run
from gx.lib.nclutils_logging import set_verbosity
from gx.lib.options import (
    DRY_RUN_OPTION,
    FF_ONLY_OPTION,
    MERGE_OPTION,
    NO_VERIFY_RECONCILE_OPTION,
    REBASE_OPTION,
    VERBOSE_OPTION,
)
from gx.lib.sync import (
    SyncState,
    announce_push_hint,
    classify_sync_state,
    ensure_one_strategy_flag,
    fast_forward,
    reconcile_divergence,
    warn_if_stale_base,
)

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


REF_ARGUMENT: str | None = typer.Argument(
    None,
    help="Ref to integrate into the current branch. Defaults to the upstream.",
)


def _resolve_target(ref: str | None) -> tuple[str, str | None]:
    """Resolve the target ref and the remote to fetch, if any.

    Args:
        ref: The positional ref argument, or None to use the upstream.

    Returns:
        A (target_ref, fetch_remote) tuple. fetch_remote is None when the
        target is a local branch that needs no fetch.

    Raises:
        typer.Exit: When no ref is given and no upstream is configured.
    """
    if ref is not None:
        return ref, remote_for_ref(ref)

    tracking = tracking_branch()
    if tracking is None:
        pp.info("Nothing to integrate: no upstream is configured.")
        raise typer.Exit(0)
    remote, remote_branch = tracking
    return upstream_ref_name(remote, remote_branch), None if remote == "." else remote


def _compare_to_target(branch: str, target_ref: str) -> tuple[int, int, SyncState]:
    """Count how far the branch is ahead of and behind the target, and classify the result.

    Args:
        branch: The current branch.
        target_ref: The ref being integrated in.

    Returns:
        tuple[int, int, SyncState]: The ahead count, the behind count, and the sync state.
    """
    # A branch with no commits yet has nothing to reconcile, and a fast-forward fills it
    if not has_commits():
        return 0, 0, SyncState.FAST_FORWARD
    ahead, behind = ahead_behind(branch, target_ref)
    return ahead, behind, classify_sync_state(ahead, behind)


@app.callback(invoke_without_command=True)
def integrate(  # noqa: PLR0913, PLR0917
    ctx: typer.Context,  # noqa: ARG001
    ref: str | None = REF_ARGUMENT,
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,  # noqa: FBT001
    rebase: bool = REBASE_OPTION,  # noqa: FBT001
    merge: bool = MERGE_OPTION,  # noqa: FBT001
    ff_only: bool = FF_ONLY_OPTION,  # noqa: FBT001
    no_verify: bool = NO_VERIFY_RECONCILE_OPTION,  # noqa: FBT001
) -> None:
    """Reconcile the current branch with another ref, guiding rebase vs merge.

    The current branch always receives. With no argument, reconciles against the
    upstream; given a ref (e.g. main or origin/main), brings that ref's commits
    into the current branch. On divergence you choose a rebase (linear history)
    or a merge commit, unless a strategy flag or the integrate.strategy config
    setting decides for you.

    [bold]Examples:[/bold]

      gx integrate              Reconcile with the upstream
      gx integrate main         Bring main into the current branch
      gx integrate main --merge Merge main in without prompting
      gx integrate --no-verify  Reconcile without running rebase or merge hooks
      gx int main -n            Preview integrating main
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)
    check_git_repo()

    ensure_one_strategy_flag(rebase=rebase, merge=merge, ff_only=ff_only)

    branch = current_branch()
    if branch is None:
        pp.error("Cannot integrate in detached HEAD state.")
        raise typer.Exit(1)

    if is_dirty():
        pp.error("Working tree has uncommitted changes. Commit or stash before integrating.")
        raise typer.Exit(1)

    target_ref, fetch_remote = _resolve_target(ref)

    if fetch_remote is not None:
        with pp.step(f"Fetch from {fetch_remote}"):
            raise_on_error(git("fetch", fetch_remote, run_in_dry_run=True))

    if not git("rev-parse", "--verify", "--quiet", target_ref).ok:
        pp.error(f"Cannot resolve ref '{target_ref}'.")
        raise typer.Exit(1)

    warn_if_stale_base(target_ref)

    ahead, behind, state = _compare_to_target(branch, target_ref)

    if state is SyncState.UP_TO_DATE:
        if ahead > 0:
            pp.success(f"Already up to date with {target_ref}; {ahead} commit(s) ahead.")
            announce_push_hint()
        else:
            pp.success(f"Already up to date with {target_ref}.")
        return

    if state is SyncState.FAST_FORWARD:
        fast_forward(target_ref)
        pp.success(
            f"Would fast-forward to {target_ref}."
            if get_dry_run()
            else f"Fast-forwarded to {target_ref}."
        )
        announce_push_hint()
        return

    reconcile_divergence(
        branch,
        target_ref,
        ahead,
        behind,
        rebase=rebase,
        merge=merge,
        ff_only=ff_only,
        no_verify=no_verify,
    )
    pp.success(
        f"Would integrate {target_ref} into {branch}."
        if get_dry_run()
        else f"Integrated {target_ref} into {branch}."
    )
    announce_push_hint()
