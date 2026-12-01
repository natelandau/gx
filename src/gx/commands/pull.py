"""Pull subcommand for gx."""

from __future__ import annotations

import typer
from nclutils import pp
from nclutils.git import ahead_behind

from gx.lib.branch import ref_exists, upstream_ref_name
from gx.lib.git import check_git_repo, git, set_dry_run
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
    fetch_remote,
    print_pull_summary,
    pull_with_rebase,
    reconcile_divergence,
    validate_branch,
)
from gx.lib.workspace import rollback, stash_if_dirty, unstash, update_submodules

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


@app.callback(invoke_without_command=True)
def pull(
    ctx: typer.Context,  # noqa: ARG001
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,  # noqa: FBT001
    rebase: bool = REBASE_OPTION,  # noqa: FBT001
    merge: bool = MERGE_OPTION,  # noqa: FBT001
    ff_only: bool = FF_ONLY_OPTION,  # noqa: FBT001
    no_verify: bool = NO_VERIFY_RECONCILE_OPTION,  # noqa: FBT001
) -> None:
    """Pull latest changes from the remote tracking branch.

    Fetches and rebases the current branch onto its upstream. Automatically handles uncommitted changes by stashing before the pull and restoring after. If the branch has diverged from its upstream, gx asks how to reconcile (rebase or merge), unless a strategy flag (--rebase/--merge/--ff-only) or the integrate.strategy config setting decides for you.

    [bold]What happens:[/bold]

    1. Stashes any uncommitted changes (including untracked files)
    2. Fetches from the remote
    3. Rebases onto the upstream branch, or reconciles a divergence
    4. Updates submodules if .gitmodules is present
    5. Restores stashed changes
    6. Prints a summary of new commits

    If a rebase or merge conflict occurs, gx leaves the operation in progress and prints resolution steps. Any changes it stashed are left in the stash, so restore them with 'git stash pop' after you resolve the conflict.

    [bold]Examples:[/bold]

      gx pull              Pull and rebase current branch
      gx pull --rebase     Reconcile a diverged branch by rebasing
      gx pull --merge      Reconcile a diverged branch with a merge commit
      gx pull --no-verify  Reconcile without running rebase or merge hooks
      gx pull -n           Preview what would happen
      gx pull -v           Pull with debug output
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)
    check_git_repo()

    ensure_one_strategy_flag(rebase=rebase, merge=merge, ff_only=ff_only)

    branch, remote, remote_branch = validate_branch()
    upstream_ref = upstream_ref_name(remote, remote_branch)
    stashed = stash_if_dirty()
    head_before = git("rev-parse", "--verify", "--quiet", "HEAD")

    fetch_remote(remote, stashed=stashed)

    if not ref_exists(upstream_ref):
        pp.error(
            f"Upstream '{upstream_ref}' does not exist. It may have been deleted from {remote}."
        )
        rollback(stashed=stashed)

    # A branch with no commits yet has nothing to reconcile, and git pull fills it from upstream
    if head_before.ok:
        ahead, behind = ahead_behind(branch, upstream_ref)
        state = classify_sync_state(ahead, behind)
    else:
        ahead, behind, state = 0, 0, SyncState.FAST_FORWARD

    if state is SyncState.DIVERGED:
        reconcile_divergence(
            branch,
            upstream_ref,
            ahead,
            behind,
            rebase=rebase,
            merge=merge,
            ff_only=ff_only,
            stashed=stashed,
            no_verify=no_verify,
        )
    else:
        pull_with_rebase(remote, remote_branch, stashed=stashed)

    update_submodules(stashed=stashed)
    unstash(stashed=stashed)

    if state is SyncState.DIVERGED:
        announce_push_hint()

    print_pull_summary(head_before.stdout if head_before.ok else None, remote, remote_branch)
