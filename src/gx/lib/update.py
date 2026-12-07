"""Find and update the default branch of many git repositories for `gx update`.

Engine functions here never print, prompt, or exit. Each takes the repository path and passes it
to git, so the process working folder never changes and fetches can run in threads.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from nclutils.git import (
    NotARepoError,
    ahead_behind,
    branch_exists,
    current_branch,
    is_rebase_in_progress,
    tracking_branch,
)
from nclutils.git import default_branch as remote_default_branch
from nclutils.sh import ShellCommandError

from gx.lib.branch import has_commits, ref_exists, upstream_ref_name
from gx.lib.errors import (
    FastForwardError,
    FetchError,
    ReconcileFailedError,
    ReconcileStoppedError,
    StashError,
    StashRestoreError,
    SubmoduleUpdateError,
    SyncError,
)
from gx.lib.git import git
from gx.lib.sync import (
    Strategy,
    SyncState,
    abort_operation,
    classify_sync_state,
    conflicted_paths,
    fast_forward_to,
    fetch,
    is_merge_in_progress,
    run_reconcile,
)
from gx.lib.workspace import pop_stash, run_submodule_update, stash_changes
from gx.lib.worktree import checked_out_branches, read_worktree_entries

if TYPE_CHECKING:
    import re
    from collections.abc import Callable, Sequence

# Details shown to the user for each repository. A template's placeholders are filled with
# str.format, so tests build the same text from the same constant.
NO_COMMITS_DETAIL = "Repository has no commits"
NO_DEFAULT_BRANCH_DETAIL = "No default branch found"
TRACKS_LOCAL_BRANCH_DETAIL = "Default branch tracks a local branch"
MISSING_REMOTE_DETAIL = "No upstream: remote '{remote}' does not exist"
MISSING_UPSTREAM_REF_DETAIL = "No upstream: {upstream_ref} does not exist"
DETACHED_HEAD_DETAIL = "HEAD is detached"
REBASE_IN_PROGRESS_DETAIL = "Rebase in progress. Finish or abort it first"
MERGE_IN_PROGRESS_DETAIL = "Merge in progress. Finish or abort it first"
FETCHED_DETAIL = "Fetched {remote}"
FETCH_FAILED_DETAIL = "Could not fetch {remote}"
READ_HEAD_FAILED_DETAIL = "Could not read the current commit"
STASH_FAILED_DETAIL = "Could not stash local changes"
FAST_FORWARD_DETAIL = "Fast-forward {commits}"
WOULD_FAST_FORWARD_DETAIL = "Would fast-forward {commits}"
REBASE_DETAIL = "Rebase {local_commits} onto {new_commits}"
WOULD_REBASE_DETAIL = "Would rebase {local_commits} onto {new_commits}"
MERGE_DETAIL = "Merge {new_commits}"
WOULD_MERGE_DETAIL = "Would merge {new_commits}"
DIVERGED_FF_ONLY_DETAIL = (
    "{branch} has diverged from {upstream_ref} and integrate.strategy is ff-only"
)
RUN_GX_PULL_DETAIL = "Run 'gx pull' in the repository"
FEATURE_BRANCH_DIVERGED_DETAIL = "On branch {current}, {default} has diverged from {upstream_ref}"
FEATURE_BRANCH_FAST_FORWARD_DETAIL = "On branch {current}, fast-forward {default} {commits}"
FEATURE_BRANCH_WOULD_FAST_FORWARD_DETAIL = (
    "On branch {current}, would fast-forward {default} {commits}"
)
CHECKED_OUT_ELSEWHERE_DETAIL = "{default} is checked out in another worktree"
FAST_FORWARD_BRANCH_FAILED_DETAIL = "Could not fast-forward {default}"
HOOK_STOPPED_DETAIL = "A git hook stopped the {operation}"
CONFLICT_DETAIL = "{operation} conflict"
CONFLICT_IN_PATHS_DETAIL = "{operation} conflict in {paths}"
NOT_ABORTED_DETAIL = "The {operation} could not be aborted. Finish or abort it by hand"
CHANGES_IN_STASH_DETAIL = "Your changes are kept in the stash"
SUBMODULE_FAILED_DETAIL = "Submodule update failed: {reason}"
STASH_CONFLICT_DETAIL = "Updated upstream conflicts with your uncommitted changes"
RESET_FAILED_DETAIL = "Could not reset to {commit}: {reason}"
RESTORED_DETAIL = "Restored as before the run. Run 'gx pull' in the repository"
KEPT_IN_STASH_DETAIL = "Your changes are kept in the stash. Run 'git stash pop' in the repository"

# Makes SSH fail instead of asking for a passphrase or a host key, which nobody answers in cron
SSH_BATCH_MODE_SETTING = "core.sshCommand=ssh -o BatchMode=yes"

# Prefixes of the git stderr lines that say what went wrong
_ERROR_LINE_PREFIXES = ("fatal:", "error:", " ! ")


@dataclass(frozen=True)
class DiscoveryResult:
    """Outcome of searching folders for repositories.

    Attributes:
        repositories: Main checkouts found, deduplicated and sorted.
        missing_folders: Given folders that do not exist.
        unreadable_folders: Folders that are not directories or cannot be listed.
    """

    repositories: tuple[Path, ...]
    missing_folders: tuple[Path, ...]
    unreadable_folders: tuple[Path, ...]


def _add_if_main_checkout(
    folder: Path, *, git_entry_mode: int, found: dict[Path, Path], unreadable: list[Path]
) -> None:
    """Record a repository folder when it is a main checkout, keyed by its shared git folder.

    A `.git` folder is a main checkout and needs no git call. A `.git` file is a main checkout
    made with `--separate-git-dir` only when its git folder is also its common git folder and
    no superproject holds it; otherwise it is a linked worktree or a submodule.
    """
    if stat.S_ISDIR(git_entry_mode):
        found.setdefault((folder / ".git").resolve(), folder)
        return

    result = git(
        "rev-parse",
        "--git-dir",
        "--git-common-dir",
        "--show-superproject-working-tree",
        cwd=folder,
    )
    lines = result.stdout.splitlines()
    if not result.ok or len(lines) < 2:  # noqa: PLR2004
        unreadable.append(folder)
        return
    git_dir, common_dir = ((folder / line).resolve() for line in lines[:2])
    in_superproject = len(lines) > 2  # noqa: PLR2004
    if git_dir == common_dir and not in_superproject:
        found.setdefault(common_dir, folder)


def _collect_if_repository(
    folder: Path, *, included: bool, found: dict[Path, Path], unreadable: list[Path]
) -> bool:
    """Record `folder` when it is a main checkout, telling the caller whether to stop descending.

    Args:
        folder: The folder to check.
        included: Whether the path filter keeps this folder if it is a repository.
        found: Main checkouts found so far, keyed by their shared git folder.
        unreadable: Folders that could not be read so far.

    Returns:
        bool: True when `folder` holds a `.git` entry and is a repository boundary.
    """
    try:
        git_entry_mode = (folder / ".git").stat().st_mode
    except OSError:
        return False
    if included:
        _add_if_main_checkout(
            folder, git_entry_mode=git_entry_mode, found=found, unreadable=unreadable
        )
    return True


def _walk(
    folder: Path,
    *,
    root: Path,
    levels_left: int,
    path_filter: re.Pattern[str] | None,
    found: dict[Path, Path],
    unreadable: list[Path],
) -> None:
    """Collect repositories among the children of `folder`, recursing while levels remain."""
    try:
        # A directory entry knows its own type, which saves a stat for each child
        with os.scandir(folder) as entries:
            children = sorted(
                Path(entry.path)
                for entry in entries
                if not entry.name.startswith(".") and entry.is_dir()
            )
    except OSError:
        unreadable.append(folder)
        return

    for child in children:
        included = path_filter is None or bool(
            path_filter.search(child.relative_to(root).as_posix())
        )
        is_repository = _collect_if_repository(
            child, included=included, found=found, unreadable=unreadable
        )
        if not is_repository and levels_left > 1:
            _walk(
                child,
                root=root,
                levels_left=levels_left - 1,
                path_filter=path_filter,
                found=found,
                unreadable=unreadable,
            )


def find_repositories(
    folders: Sequence[Path], *, depth: int, path_filter: re.Pattern[str] | None
) -> DiscoveryResult:
    """Find git repositories under folders so `gx update` knows what to update.

    A folder holding a `.git` entry is a repository boundary and is never searched further. Only
    main checkouts are kept: linked worktrees and submodules are dropped, and repositories that
    share one git folder are reported once. Hidden child folders are skipped. A git subprocess
    runs only for a `.git` file, to tell a main checkout from a linked worktree or submodule.

    Args:
        folders: Folders to search, with `~` already expanded.
        depth: How many folder levels below each folder to search. 1 means direct children.
        path_filter: Pattern searched against each repository's path relative to the searched
            folder, as a POSIX string. None keeps every repository. A given folder that is
            itself a repository is always kept, since it has no relative path to match.

    Returns:
        DiscoveryResult: Repositories found, plus folders that were missing or unreadable.
    """
    found: dict[Path, Path] = {}
    missing: list[Path] = []
    unreadable: list[Path] = []

    for folder in folders:
        # Path.exists() raises PermissionError on Python 3.13 when a parent folder is not
        # searchable, so stat once and sort the error
        try:
            folder_mode = folder.stat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            missing.append(folder)
            continue
        except OSError:
            unreadable.append(folder)
            continue
        if not stat.S_ISDIR(folder_mode):
            unreadable.append(folder)
            continue
        if not _collect_if_repository(
            folder=folder, included=True, found=found, unreadable=unreadable
        ):
            _walk(
                folder,
                root=folder,
                levels_left=depth,
                path_filter=path_filter,
                found=found,
                unreadable=unreadable,
            )

    return DiscoveryResult(
        repositories=tuple(sorted(found.values())),
        missing_folders=tuple(missing),
        unreadable_folders=tuple(dict.fromkeys(unreadable)),
    )


class RepoOutcome(Enum):
    """What `gx update` did to one repository; values are the status words users see."""

    UPDATED = "updated"
    UP_TO_DATE = "up-to-date"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class RepoResult:
    """The outcome of updating one repository, with short details for the report.

    Attributes:
        repo: The repository folder.
        outcome: What happened.
        details: Sentences that explain the outcome, in display order.
    """

    repo: Path
    outcome: RepoOutcome
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class UpdateTarget:
    """A repository's default branch and the upstream it is updated from.

    Attributes:
        repo: The repository folder.
        default_branch: The local default branch.
        remote: The remote to fetch.
        remote_branch: The branch on that remote the default branch follows.
    """

    repo: Path
    default_branch: str
    remote: str
    remote_branch: str

    @property
    def upstream_ref(self) -> str:
        """Name the remote-tracking ref the default branch is compared with.

        Returns:
            str: A ref such as `origin/main`.
        """
        return upstream_ref_name(remote=self.remote, remote_branch=self.remote_branch)


def _find_update_branch(repo: Path, *, remote_name: str) -> str | None:
    """Find the default branch by a strict rule that never falls back to the current branch."""
    candidates = (remote_default_branch(cwd=repo, remote=remote_name), "main", "master")
    return next(
        (name for name in candidates if name and branch_exists(branch=name, cwd=repo)),
        None,
    )


def resolve_target(repo: Path, *, remote_name: str) -> UpdateTarget | RepoResult:
    """Decide which branch of a repository to update and from where, before anything is fetched.

    The default branch is the remote's HEAD, then a local `main`, then a local `master`, and must
    exist locally. Its upstream is its tracking branch, else `<remote_name>/<default branch>`.

    Args:
        repo: The repository folder.
        remote_name: The configured remote, used when the default branch has no tracking branch.

    Returns:
        UpdateTarget | RepoResult: The target to fetch and update, or a skipped result saying why.
    """
    if not has_commits(repo=repo):
        return _skipped(repo=repo, detail=NO_COMMITS_DETAIL)

    default = _find_update_branch(repo=repo, remote_name=remote_name)
    if default is None:
        return _skipped(repo=repo, detail=NO_DEFAULT_BRANCH_DETAIL)

    tracking = tracking_branch(branch=default, cwd=repo)
    if tracking is not None and tracking[0] == ".":
        return _skipped(repo=repo, detail=TRACKS_LOCAL_BRANCH_DETAIL)
    remote, remote_branch = tracking or (remote_name, default)

    if remote not in git("remote", cwd=repo).stdout.splitlines():
        return _skipped(repo=repo, detail=MISSING_REMOTE_DETAIL.format(remote=remote))
    return UpdateTarget(
        repo=repo, default_branch=default, remote=remote, remote_branch=remote_branch
    )


def _ssh_no_prompt_overrides(repo: Path) -> tuple[str, ...]:
    """Choose `-c` settings that stop SSH from prompting, unless the user picked an SSH command.

    `GIT_TERMINAL_PROMPT` stops only git's own credential prompt, not SSH's.
    """
    if os.environ.get("GIT_SSH_COMMAND") or os.environ.get("GIT_SSH"):
        return ()
    if git("config", "--get", "core.sshCommand", cwd=repo).ok:
        return ()
    return (SSH_BATCH_MODE_SETTING,)


def fetch_target(target: UpdateTarget) -> RepoResult | None:
    """Fetch a target's remote so the update phase compares against fresh refs.

    Safe to run in a worker thread: it neither prints nor changes the process working folder.

    Args:
        target: The repository to fetch.

    Returns:
        RepoResult | None: A failed result when the fetch failed, otherwise None.
    """
    try:
        fetch(
            remote=target.remote,
            repo=target.repo,
            config_overrides=_ssh_no_prompt_overrides(target.repo),
        )
    except FetchError as err:
        return failed_result(
            repo=target.repo,
            details=(FETCH_FAILED_DETAIL.format(remote=target.remote), *_reason(err.stderr)),
        )
    return None


def update_strategy(config_strategy: str) -> Strategy:
    """Choose how `gx update` reconciles a diverged default branch, which it never asks about.

    Args:
        config_strategy: The `integrate.strategy` setting.

    Returns:
        Strategy: Rebase for `rebase` and `ask`, otherwise the configured strategy.
    """
    return Strategy.REBASE if config_strategy == "ask" else Strategy(config_strategy)


def _commits(count: int, kind: str = "") -> str:
    noun = "commit" if count == 1 else "commits"
    return " ".join(part for part in (str(count), kind, noun) if part)


def failure_line(text: str) -> str:
    """Pick the one line of git's stderr that best says why a command failed, for a short report.

    Prefers a `fatal:`, `error:`, or ` ! ` line, skips `From <remote>` progress lines, and
    falls back to the first non-empty line.

    Args:
        text: Git's standard error output.

    Returns:
        str: The chosen line, stripped, or "" when the text has no content.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    marked = (line for line in lines if line.startswith(_ERROR_LINE_PREFIXES))
    unmarked = (line for line in lines if not line.startswith("From "))
    return (next(marked, None) or next(unmarked, None) or next(iter(lines), "")).strip()


