"""Unit tests for the reconcile helpers in gx.lib.sync."""

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
import typer
from nclutils.git import is_rebase_in_progress
from nclutils.sh import CompletedCommand

from gx.lib.errors import ReconcileStoppedError, SyncError
from gx.lib.sync import (
    Strategy,
    SyncState,
    abort_operation,
    classify_sync_state,
    conflicted_paths,
    execute_reconcile,
    is_merge_in_progress,
    needs_force_push,
    resolve_strategy,
    run_reconcile,
)
from tests.conftest import (
    _run_git,
    create_tmp_branch,
    create_tmp_commit,
    push_tmp_branch,
    push_tmp_remote_commit,
)


@pytest.mark.parametrize(
    ("ahead", "behind", "expected"),
    [
        (0, 0, SyncState.UP_TO_DATE),
        (3, 0, SyncState.UP_TO_DATE),
        (0, 2, SyncState.FAST_FORWARD),
        (2, 2, SyncState.DIVERGED),
    ],
)
def test_classify_sync_state(ahead: int, behind: int, expected: SyncState) -> None:
    """Verify ahead/behind counts map to the correct sync state."""
    # When / Then
    assert classify_sync_state(ahead, behind) == expected


def test_resolve_strategy_flag_wins_over_config() -> None:
    """Verify an explicit flag overrides the config default."""
    # Given a rebase flag and a merge config default
    # When resolving
    result = resolve_strategy(rebase=True, merge=False, ff_only=False, config_strategy="merge")
    # Then the flag wins
    assert result is Strategy.REBASE


def test_resolve_strategy_config_used_when_no_flag() -> None:
    """Verify the config default applies when no flag is given."""
    # When resolving with only a config value
    result = resolve_strategy(rebase=False, merge=False, ff_only=False, config_strategy="merge")
    # Then the config value is used
    assert result is Strategy.MERGE


def test_resolve_strategy_ff_only_config() -> None:
    """Verify the ff-only config value resolves to the FF_ONLY strategy."""
    result = resolve_strategy(rebase=False, merge=False, ff_only=False, config_strategy="ff-only")
    assert result is Strategy.FF_ONLY


def test_resolve_strategy_ask_returns_none() -> None:
    """Verify 'ask' with no flag returns None so the caller prompts."""
    result = resolve_strategy(rebase=False, merge=False, ff_only=False, config_strategy="ask")
    assert result is None


def test_resolve_strategy_ff_only_flag() -> None:
    """Verify the --ff-only flag resolves to FF_ONLY."""
    result = resolve_strategy(rebase=False, merge=False, ff_only=True, config_strategy="ask")
    assert result is Strategy.FF_ONLY


def test_resolve_strategy_merge_flag() -> None:
    """Verify the merge flag resolves to MERGE."""
    # When resolving with only the merge flag
    result = resolve_strategy(rebase=False, merge=True, ff_only=False, config_strategy="ask")
    # Then merge strategy is returned
    assert result is Strategy.MERGE


def test_resolve_strategy_flag_precedence_rebase_over_merge() -> None:
    """Verify rebase flag takes precedence over merge flag."""
    # When both rebase and merge flags are set
    result = resolve_strategy(rebase=True, merge=True, ff_only=False, config_strategy="ask")
    # Then rebase wins
    assert result is Strategy.REBASE


def test_is_merge_in_progress_false_when_clean(tmp_git_repo: Path) -> None:
    """Verify no merge is reported in a clean repo."""
    # Then
    assert is_merge_in_progress() is False


def test_needs_force_push_true_after_diverged_rebase(tmp_git_repo: Path) -> None:
    """Verify force-push is flagged when upstream is not an ancestor of HEAD."""
    # Given a feature branch pushed, then rewritten so its upstream diverges
    create_tmp_branch(tmp_git_repo, "feature")
    create_tmp_commit(tmp_git_repo)
    push_tmp_branch(tmp_git_repo)
    # amend to rewrite the pushed commit so origin/feature is no longer an ancestor
    subprocess.run(
        ["git", "commit", "--amend", "-m", "rewritten"],  # noqa: S607
        cwd=tmp_git_repo,
        check=True,
        capture_output=True,
        text=True,
    )
    # When / Then
    assert needs_force_push("origin/feature") is True


