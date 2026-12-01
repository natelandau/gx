"""Done subcommand for gx."""

from __future__ import annotations

import os
from pathlib import Path
from typing import NamedTuple

import typer
from nclutils import pp
from nclutils.git import (
    ahead_behind,
    current_branch,
    gone_branches,
    is_dirty,
    merged_branches,
    tracking_branch,
)
from rich.prompt import Confirm

from gx.lib.branch import comparison_ref, default_branch, upstream_ref_name
from gx.lib.git import check_git_repo, get_dry_run, git, set_dry_run
from gx.lib.github import pr_state
from gx.lib.nclutils_logging import set_verbosity
from gx.lib.options import DRY_RUN_OPTION, VERBOSE_OPTION
from gx.lib.sync import fetch_and_rebase, print_pull_summary, validate_branch
from gx.lib.workspace import stash_if_dirty, unstash, update_submodules
from gx.lib.worktree import WorktreeInfo, list_worktrees, remove_worktree

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


FORCE_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--force",
    "-f",
    help="Skip the merge-verification check and delete the branch unconditionally.",
)


class WorktreeContext(NamedTuple):
    """Where done runs from, relative to the repository's worktrees.

    Attributes:
        worktree: The linked worktree holding the current folder, or None outside one.
        main_path: The main worktree's folder, or None when git lists no main worktree.
    """

    worktree: WorktreeInfo | None
    main_path: Path | None


def _detect_worktree_context() -> WorktreeContext:
    """Detect if the current directory is inside a linked worktree and find the main worktree.

    Returns:
        WorktreeContext: The containing linked worktree, if any, and the main worktree's folder.
    """
    cwd = Path.cwd().resolve()
    worktrees = list_worktrees()

    main_path = next((wt.path for wt in worktrees if wt.is_main), None)
    # Linked worktrees usually sit inside the main one, so the deepest folder holding cwd wins.
    containing = [wt for wt in worktrees if cwd.is_relative_to(wt.path.resolve())]
    innermost = max(containing, key=lambda wt: len(wt.path.resolve().parts), default=None)
    if innermost is None or innermost.is_main or innermost.is_bare:
        return WorktreeContext(worktree=None, main_path=main_path)

    return WorktreeContext(worktree=innermost, main_path=main_path)


def _checkout(target_branch: str) -> None:
    """Check out the target branch so the feature branch can be deleted.

    Args:
        target_branch: The branch to check out (typically the default branch).
    """
    with pp.step(f"Switch to {target_branch}"):
        result = git("checkout", target_branch)
        if not result.ok:
            pp.error(f"Failed to checkout {target_branch}: {result.stderr}")
            raise typer.Exit(1)


def _pull(target_branch: str) -> None:
    """Pull the latest changes into the checked-out target branch.

    Args:
        target_branch: The branch to pull (typically the default branch).
    """
    # Name the target explicitly: dry run skips the checkout, so HEAD is still the feature branch
    _branch, remote, remote_branch = validate_branch(target_branch)
    stashed = stash_if_dirty()
    head_before = git("rev-parse", comparison_ref(target_branch))

    fetch_and_rebase(remote, remote_branch, stashed=stashed)
    update_submodules(stashed=stashed)
    unstash(stashed=stashed)
    print_pull_summary(head_before.stdout, remote, remote_branch)


def _leave_and_remove_worktree(worktree: WorktreeInfo, main_path: Path | None) -> None:
    """Move into the main worktree and remove the linked worktree done was run from.

    Args:
        worktree: The linked worktree to remove.
        main_path: The main worktree's folder, or None when it could not be found.

    Raises:
        typer.Exit: When the main worktree is missing or removal fails.
    """
    if main_path is None:
        pp.error("Could not find main worktree.")
        raise typer.Exit(1)

    # Must leave the worktree directory before removing it
    os.chdir(main_path)

    with pp.step(f"Remove worktree {worktree.path}"):
        result = remove_worktree(worktree.path)
        if not result.ok:
            pp.error(f"Failed to remove worktree {worktree.path}: {result.stderr}")
            raise typer.Exit(1)


def _delete_branch(branch: str) -> None:
    """Delete a local branch, warning on failure instead of erroring.

    Args:
        branch: The branch name to delete.
    """
    with pp.step(f"Delete branch {branch}"):
        result = git("branch", "-D", branch)
        if not result.ok:
            pp.warning(f"Could not delete branch {branch}: {result.stderr}")