def _skipped(*, repo: Path, detail: str) -> RepoResult:
    return RepoResult(repo=repo, outcome=RepoOutcome.SKIPPED, details=(detail,))


def _updated(*, repo: Path, detail: str) -> RepoResult:
    return RepoResult(repo=repo, outcome=RepoOutcome.UPDATED, details=(detail,))


def failed_result(*, repo: Path, details: Sequence[str]) -> RepoResult:
    """Build a failed result, so every failure in a run reads the same way in the report.

    Args:
        repo: The repository folder.
        details: Sentences that explain the failure, in display order.

    Returns:
        RepoResult: The failed result.
    """
    return RepoResult(repo=repo, outcome=RepoOutcome.FAILED, details=tuple(details))


def _reason(stderr: str) -> tuple[str, ...]:
    """Turn git's stderr into at most one detail, so an empty stderr adds no blank line."""
    line = failure_line(stderr)
    return (line,) if line else ()


def _restore_previous_state(repo: Path, *, head_before: str, stashed: bool) -> str:
    """Put the branch back on its old commit and restore stashed changes.

    Every untracked file is in the stash, so `git clean -fd` removes only files a failed pop or
    update left behind. Ignored files are kept.

    Returns:
        str: The detail that tells the user what state the repository is in.
    """
    # Also clears the conflicted index a failed stash pop leaves behind
    reset = git("reset", "--hard", head_before, cwd=repo)
    if not reset.ok:
        kept = f". {KEPT_IN_STASH_DETAIL}" if stashed else ""
        reset_failed = RESET_FAILED_DETAIL.format(
            commit=head_before[:12], reason=failure_line(reset.stderr)
        )
        return f"{reset_failed}{kept}"
    if not stashed:
        return RESTORED_DETAIL
    if not git("clean", "-fd", cwd=repo).ok:
        return KEPT_IN_STASH_DETAIL
    try:
        pop_stash(repo=repo)
    except StashRestoreError:
        return KEPT_IN_STASH_DETAIL
    return RESTORED_DETAIL


