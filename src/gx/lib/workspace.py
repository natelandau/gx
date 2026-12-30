"""Working-tree state and stash management helpers.

Reusable primitives for any command that needs to inspect or mutate the working
tree (dirty checks, submodule presence, rebase state) or coordinate stash/unstash
flows around a potentially-failing git operation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn

import typer
from nclutils import pp
from nclutils.git import is_dirty

from gx.lib.errors import StashError, StashRestoreError, SubmoduleUpdateError
from gx.lib.git import check_result, get_dry_run, git, repo_root

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


def has_submodules(repo: Path | None = None) -> bool:
    """Return True if the repository has a .gitmodules file at its root.

    Args:
        repo: Repository root. Defaults to None, which uses the current repository.
    """
    root = repo if repo is not None else repo_root()
    return (root / ".gitmodules").exists()


def _stash_tip(repo: Path | None = None) -> str:
    """Return the commit at the top of the stash, or an empty string when there is none."""
    return git("rev-parse", "-q", "--verify", "refs/stash", cwd=repo).stdout


def stash_changes(*, repo: Path | None = None) -> bool:
    """Stash uncommitted changes so a caller can update a dirty working tree.

    Args:
        repo: Repository to stash in. Defaults to None, which uses the current folder.

    Returns:
        True if a new stash entry was created, False otherwise.

    Raises:
        StashError: If `git stash` fails.
    """
    if not is_dirty(repo):
        return False
    return _stash_dirty_tree(repo)


def _stash_dirty_tree(repo: Path | None) -> bool:
    """Stash a tree already known to be dirty, so each caller checks for changes only once.

    Returns:
        bool: True if a new stash entry was created, False otherwise.

    Raises:
        StashError: If `git stash` fails.
    """
    # A change git cannot stash, such as new commits inside a submodule, makes the tree
    # dirty while `git stash` saves nothing. Reporting a stash then would make the later
    # pop apply an older, unrelated stash entry.
    tip_before = _stash_tip(repo)
    result = git("stash", "--include-untracked", cwd=repo)
    check_result(
        result=result,
        error_cls=StashError,
        repo=repo,
        stderr=result.stderr or f"Command failed: {result.command_line}",
    )
    if get_dry_run():
        return True
    return _stash_tip(repo) != tip_before


def pop_stash(*, repo: Path | None = None) -> None:
    """Restore the most recent stash entry after an operation finishes or fails.

    Args:
        repo: Repository to restore in. Defaults to None, which uses the current folder.

    Raises:
        StashRestoreError: If `git stash pop` fails; the entry stays in the stash.
    """
    result = git("stash", "pop", cwd=repo)
    # Git reports conflicts on stdout, among status lines that do not explain the failure
    conflicts = [line for line in result.stdout.splitlines() if line.startswith("CONFLICT")]
    reasons = [*conflicts, *result.stderr.splitlines()]
    check_result(
        result=result,
        error_cls=StashRestoreError,
        repo=repo,
        stderr="\n".join(reasons) or f"Command failed: {result.command_line}",
    )


def run_submodule_update(*, repo: Path | None = None, config_overrides: Sequence[str] = ()) -> None:
    """Initialize and update submodules so they match the checked-out commit.

    Args:
        repo: Repository to update. Defaults to None, which uses the current repository.
        config_overrides: `name=value` settings passed to git with `-c` for this update only,
            such as an SSH command that never prompts. Defaults to none.

    Raises:
        SubmoduleUpdateError: If `git submodule update` fails.
    """
    if not has_submodules(repo):
        return

    config_args = [arg for setting in config_overrides for arg in ("-c", setting)]
    check_result(
        result=git(*config_args, "submodule", "update", "--init", "--recursive", cwd=repo),
        error_cls=SubmoduleUpdateError,
        repo=repo,
    )


def rollback(*, stashed: bool) -> NoReturn:
    """Restore stashed changes after a failed operation, then exit.

    Args:
        stashed: Whether local changes were stashed before the operation.

    Raises:
        typer.Exit: Always, after any restore attempt.
    """
    if stashed:
        pp.warning("Restoring stashed changes...")
        try:
            pop_stash()
        except StashRestoreError as err:
            pp.error(
                "Could not restore stashed changes",
                details=[
                    *err.stderr.splitlines(),
                    "Your changes are still in the stash. Run 'git stash pop' to restore them",
                ],
            )
    raise typer.Exit(1)


def stash_if_dirty() -> bool:
    """Stash uncommitted changes if the working tree is dirty.

    Returns:
        True if a new stash entry was created, False otherwise.
    """
    if not is_dirty():
        return False

    with pp.step("Stash local changes"):
        try:
            return _stash_dirty_tree(None)
        except StashError as err:
            pp.error(err.stderr or str(err))
            raise typer.Exit(1) from err


def update_submodules(*, stashed: bool) -> None:
    """Update submodules if a .gitmodules file is present.

    Args:
        stashed: Whether local changes were stashed, used for rollback.
    """
    if not has_submodules():
        return

    with pp.step("Update submodules"):
        try:
            run_submodule_update()
        except SubmoduleUpdateError as err:
            pp.error("Failed to update submodules", details=err.stderr.splitlines())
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
        try:
            pop_stash()
        except StashRestoreError as err:
            pp.warning(
                "Could not cleanly restore stashed changes",
                details=[
                    *err.stderr.splitlines(),
                    "The git operation succeeded, but stashed changes conflict with the updated code",
                    "Run 'git stash show' to see stashed changes",
                    "Run 'git stash pop' to try again, or 'git stash drop' to discard",
                ],
            )
            raise typer.Exit(1) from err