@pytest.mark.parametrize(
    ("strategy", "stdout", "has_unmerged", "expected_heading"),
    [
        (Strategy.MERGE, "", True, "Merge conflict detected"),
        (
            Strategy.MERGE,
            "CONFLICT (content): Merge conflict in f",
            False,
            "Merge conflict detected",
        ),
        (Strategy.MERGE, "", False, "A git hook stopped the merge"),
        (Strategy.REBASE, "", False, "Rebase conflict detected"),
    ],
)
def test_execute_reconcile_tells_conflict_from_hook_stop(
    mocker,
    capsys: pytest.CaptureFixture[str],
    strategy: Strategy,
    stdout: str,
    has_unmerged: bool,
    expected_heading: str,
) -> None:
    """Verify only a merge with no conflict in the index or output is reported as a hook stop."""
    # Given an operation left in progress, with conflicts possibly staged by rerere.autoUpdate
    mocker.patch("gx.lib.sync.is_rebase_in_progress", autospec=True, return_value=True)
    mocker.patch("gx.lib.sync.has_unmerged_paths", autospec=True, return_value=has_unmerged)
    mocker.patch(
        "gx.lib.sync.git",
        autospec=True,
        return_value=CompletedCommand(
            argv=("git", strategy.value),
            returncode=1,
            stdout=stdout,
            stderr="",
            duration=0.0,
            cwd=None,
        ),
    )

    # When
    with pytest.raises(typer.Exit):
        execute_reconcile(strategy=strategy, target_ref="origin/main")

    # Then
    assert expected_heading in capsys.readouterr().err


def _create_conflicting_remote_commit(repo: Path) -> None:
    """Commit remote-change.txt locally with text that conflicts with the remote's commit."""
    push_tmp_remote_commit(repo)
    (repo / "remote-change.txt").write_text("from local")
    _run_git("add", "remote-change.txt", cwd=repo)
    _run_git("commit", "-m", "local commit", cwd=repo)
    _run_git("fetch", "origin", cwd=repo)


@pytest.mark.parametrize("strategy", [Strategy.REBASE, Strategy.MERGE])
def test_run_reconcile_leaves_a_conflict_for_the_caller_to_abort(
    tmp_git_repo: Path, strategy: Strategy
) -> None:
    """Verify a conflict stays in progress with its paths listed until the caller aborts it."""
    # Given a local commit and a remote commit that edit the same file differently
    _create_conflicting_remote_commit(tmp_git_repo)
    head_before = _run_git("rev-parse", "HEAD", cwd=tmp_git_repo).stdout
    is_in_progress = is_rebase_in_progress if strategy is Strategy.REBASE else is_merge_in_progress

    # When the reconcile stops
    with pytest.raises(ReconcileStoppedError) as exc_info:
        run_reconcile(strategy=strategy, target_ref="origin/main", repo=tmp_git_repo)

    # Then it is left in progress, naming the conflicted path
    err = exc_info.value
    assert err.operation == strategy.value
    assert err.stopped_by_hook is False
    assert is_in_progress(tmp_git_repo)
    assert conflicted_paths(repo=tmp_git_repo) == ("remote-change.txt",)

    # When the caller aborts it, Then the branch is back where it started
    abort_operation(err.operation, repo=tmp_git_repo)
    assert not is_in_progress(tmp_git_repo)
    assert _run_git("rev-parse", "HEAD", cwd=tmp_git_repo).stdout == head_before


@pytest.mark.parametrize(
    "undo_step",
    [
        pytest.param(lambda repo: conflicted_paths(repo=repo), id="conflicted-paths"),
        pytest.param(lambda repo: abort_operation("rebase", repo=repo), id="abort"),
    ],
)
def test_undo_steps_raise_when_git_fails(
    tmp_path: Path, undo_step: Callable[[Path], object]
) -> None:
    """Verify a failed git call raises instead of reporting nothing to list or abort."""
    # Given a folder that is not a repository
    folder = tmp_path / "plain"
    folder.mkdir()

    # When / Then
    with pytest.raises(SyncError, match="expected exit code 0"):
        undo_step(folder)