def _stopped_detail(err: ReconcileStoppedError, *, repo: Path) -> str:
    """Say what stopped the operation, naming the conflicted paths while the index still has them."""
    if err.stopped_by_hook:
        return HOOK_STOPPED_DETAIL.format(operation=err.operation)
    operation = err.operation.capitalize()
    try:
        paths = conflicted_paths(repo=repo)
    except SyncError:
        # The paths only enrich the detail; the abort that follows matters more
        paths = ()
    if paths:
        return CONFLICT_IN_PATHS_DETAIL.format(operation=operation, paths=", ".join(paths))
    return CONFLICT_DETAIL.format(operation=operation)


def _finish_update(repo: Path, *, stashed: bool) -> str | None:
    """Update submodules and restore the stash after the branch moved.

    Returns:
        str | None: Why finishing failed, or None when it succeeded.
    """
    try:
        run_submodule_update(repo=repo, config_overrides=_ssh_no_prompt_overrides(repo))
        if stashed:
            pop_stash(repo=repo)
    except SubmoduleUpdateError as err:
        return SUBMODULE_FAILED_DETAIL.format(reason=failure_line(err.stderr))
    except StashRestoreError:
        return STASH_CONFLICT_DETAIL
    return None


def _update_checked_out(
    target: UpdateTarget, *, operation: Callable[[], None], done_detail: str
) -> RepoResult:
    """Run an update on the checked-out default branch, stashing around it and undoing a failure.

    Args:
        target: The repository to update.
        operation: Moves the branch: a fast-forward, rebase, or merge.
        done_detail: The detail to report when everything succeeds.

    Returns:
        RepoResult: Updated, or failed with the repository as it was before the run.
    """
    repo = target.repo
    head = git("rev-parse", "HEAD", cwd=repo)
    if not head.ok:
        return failed_result(repo=repo, details=(READ_HEAD_FAILED_DETAIL, *_reason(head.stderr)))
    head_before = head.stdout
    try:
        stashed = stash_changes(repo=repo)
    except StashError as err:
        return failed_result(repo=repo, details=(STASH_FAILED_DETAIL, *_reason(err.stderr)))

    try:
        operation()
    except ReconcileStoppedError as err:
        failure = _stopped_detail(err=err, repo=repo)
        try:
            abort_operation(operation=err.operation, repo=repo)
        except SyncError:
            kept = (CHANGES_IN_STASH_DETAIL,) if stashed else ()
            return failed_result(
                repo=repo,
                details=(failure, NOT_ABORTED_DETAIL.format(operation=err.operation), *kept),
            )
    except (FastForwardError, ReconcileFailedError) as err:
        failure = failure_line(err.stderr) or str(err)
    except (NotARepoError, ShellCommandError, OSError) as err:
        # Handled here, not by the caller, because only this function knows changes are stashed
        failure = failure_line(str(err)) or type(err).__name__
    else:
        failure = _finish_update(repo=repo, stashed=stashed)
        if failure is None:
            return _updated(repo=repo, detail=done_detail)
    restored = _restore_previous_state(repo=repo, head_before=head_before, stashed=stashed)
    return failed_result(repo=repo, details=(failure, restored))


