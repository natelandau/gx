"""Working-tree state and stash management helpers.

Reusable primitives for any command that needs to inspect or mutate the working
tree (dirty checks, submodule presence, rebase state) or coordinate stash/unstash
flows around a potentially-failing git operation.
"""

from __future__ import annotations

from typing import NoReturn

import typer
from nclutils import pp
from nclutils.git import is_dirty

from gx.lib.git import get_dry_run, git, raise_on_error, repo_root


def has_submodules() -> bool:
    """Return True if the repo has a .gitmodules file at its root."""
    return (repo_root() / ".gitmodules").exists()


def rollback(*, stashed: bool) -> NoReturn:
    """Restore stashed changes after a failed operation, then exit.

    Args:
        stashed: Whether local changes were stashed before the operation.

    Raises:
        typer.Exit: Always, after any restore attempt.
    """
    if stashed:
        pp.warning("Restoring stashed changes...")
        result = git("stash", "pop")
        if not result.ok:
            pp.error(
                "Could not restore stashed changes",
                details=[
                    result.stderr or f"Command failed: {result.command_line}",
                    "Your changes are still in the stash. Run 'git stash pop' to restore them",
                ],
            )
    raise typer.Exit(1)


def _stash_tip() -> str:
    """Return the commit at the top of the stash, or an empty string when there is none."""
    return git("rev-parse", "-q", "--verify", "refs/stash").stdout


def stash_if_dirty() -> bool:
    """Stash uncommitted changes if the working tree is dirty.

    Returns:
        True if a new stash entry was created, False otherwise.
    """
    if not is_dirty():
        return False

    # A change git cannot stash, such as new commits inside a submodule, makes the tree
    # dirty while `git stash` saves nothing. Reporting a stash then would make the later
    # pop apply an older, unrelated stash entry.
    tip_before = _stash_tip()
    with pp.step("Stash local changes"):
        raise_on_error(git("stash", "--include-untracked"))
    if get_dry_run():
        return True
    return _stash_tip() != tip_before


def update_submodules(*, stashed: bool) -> None:
    """Update submodules if a .gitmodules file is present.

    Args:
        stashed: Whether local changes were stashed, used for rollback.
    """
    if not has_submodules():
        return

    with pp.step("Update submodules"):
        result = git("submodule", "update", "--init", "--recursive")
        if not result.ok:
            pp.error("Failed to update submodules")
            rollback(stashed=stashed)


def unstash(*, stashed: bool) -> None:
    """Restore stashed changes after a successful operation.

    Args:
        stashed: Whether changes were stashed before the operation.

    Raises:
        typer.Exit: If the stash pop fails due to conflicts.
    """
    if not stashed:
        return

    with pp.step("Restore stashed changes"):
        result = git("stash", "pop")
        if not result.ok:
            pp.warning(
                "Could not cleanly restore stashed changes",
                details=[
                    "The git operation succeeded, but stashed changes conflict with the updated code",
                    "Run 'git stash show' to see stashed changes",
                    "Run 'git stash pop' to try again, or 'git stash drop' to discard",
                ],
            )
            raise typer.Exit(1)
