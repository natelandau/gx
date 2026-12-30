"""Branch query utilities for inspecting local and remote branch state.

The basic branch primitives (current_branch, branch_exists, tracking_branch,
gone_branches, all_local_branches, merged_branches, ahead_behind, stash_counts)
come from :mod:`nclutils.git`. This module adds gx-specific composites:

- :func:`default_branch` - origin/HEAD with a local main/master fallback and
  typer.Exit on failure.
- :func:`collect_branch_data` - the per-branch row collection used by the
  status and info dashboards.
- :func:`count_file_statuses` - bucketing of ``git status --porcelain`` XY codes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import typer
from nclutils import pp
from nclutils.git import (
    ahead_behind,
    branch_exists,
    current_branch,
    stash_counts,
    tracking_branch,
)
from nclutils.git import default_branch as nc_default_branch

from gx.lib.config import config
from gx.lib.git import git
from gx.lib.refs import remote_of

if TYPE_CHECKING:
    from pathlib import Path

_STATUS_CODE_MIN_LEN = 2


def find_default_branch() -> str | None:
    """Detect the repository's default branch, or None when it cannot be found.

    Ask nclutils for the remote-advertised default first, then fall back to a
    local main/master probe so repos without ``origin/HEAD`` set still work.
    Finally fall back to the branch HEAD points at, which covers brand-new repos
    with an unborn HEAD (no commits yet, so ``refs/heads/main`` does not exist)
    and repos whose default branch has a non-standard name.
    """
    name = nc_default_branch(remote=config.remote_name)
    if name:
        return name

    for candidate in ("main", "master"):
        if branch_exists(candidate):
            return candidate

    return current_branch()


def default_branch() -> str:
    """Detect the repository's default branch, as :func:`find_default_branch` does.

    Raises:
        typer.Exit: If no default branch can be determined.
    """
    name = find_default_branch()
    if name:
        return name

    pp.error("Could not determine default branch.")
    raise typer.Exit(1)


def remote_for_ref(ref: str) -> str | None:
    """Find the configured remote that qualifies a ref (e.g. origin for origin/main).

    Distinguishes a remote-tracking ref from a local branch that merely contains
    a slash, like ``feat/123``, and returns the whole remote name even when it
    contains slashes. Runs one ``git remote`` call.

    Args:
        ref: The ref name to test.

    Returns:
        The remote name, or None when the ref is not remote-qualified.
    """
    if "/" not in ref:
        return None
    result = git("remote")
    return remote_of(ref, result.stdout.splitlines()) if result.ok else None


def upstream_ref_name(remote: str, remote_branch: str) -> str:
    """Name the ref an upstream resolves to, given its remote and branch.

    A branch that tracks another local branch has the remote `.`, and its
    upstream is the local branch itself rather than `./<branch>`.

    Args:
        remote: The upstream remote, or `.` for a local upstream.
        remote_branch: The upstream branch name on that remote.

    Returns:
        A ref such as `origin/main`, or `main` for a local upstream.
    """
    return remote_branch if remote == "." else f"{remote}/{remote_branch}"


def is_remote_ref(ref: str) -> bool:
    """Report whether a ref is qualified by a configured remote (e.g. origin/main).

    Callers use it to decide whether a ref needs a staleness check.

    Args:
        ref: The ref name to test.
    """
    return remote_for_ref(ref) is not None


def ref_exists(ref: str, *, repo: Path | None = None) -> bool:
    """Report whether a ref resolves to a commit, so callers can skip queries that would fail.

    An upstream that was deleted on the remote and pruned, or a local branch
    that was removed, stays configured but no longer resolves.

    Args:
        ref: The ref name to test, such as `origin/main`.
        repo: Repository to check. Defaults to None, which uses the current folder.
    """
    return git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", cwd=repo).ok


def comparison_ref(branch: str) -> str:
    """Name the ref to compare against a branch, so queries work when only the remote has it.

    The default branch advertised by the remote's HEAD may have no local
    branch, and git cannot resolve a bare branch name then. Fall back to the
    remote-tracking copy, which holds the same history.

    Args:
        branch: A branch name, such as the default branch.

    Returns:
        The branch itself when it exists locally, otherwise its remote-tracking
        ref when that exists, otherwise the branch name unchanged.
    """
    if branch_exists(branch):
        return branch
    remote_ref = upstream_ref_name(config.remote_name, branch)
    return remote_ref if ref_exists(remote_ref) else branch


def latest_ref(branch: str) -> str:
    """Name the ref holding the newest known state of a branch, to see merges not yet pulled.

    Args:
        branch: The local branch, such as the default branch.

    Returns:
        str: The upstream ref when it exists locally, otherwise the comparison ref for
            the local branch.
    """
    tracking = tracking_branch(branch)
    if tracking is None:
        return comparison_ref(branch)
    upstream = upstream_ref_name(*tracking)
    return upstream if ref_exists(upstream) else comparison_ref(branch)


def history_refs(branch: str) -> tuple[str, ...]:
    """Name the fewest refs that hold all known history of a branch, pushed or not.

    Compare against each of them to find work merged locally as well as work merged on
    the remote and not yet pulled.

    Args:
        branch: The local branch, such as the default branch.

    Returns:
        tuple[str, ...]: The newest ref, then the local ref when it has commits the newest lacks.
    """
    local = comparison_ref(branch)
    latest = latest_ref(branch)
    if local == latest or git("merge-base", "--is-ancestor", local, latest).ok:
        return (latest,)
    return (latest, local)


def _equivalent_commits(target: str, combined: str) -> list[str]:
    """List the target commits that git matches to a combined commit, ignoring whitespace.

    Args:
        target: The ref the branch may have landed on, such as the default branch.
        combined: The commit that holds all changes of a branch.

    Returns:
        list[str]: The matching commits, empty when there are none or git fails.
    """
    # Checked first because it prints one line, where `rev-list` prints every target commit.
    equivalent = git("cherry", target, combined)
    if not equivalent.ok:
        pp.debug(f"Could not compare {combined} with {target}: {equivalent.stderr}")
        return []
    if not equivalent.stdout.startswith("-"):
        return []

    marked = git("rev-list", "--cherry-mark", "--left-only", f"{target}...{combined}")
    if not marked.ok:
        pp.debug(f"Could not list commits of {target} that match {combined}: {marked.stderr}")
        return []
    return [line.removeprefix("=") for line in marked.stdout.splitlines() if line.startswith("=")]


def _has_exact_changes(commit: str, combined: str) -> bool:
    """Report whether a commit on the target already holds every change of a combined commit.

    Git ignores whitespace when it matches commits, so a branch with an unmerged indentation
    fix still matches its squash commit. This check keeps such a branch.

    Args:
        commit: The target commit that git matched to `combined`.
        combined: The commit that holds all changes of a branch.

    Returns:
        bool: True when merging `combined` into `commit` changes nothing.
    """
    tree = git("rev-parse", "--verify", "--quiet", f"{commit}^{{tree}}")
    # Writes only objects that no ref points at
    merged = git("merge-tree", "--write-tree", commit, combined, run_in_dry_run=True)
    if not tree.ok or not merged.ok:
        pp.debug(f"Commit {commit} does not merge cleanly with {combined}: {merged.stderr}")
        return False
    return merged.stdout == tree.stdout


def is_squash_merged(branch: str, target: str) -> bool:
    """Report whether one commit on the target holds all of a branch's changes.

    A squash merge leaves no ancestry, so ``git branch --merged`` never lists the
    branch. Any doubt, such as a failed git command or a squash commit that differs
    from the branch, counts as not merged, so callers can delete on True.

    Args:
        branch: The local branch to check.
        target: The ref the branch may have landed on, such as the default branch.

    Returns:
        bool: True when the target has a commit with the same changes as the whole branch.
    """
    # The full name keeps a tag that shares the branch's name from being checked instead.
    branch_ref = f"refs/heads/{branch}"
    merge_base = git("merge-base", target, branch_ref)
    if not merge_base.ok:
        pp.debug(f"Skip squash check of {branch}: no common commit with {target}")
        return False

    # Git treats all empty commits as equivalent, so a branch with no net change would match any.
    if git("diff", "--quiet", merge_base.stdout, branch_ref).returncode != 1:
        pp.debug(f"Skip squash check of {branch}: no changes found since {merge_base.stdout}")
        return False

    # `git cherry` compares single commits, so the branch is first combined into one that no
    # ref points at. The fixed identity lets this work where user.name and user.email are unset.
    combined = git(
        "-c",
        "user.name=gx",
        "-c",
        "user.email=gx@localhost",
        "commit-tree",
        f"{branch_ref}^{{tree}}",
        "-p",
        merge_base.stdout,
        "-m",
        f"Combined changes of {branch}",
        run_in_dry_run=True,
    )
    if not combined.ok:
        pp.debug(f"Skip squash check of {branch}: {combined.stderr}")
        return False

    return any(
        _has_exact_changes(commit, combined.stdout)
        for commit in _equivalent_commits(target, combined.stdout)
    )


def has_commits(*, repo: Path | None = None) -> bool:
    """Report whether the repository has at least one commit.

    A freshly ``git init``'d repo has an unborn HEAD: the checked-out branch ref
    exists in name only and resolves to no commit object. Callers use this to
    skip commit-dependent queries (``git branch --merged``, ahead/behind counts)
    that abort with "malformed object name" against such a ref.

    Args:
        repo: Repository to check. Defaults to None, which uses the current folder.
    """
    return ref_exists("HEAD", repo=repo)


@dataclass(frozen=True)
class BranchRow:
    """Data for one branch in the status display."""

    branch: str
    target: str
    ahead_target: int
    behind_target: int
    ahead_remote: int | None
    behind_remote: int | None
    staged: int
    modified: int
    unmerged: int
    untracked: int
    stashes: int
    is_current: bool
    is_worktree: bool
    tracking_ref: str | None
    upstream_gone: bool = False
    is_merged: bool = False
    last_commit_time: int | None = None

    @property
    def is_active(self) -> bool:
        """Return True if this branch has any non-zero metric."""
        return (
            self.ahead_target != 0
            or self.behind_target != 0
            or (self.ahead_remote is not None and self.ahead_remote != 0)
            or (self.behind_remote is not None and self.behind_remote != 0)
            or self.staged != 0
            or self.modified != 0
            or self.unmerged != 0
            or self.untracked != 0
            or self.stashes != 0
            or self.upstream_gone
        )


def count_file_statuses(porcelain_output: str) -> tuple[int, int, int, int]:
    """Count staged, modified, unmerged, and untracked files from porcelain output.

    Parses the two-character XY codes from `git status --porcelain` to bucket
    each file into one of four categories for dashboard display.

    Args:
        porcelain_output: Raw stdout from `git status --porcelain`.

    Returns:
        A (staged, modified, unmerged, untracked) count tuple.
    """
    staged = modified = unmerged = untracked = 0
    if not porcelain_output:
        return (0, 0, 0, 0)
    for line in porcelain_output.splitlines():
        if len(line) < _STATUS_CODE_MIN_LEN:
            continue
        x, y = line[0], line[1]
        if x == "?" and y == "?":
            untracked += 1
        elif x == "U" or y == "U" or (x == "A" and y == "A") or (x == "D" and y == "D"):
            unmerged += 1
        else:
            if x not in (" ", "?"):
                staged += 1
            if y not in (" ", "?"):
                modified += 1
    return (staged, modified, unmerged, untracked)


def branch_file_statuses(*, is_current: bool, wt_path: Path | None) -> tuple[int, int, int, int]:
    """Fetch and count working-tree file statuses for a branch.

    Only queries git for branches that are currently checked out (current branch
    or branches with a worktree), since other branches have no working tree state.

    Args:
        is_current: Whether this is the currently active branch.
        wt_path: Path to the branch's worktree, if any.

    Returns:
        A (staged, modified, unmerged, untracked) count tuple.
    """
    if not is_current and not wt_path:
        return (0, 0, 0, 0)

    if not is_current and wt_path is not None and not wt_path.exists():
        return (0, 0, 0, 0)

    cwd = None if is_current else wt_path
    result = git("status", "--porcelain", cwd=cwd)
    if result.ok:
        return count_file_statuses(result.stdout)
    return (0, 0, 0, 0)


def collect_branch_data(
    *,
    show_all: bool,
    current_porcelain: str | None = None,
    stashes: dict[str, int] | None = None,
) -> list[BranchRow]:
    """Collect metrics for all local branches.

    Gathers ahead/behind counts relative to the default branch and any remote
    tracking ref, plus working-tree file counts for current and worktree branches.
    Inactive branches (all metrics zero) are excluded unless show_all is True.

    Args:
        show_all: When True, include branches with no activity.
        current_porcelain: Pre-fetched porcelain output for the current branch,
            to avoid a redundant git status call when the caller already has it.
        stashes: Pre-fetched stash counts per branch. If None, fetched internally.

    Returns:
        A list of BranchRow instances sorted with the current branch first.
    """
    # Imported here because both modules import this one
    from gx.lib.log_context import read_branch_refs
    from gx.lib.worktree import list_worktrees

    cur = current_branch()
    target = default_branch()
    base = comparison_ref(target)
    refs = read_branch_refs()
    if stashes is None:
        stashes = stash_counts()
    worktrees = list_worktrees()

    wt_map: dict[str, Path] = {}
    for wt in worktrees:
        if wt.branch and not wt.is_main:
            wt_map[wt.branch] = wt.path
    for wt in worktrees:
        if wt.is_main and wt.branch:
            wt_map[wt.branch] = wt.path
            break

    rows: list[BranchRow] = []
    for branch in sorted(refs.tips):
        is_current = branch == cur
        at_ahead, at_behind = (0, 0) if branch == target else ahead_behind(branch, base)
        tracking = refs.tracking.get(branch)
        upstream_gone = tracking is not None and tracking.gone
        has_live_upstream = tracking is not None and not tracking.gone

        wt_path = wt_map.get(branch)
        if is_current and current_porcelain is not None:
            staged, modified, unmerged, untracked = count_file_statuses(current_porcelain)
        else:
            staged, modified, unmerged, untracked = branch_file_statuses(
                is_current=is_current, wt_path=wt_path
            )

        # Compares with the local default branch only, where `gx clean` also reads its upstream.
        # Unlike clean, this also marks the current branch and worktree branches.
        is_merged = (
            branch != target
            and branch not in config.protected_branches
            and at_ahead == 0
            and tracking is not None
        )

        row = BranchRow(
            branch=branch,
            target=target,
            ahead_target=at_ahead,
            behind_target=at_behind,
            ahead_remote=tracking.ahead if has_live_upstream and tracking else None,
            behind_remote=tracking.behind if has_live_upstream and tracking else None,
            staged=staged,
            modified=modified,
            unmerged=unmerged,
            untracked=untracked,
            stashes=stashes.get(branch, 0),
            is_current=is_current,
            is_worktree=wt_path is not None and not is_current,
            tracking_ref=tracking.upstream if tracking else None,
            upstream_gone=upstream_gone,
            is_merged=is_merged,
            last_commit_time=refs.commit_times.get(branch),
        )

        if show_all or row.is_active or is_current:
            rows.append(row)

    rows.sort(key=lambda r: (not r.is_current, r.branch))
    return rows