def _update_from_feature_branch(
    target: UpdateTarget, *, current: str, state: SyncState, behind: int, dry_run: bool
) -> RepoResult:
    """Fast-forward the default branch ref while a feature branch stays checked out."""
    repo, default = target.repo, target.default_branch
    if state is SyncState.UP_TO_DATE:
        return RepoResult(repo=repo, outcome=RepoOutcome.UP_TO_DATE)
    if state is SyncState.DIVERGED:
        return _skipped(
            repo=repo,
            detail=FEATURE_BRANCH_DIVERGED_DETAIL.format(
                current=current, default=default, upstream_ref=target.upstream_ref
            ),
        )

    if default in checked_out_branches(read_worktree_entries(repo=repo)):
        return _skipped(repo=repo, detail=CHECKED_OUT_ELSEWHERE_DETAIL.format(default=default))
    commits = _commits(count=behind)
    if dry_run:
        return _updated(
            repo=repo,
            detail=FEATURE_BRANCH_WOULD_FAST_FORWARD_DETAIL.format(
                current=current, default=default, commits=commits
            ),
        )

    # Unlike update-ref, a fetch into a local branch refuses anything but a fast-forward and
    # refuses a branch that any worktree has checked out. Submodules are left alone, since
    # their on-demand fetch would reach the network and could prompt over SSH.
    result = git(
        "fetch",
        "--no-recurse-submodules",
        ".",
        f"refs/remotes/{target.remote}/{target.remote_branch}:refs/heads/{default}",
        cwd=repo,
    )
    if not result.ok:
        return failed_result(
            repo=repo,
            details=(
                FAST_FORWARD_BRANCH_FAILED_DETAIL.format(default=default),
                *_reason(result.stderr),
            ),
        )
    return _updated(
        repo=repo,
        detail=FEATURE_BRANCH_FAST_FORWARD_DETAIL.format(
            current=current, default=default, commits=commits
        ),
    )


