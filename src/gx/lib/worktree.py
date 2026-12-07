"""Worktree management utilities for creating, listing, and removing git worktrees.

Provides enriched worktree information that includes branch status (merged, gone,
empty) for use by cleanup commands.

Usage in commands:
    from gx.lib.worktree import list_worktrees, create_worktree, remove_worktree

    for wt in list_worktrees():
        if wt.is_gone and not wt.is_main:
            remove_worktree(wt.path)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from nclutils.git import gone_branches, is_empty_branch, merged_branches

from gx.lib.branch import comparison_ref, default_branch, has_commits
from gx.lib.git import git, repo_root

if TYPE_CHECKING:
    from nclutils.sh import CompletedCommand


@dataclass(frozen=True)
class WorktreeInfo:
    """Information about a git worktree, enriched with branch status.

    The is_main worktree (the original checkout) is never a cleanup candidate
    regardless of other status flags.
    """

    path: Path
    branch: str | None
    commit: str
    is_bare: bool
    is_main: bool
    is_merged: bool
    is_gone: bool
    is_empty: bool
    is_locked: bool = False


@dataclass(frozen=True)
class WorktreeEntry:
    """One registration from `git worktree list --porcelain`, before branch status is added."""

    path: Path
    commit: str = ""
    branch: str | None = None
    is_bare: bool = False
    is_detached: bool = False
    is_locked: bool = False
    is_prunable: bool = False

    @property
    def is_missing(self) -> bool:
        """Report whether the entry has no folder to run git in.

        Returns:
            bool: True when git reports the entry as prunable or its folder does not exist.
        """
        return self.is_prunable or not self.path.exists()


def _parse_porcelain_block(lines: list[str]) -> WorktreeEntry | None:
    """Build one entry from the lines git prints for a single worktree.

    Args:
        lines: The non-blank lines of one porcelain block.

    Returns:
        WorktreeEntry | None: The entry, or None when the block names no worktree path.
    """
    path: str | None = None
    commit = ""
    branch: str | None = None
    flags: set[str] = set()
    for line in lines:
        key, _, value = line.partition(" ")
        if key == "worktree":
            path = value
        elif key == "HEAD":
            commit = value
        elif key == "branch":
            branch = value.removeprefix("refs/heads/")
        else:
            flags.add(key)

    if path is None:
        return None
    return WorktreeEntry(
        path=Path(path),
        commit=commit,
        branch=branch,
        is_bare="bare" in flags,
        is_detached="detached" in flags,
        is_locked="locked" in flags,
        is_prunable="prunable" in flags,
    )


def parse_worktree_porcelain(output: str) -> list[WorktreeEntry]:
    """Parse `git worktree list --porcelain` output into one entry per worktree.

    Args:
        output: Raw porcelain text.

    Returns:
        list[WorktreeEntry]: Entries in git's order, so the main worktree comes first.
    """
    blocks: list[list[str]] = [[]]
    for line in output.splitlines():
        if line:
            blocks[-1].append(line)
        elif blocks[-1]:
            blocks.append([])

    return [entry for block in blocks if (entry := _parse_porcelain_block(block)) is not None]


def read_worktree_entries(*, repo: Path | None = None) -> list[WorktreeEntry]:
    """Read every worktree registration once, for callers that need several views of it.

    Args:
        repo: Repository to read. Defaults to None, which uses the current folder.

    Returns:
        list[WorktreeEntry]: Parsed `git worktree list --porcelain` entries, empty when git fails.
    """
    result = git("worktree", "list", "--porcelain", cwd=repo)
    return parse_worktree_porcelain(result.stdout) if result.ok else []


def main_worktree_path() -> Path:
    """Return the main worktree's folder, so repo-relative paths resolve the same from any worktree.

    Inside a linked worktree, `repo_root()` returns that worktree's folder. A bare main
    repository has no working folder, so the current worktree's root is used instead.

    Returns:
        Path: The main worktree's folder.
    """
    entries = read_worktree_entries()
    if entries and not entries[0].is_bare:
        return entries[0].path
    return repo_root()


def list_worktrees(entries: list[WorktreeEntry] | None = None) -> list[WorktreeInfo]:
    """List all worktrees with enriched branch status.

    Parses `git worktree list --porcelain` and enriches each entry with
    is_merged, is_gone, and is_empty flags by querying branch status.
    The first worktree in the list is marked as is_main. Worktrees git reports as
    prunable, or whose directory no longer exists, are left out because running
    git inside them fails.

    Args:
        entries: Registrations already read with `read_worktree_entries`, or None to read them.
    """
    raw_worktrees = entries if entries is not None else read_worktree_entries()
    if not raw_worktrees:
        return []

    # An unborn HEAD has no commit object, so merged/gone/empty queries against
    # it abort with "malformed object name". Skip enrichment entirely in that case.
    enrich = has_commits()
    target = comparison_ref(default_branch()) if enrich else ""
    merged = merged_branches(target) if enrich else []
    gone = gone_branches() if enrich else []
    worktrees: list[WorktreeInfo] = []

    for i, raw in enumerate(raw_worktrees):
        if raw.is_missing:
            continue
        branch = raw.branch

        if enrich and branch is not None and not raw.is_bare:
            wt_merged = branch in merged
            wt_gone = branch in gone
            wt_empty = is_empty_branch(branch, target)
        else:
            wt_merged = wt_gone = wt_empty = False

        worktrees.append(
            WorktreeInfo(
                path=raw.path,
                branch=branch,
                commit=raw.commit,
                is_bare=raw.is_bare,
                is_main=i == 0,
                is_merged=wt_merged,
                is_gone=wt_gone,
                is_empty=wt_empty,
                is_locked=raw.is_locked,
            )
        )

    return worktrees


def missing_worktrees(entries: list[WorktreeEntry] | None = None) -> list[Path]:
    """List registered worktrees whose folder is gone and that `git worktree prune` removes.

    `list_worktrees` leaves these out, so callers use this to tell the user that
    `git worktree prune` has something to clean. Locked entries are left out because
    prune keeps them.

    Args:
        entries: Registrations already read with `read_worktree_entries`, or None to read them.

    Returns:
        list[Path]: Paths of the missing worktrees, empty when git fails.
    """
    raw_worktrees = entries if entries is not None else read_worktree_entries()
    return [raw.path for raw in raw_worktrees if raw.is_missing and not raw.is_locked]


def checked_out_branches(entries: list[WorktreeEntry] | None = None) -> frozenset[str]:
    """List branches git refuses to delete because a worktree has them checked out.

    Prunable entries are left out, since `git worktree prune` releases their branches.
    Locked entries count even when their folder is gone, because prune keeps them.

    Args:
        entries: Registrations already read with `read_worktree_entries`, or None to read them.

    Returns:
        frozenset[str]: Branch names, empty when git fails.
    """
    raw_worktrees = entries if entries is not None else read_worktree_entries()
    return frozenset(
        raw.branch for raw in raw_worktrees if raw.branch is not None and not raw.is_prunable
    )


def create_worktree(path: Path, branch: str, start_point: str | None = None) -> CompletedCommand:
    """Create a worktree with a new branch.

    Args:
        path: The filesystem path for the new worktree.
        branch: The name of the new branch to create.
        start_point: The commit/branch to base the new branch on. Defaults to HEAD.
    """
    # A target path still registered to a deleted folder makes `worktree add` refuse.
    prune = git("worktree", "prune")
    if not prune.ok:
        return prune
    args = ["worktree", "add", "--no-track", "-b", branch, str(path)]
    if start_point is not None:
        args.append(start_point)
    return git(*args)


def remove_worktree(path: Path, *, force: bool = False) -> CompletedCommand:
    """Remove a worktree.

    Args:
        path: The filesystem path of the worktree to remove.
        force: Pass --force to remove worktrees with uncommitted changes.
    """
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(path))
    return git(*args)
