"""Stale branch and worktree analysis for cleanup.

Provides StaleAnalyzer which identifies branches and worktrees eligible for
cleanup based on merge status, upstream deletion, or emptiness. Used by the
clean command.

Usage:
    from gx.lib.stale_analyzer import CleanCandidate, StaleAnalyzer

    analyzer = StaleAnalyzer(protected=frozenset({"main"}), force=False)
    analysis = analyzer.analyze()
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from nclutils.git import (
    all_local_branches,
    gone_branches,
    is_dirty,
    is_empty_branch,
    merged_branches,
    tracking_branch,
)

from gx.lib.branch import comparison_ref, default_branch, has_commits
from gx.lib.worktree import checked_out_branches, list_worktrees, read_worktree_entries

if TYPE_CHECKING:
    from gx.constants import StaleReason
    from gx.lib.worktree import WorktreeEntry, WorktreeInfo


@dataclass(frozen=True)
class CleanCandidate:
    """A branch or worktree identified for cleanup.

    Attributes:
        branch: The branch name.
        reason: Why it's stale ('merged', 'gone', or 'empty').
        worktree: The WorktreeInfo if this candidate is a worktree, None for standalone branches.
    """

    branch: str
    reason: StaleReason
    worktree: WorktreeInfo | None = None


class StaleAnalysis(NamedTuple):
    """What `StaleAnalyzer.analyze` found, split by how clean should treat each item.

    Attributes:
        worktrees: Stale worktrees to remove along with their branches.
        branches: Stale standalone branches to delete.
        skipped: Stale worktrees left alone because they have uncommitted changes.
    """

    worktrees: list[CleanCandidate]
    branches: list[CleanCandidate]
    skipped: list[CleanCandidate]


class StaleWorktrees(NamedTuple):
    """Stale worktrees, split into those to remove and dirty ones to skip."""

    candidates: list[CleanCandidate]
    skipped: list[CleanCandidate]


def _classify_stale(*, is_gone: bool, is_merged: bool, is_empty_branch: bool) -> StaleReason | None:
    """Determine why a branch is stale based on three status flags.

    Priority: gone > merged > empty. Returns None if none apply.
    """
    if is_gone:
        return "gone"
    if is_merged:
        return "merged"
    if is_empty_branch:
        return "empty"
    return None


class StaleAnalyzer:
    """Identify stale branches and worktrees eligible for cleanup.

    Analyzes local branches and worktrees to find those that are merged, gone
    (upstream deleted), or empty (zero commits ahead of default branch). Respects
    protected branch names and dirty worktree status.

    Args:
        protected: Branch names that must never be cleaned.
        force: If True, include dirty worktrees as candidates instead of skipping them.
    """

    def __init__(self, protected: frozenset[str], *, force: bool = False) -> None:
        self.protected = protected
        self.force = force

    def analyze(self) -> StaleAnalysis:
        """Run full analysis and return stale worktrees, branches, and skipped items.

        Returns:
            StaleAnalysis: Worktree candidates, branch candidates, and skipped dirty worktrees.
        """
        # An unborn HEAD has no commits, so there is nothing stale to clean and
        # the merged/empty queries would abort against a ref with no commit object.
        if not has_commits():
            return StaleAnalysis(worktrees=[], branches=[], skipped=[])

        target = default_branch()
        entries = read_worktree_entries()
        stale_worktrees = self._find_stale_worktrees(target=target, entries=entries)
        # Git cannot delete a branch checked out in any worktree, including the main one
        # and locked ones whose folder is gone, which `list_worktrees` leaves out.
        worktree_branch_names = (
            {c.branch for c in stale_worktrees.candidates}
            | {c.branch for c in stale_worktrees.skipped}
            | checked_out_branches(entries)
        )
        br_candidates = self._find_stale_branches(worktree_branch_names, target)
        return StaleAnalysis(
            worktrees=stale_worktrees.candidates,
            branches=br_candidates,
            skipped=stale_worktrees.skipped,
        )

    def _find_stale_worktrees(self, target: str, entries: list[WorktreeEntry]) -> StaleWorktrees:
        """Identify stale worktrees for cleanup.

        Args:
            target: The default branch that worktree branches are compared against.
            entries: Worktree registrations read once by `analyze`.

        Returns:
            StaleWorktrees: Candidates, plus dirty worktrees skipped when force=False.
        """
        worktrees = list_worktrees(entries)
        if not worktrees:
            return StaleWorktrees(candidates=[], skipped=[])

        candidates: list[CleanCandidate] = []
        skipped: list[CleanCandidate] = []

        for wt in worktrees:
            # `git worktree remove` refuses a locked worktree, so clean leaves it alone.
            if wt.is_main or wt.is_bare or wt.is_locked or wt.branch is None:
                continue

            if wt.branch in self.protected or wt.branch == target:
                continue

            reason = _classify_stale(
                is_gone=wt.is_gone, is_merged=wt.is_merged, is_empty_branch=wt.is_empty
            )
            if reason is None:
                continue

            if reason != "gone" and tracking_branch(wt.branch) is None:
                continue

            candidate = CleanCandidate(branch=wt.branch, reason=reason, worktree=wt)

            if is_dirty(cwd=wt.path) and not self.force:
                skipped.append(candidate)
            else:
                candidates.append(candidate)

        return StaleWorktrees(candidates=candidates, skipped=skipped)

    def _find_stale_branches(
        self, worktree_branches: set[str], target: str
    ) -> list[CleanCandidate]:
        """Identify stale standalone branches (not tied to a worktree).

        Args:
            worktree_branches: Branches checked out in a worktree, which git cannot delete.
            target: The default branch that branches are compared against.
        """
        merged = merged_branches(comparison_ref(target))
        gone = gone_branches()

        all_branches = all_local_branches()
        candidates: list[CleanCandidate] = []

        for branch in sorted(all_branches):
            # `git branch --merged <target>` lists the target itself, so it must be excluded here.
            if branch == target or branch in self.protected or branch in worktree_branches:
                continue

            reason = _classify_stale(
                is_gone=branch in gone,
                is_merged=branch in merged,
                is_empty_branch=branch not in gone
                and branch not in merged
                and is_empty_branch(branch, target),
            )
            if reason is None:
                continue

            if reason != "gone" and tracking_branch(branch) is None:
                continue

            candidates.append(CleanCandidate(branch=branch, reason=reason))

        return candidates