def _update_default_branch(
    target: UpdateTarget, *, strategy: Strategy, ahead: int, behind: int, dry_run: bool
) -> RepoResult:
    """Fast-forward or reconcile the checked-out default branch."""
    repo, upstream_ref = target.repo, target.upstream_ref
    state = classify_sync_state(ahead=ahead, behind=behind)
    if state is SyncState.UP_TO_DATE:
        return RepoResult(repo=repo, outcome=RepoOutcome.UP_TO_DATE)

    if state is SyncState.FAST_FORWARD:
        commits = _commits(count=behind)
        if dry_run:
            return _updated(repo=repo, detail=WOULD_FAST_FORWARD_DETAIL.format(commits=commits))
        return _update_checked_out(
            target,
            operation=lambda: fast_forward_to(target_ref=upstream_ref, repo=repo),
            done_detail=FAST_FORWARD_DETAIL.format(commits=commits),
        )

    if strategy is Strategy.FF_ONLY:
        return failed_result(
            repo=repo,
            details=(
                DIVERGED_FF_ONLY_DETAIL.format(
                    branch=target.default_branch, upstream_ref=upstream_ref
                ),
                RUN_GX_PULL_DETAIL,
            ),
        )
    new_commits = _commits(count=behind, kind="new")
    if strategy is Strategy.REBASE:
        local_commits = _commits(count=ahead, kind="local")
        detail = REBASE_DETAIL.format(local_commits=local_commits, new_commits=new_commits)
        dry_run_detail = WOULD_REBASE_DETAIL.format(
            local_commits=local_commits, new_commits=new_commits
        )
    else:
        detail = MERGE_DETAIL.format(new_commits=new_commits)
        dry_run_detail = WOULD_MERGE_DETAIL.format(new_commits=new_commits)
    if dry_run:
        return _updated(repo=repo, detail=dry_run_detail)
    return _update_checked_out(
        target,
        operation=lambda: run_reconcile(strategy=strategy, target_ref=upstream_ref, repo=repo),
        done_detail=detail,
    )