def _latest_target_ref(target: str) -> str:
    """Name the ref holding the newest known state of the default branch.

    The local default branch is not pulled until after verification, so a merge made
    on the remote shows only on its upstream ref.

    Args:
        target: The local default branch.

    Returns:
        str: The upstream ref when it exists locally, otherwise the comparison ref for
            the local branch.
    """
    tracking = tracking_branch(target)
    if tracking is None:
        return comparison_ref(target)
    upstream = upstream_ref_name(*tracking)
    if git("rev-parse", "--verify", "--quiet", upstream).ok:
        return upstream
    return comparison_ref(target)


def _verify_merged(branch: str, target: str) -> None:
    """Confirm the branch has been merged before destructive cleanup, prompting if unsure.

    Checks signals in order of authority: gh PR state, then upstream deletion, then a
    traditional merge commit. If no signal confirms the merge, prompt the user with a
    platform-agnostic message showing the count of commits not in target.

    Args:
        branch: The current feature branch about to be deleted.
        target: The default branch (e.g., main) being compared against.

    Raises:
        typer.Exit: When the user declines the prompt.
    """
    state = pr_state(branch)
    if state == "MERGED":
        return

    # gh is authoritative for GitHub remotes - only fall through to git signals when gh
    # provided no answer (no gh installed, non-GitHub remote, or no PR for branch). The
    # fetch lives in this branch because is_gone/is_merged need fresh refs; pr_state
    # doesn't, and a successful gh check would make the fetch wasted work.
    if state is None:
        with pp.step("Refresh remote refs"):
            fetch_result = git("fetch", "--prune", run_in_dry_run=True)
        if not fetch_result.ok:
            pp.warning(
                f"Could not refresh remote refs, so merge detection uses the last fetch: "
                f"{fetch_result.stderr}"
            )
        if branch in gone_branches() or branch in merged_branches(_latest_target_ref(target)):
            return

    n_ahead, _ = ahead_behind(branch, comparison_ref(target))
    suffix = "" if n_ahead == 1 else "s"
    message = (
        f"Branch '{branch}' has {n_ahead} commit{suffix} not in {target} and no merge "
        f"was detected. Delete anyway?"
    )

    if not Confirm.ask(message, default=False):
        pp.error("Aborted by user.")
        raise typer.Exit(1)


@app.callback(invoke_without_command=True)
def done(
    ctx: typer.Context,  # noqa: ARG001
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,  # noqa: FBT001
    force: bool = FORCE_OPTION,  # noqa: FBT001
) -> None:
    """Switch back to the default branch, pull, and clean up.

    Use after your PR has been merged on the remote. Checks out the default branch, pulls the latest changes, and deletes the feature branch you were on.

    Before deleting, verifies the branch was actually merged using (in order) the gh PR state, an upstream-deleted (`[gone]`) marker, or a traditional merge commit. If no signal confirms the merge, you'll be prompted before deletion. Pass --force to skip the check.

    If run from a worktree, removes the worktree first, then switches to the main working directory to pull and clean up. Prints a cd command since your shell will still be in the deleted directory.

    [bold]What happens:[/bold]

    1. Verifies the branch was merged (or prompts)
    2. Checks out the default branch (e.g. main)
    3. Deletes the feature branch
    4. Pulls latest changes with rebase

    [bold]Examples:[/bold]

      gx done              Clean up after a merged PR
      gx done -f           Skip the merge check (use with care)
      gx done -n           Preview what would happen
      gx done -v           Run with debug output
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)
    check_git_repo()

    branch = current_branch()
    if branch is None:
        pp.error("Cannot run done in detached HEAD state.")
        raise typer.Exit(1)

    target = default_branch()
    if branch == target:
        pp.error(
            "Already on the default branch - nothing to do.",
            details=["To clean up merged branches/worktrees, run: gx pull && gx clean"],
        )
        raise typer.Exit(1)

    worktree, main_path = _detect_worktree_context()

    # Dirty-worktree check runs before merge verification and is NOT bypassed by --force,
    # since losing uncommitted changes is a separate class of footgun from deleting a
    # not-yet-merged branch.
    if worktree is not None and is_dirty():
        pp.error("Worktree has uncommitted changes. Commit or stash before running done.")
        raise typer.Exit(1)

    if not force:
        _verify_merged(branch, target)

    if worktree is not None:
        _leave_and_remove_worktree(worktree, main_path)

    # Delete before pulling so a failed pull cannot strand the branch: a rerun of done
    # from the default branch has nothing left to act on.
    _checkout(target)
    _delete_branch(branch)
    _pull(target)

    if worktree is not None and not get_dry_run():
        pp.warning(f"Your previous working directory was removed. Run: cd {main_path}")