def update_repository(target: UpdateTarget, *, strategy: Strategy, dry_run: bool) -> RepoResult:
    """Bring a repository's default branch up to date with its fetched upstream.

    Never touches a feature branch. A failure leaves the repository as it was before the run.
    In dry run, reads the state and reports what would happen, changing nothing.

    Args:
        target: The repository, already fetched.
        strategy: How to reconcile a diverged default branch that is checked out.
        dry_run: Whether to only report what would happen.

    Returns:
        RepoResult: What happened, with details for the report.
    """
    repo = target.repo
    if is_rebase_in_progress(repo):
        return failed_result(repo=repo, details=(REBASE_IN_PROGRESS_DETAIL,))
    if is_merge_in_progress(repo):
        return failed_result(repo=repo, details=(MERGE_IN_PROGRESS_DETAIL,))

    current = current_branch(cwd=repo)
    if current is None:
        return _skipped(repo=repo, detail=DETACHED_HEAD_DETAIL)
    if not ref_exists(ref=target.upstream_ref, repo=repo):
        return _skipped(
            repo=repo, detail=MISSING_UPSTREAM_REF_DETAIL.format(upstream_ref=target.upstream_ref)
        )

    ahead, behind = ahead_behind(left=target.default_branch, right=target.upstream_ref, cwd=repo)
    if current != target.default_branch:
        return _update_from_feature_branch(
            target,
            current=current,
            state=classify_sync_state(ahead=ahead, behind=behind),
            behind=behind,
            dry_run=dry_run,
        )
    return _update_default_branch(
        target, strategy=strategy, ahead=ahead, behind=behind, dry_run=dry_run
    )
