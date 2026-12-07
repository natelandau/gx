"""Integration tests for gx update against real repositories with bare remotes."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from nclutils.git import NotARepoError
from typer.testing import CliRunner

import gx.commands.update as update_command
from gx.cli import app
from gx.commands.update import MISSING_FOLDER_MESSAGE
from gx.lib.errors import StashRestoreError, SubmoduleUpdateError
from gx.lib.update import (
    CHECKED_OUT_ELSEWHERE_DETAIL,
    CONFLICT_IN_PATHS_DETAIL,
    DETACHED_HEAD_DETAIL,
    DIVERGED_FF_ONLY_DETAIL,
    FAST_FORWARD_DETAIL,
    FEATURE_BRANCH_DIVERGED_DETAIL,
    FEATURE_BRANCH_FAST_FORWARD_DETAIL,
    FEATURE_BRANCH_WOULD_FAST_FORWARD_DETAIL,
    FETCHED_DETAIL,
    KEPT_IN_STASH_DETAIL,
    MERGE_DETAIL,
    MERGE_IN_PROGRESS_DETAIL,
    MISSING_REMOTE_DETAIL,
    NO_COMMITS_DETAIL,
    NO_DEFAULT_BRANCH_DETAIL,
    REBASE_DETAIL,
    RESTORED_DETAIL,
    STASH_CONFLICT_DETAIL,
    SUBMODULE_FAILED_DETAIL,
    TRACKS_LOCAL_BRANCH_DETAIL,
    WOULD_FAST_FORWARD_DETAIL,
    WOULD_REBASE_DETAIL,
)
from gx.lib.update_report import WOULD_UPDATE_LABEL, display_path, join_log_details
from tests.conftest import (
    _run_git,
    create_tmp_branch,
    create_tmp_commit,
    create_tmp_repo_with_remote,
    push_tmp_commit_to_remote,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

runner = CliRunner()

LOG_LINE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d \S+ +\S.*$")


def _logged(template: str, **fields: str) -> str:
    """Build a detail as a log-mode line shows it, from the constant the code uses."""
    return join_log_details((template.format(**fields),))


@dataclass(frozen=True)
class RepoSet:
    """Repositories under one searched folder, each with its own bare remote."""

    folder: Path
    repos: dict[str, Path]
    remotes: dict[str, Path]


def _make_repo_set(tmp_path: Path, *names: str) -> RepoSet:
    folder = tmp_path / "repos"
    repos: dict[str, Path] = {}
    remotes: dict[str, Path] = {}
    for name in names:
        remotes[name] = tmp_path / "remotes" / f"{name}.git"
        repos[name] = create_tmp_repo_with_remote(folder / name, remotes[name])
    return RepoSet(folder=folder, repos=repos, remotes=remotes)


def _git_out(repo: Path, *args: str) -> str:
    return _run_git(*args, cwd=repo).stdout


def _try_git(repo: Path, *args: str) -> None:
    """Run a git command that is expected to stop, such as a conflicting merge."""
    with contextlib.suppress(subprocess.CalledProcessError):
        _run_git(*args, cwd=repo)


def _snapshot(repo: Path, *, ref_pattern: str = "refs/heads") -> tuple[str, str, str, str]:
    """Capture branch refs, stash, working tree, and HEAD, to prove a run changed nothing."""
    return (
        _git_out(repo, "for-each-ref", ref_pattern),
        _git_out(repo, "stash", "list"),
        _git_out(repo, "status", "--porcelain"),
        _git_out(repo, "branch", "--show-current"),
    )


def _branch_heads(repo: Path) -> dict[str, str]:
    """Map each local branch ref to its commit."""
    lines = _git_out(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")
    return dict(line.split(" ", 1) for line in lines.splitlines())


def _line_for(output: str, repo: Path) -> tuple[str, str]:
    """Return the status word and detail that a log-mode run printed for one repository."""
    shown = display_path(repo)
    for line in output.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) == 3 and (parts[2] == shown or parts[2].startswith(f"{shown}  ")):
            return parts[1], parts[2].removeprefix(shown).strip()
    msg = f"No line for {shown} in output:\n{output}"
    raise AssertionError(msg)


def _ahead_only(repo: Path, _remote: Path) -> None:
    create_tmp_commit(repo, "local only")


def _behind(_repo: Path, remote: Path) -> None:
    push_tmp_commit_to_remote(remote)


def _behind_dirty(repo: Path, remote: Path) -> None:
    push_tmp_commit_to_remote(remote)
    (repo / "README.md").write_text("local edit\n")
    (repo / "untracked.txt").write_text("untracked\n")


def _diverged_on_default(repo: Path, remote: Path) -> None:
    create_tmp_commit(repo, "local work")
    push_tmp_commit_to_remote(remote)
    (repo / "README.md").write_text("local edit\n")


def _feature_default_behind(repo: Path, remote: Path) -> None:
    create_tmp_branch(repo, "feat")
    (repo / "README.md").write_text("feature edit\n")
    push_tmp_commit_to_remote(remote)


def _feature_default_diverged(repo: Path, remote: Path) -> None:
    create_tmp_commit(repo, "local work on main")
    create_tmp_branch(repo, "feat")
    push_tmp_commit_to_remote(remote)


def _feature_default_in_worktree(repo: Path, remote: Path) -> None:
    create_tmp_branch(repo, "feat")
    _run_git("worktree", "add", str(repo.parent.parent / "main-worktree"), "main", cwd=repo)
    push_tmp_commit_to_remote(remote)


def _detached(repo: Path, remote: Path) -> None:
    _run_git("checkout", "--detach", "HEAD", cwd=repo)
    push_tmp_commit_to_remote(remote)


def _no_upstream_remote(repo: Path, _remote: Path) -> None:
    _run_git("remote", "remove", "origin", cwd=repo)


def _tracks_local_branch(repo: Path, _remote: Path) -> None:
    _run_git("branch", "base", cwd=repo)
    _run_git("branch", "--set-upstream-to=base", "main", cwd=repo)


def _no_default_branch(repo: Path, remote: Path) -> None:
    _run_git("branch", "-m", "main", "trunk", cwd=repo)
    create_tmp_branch(repo, "feat")
    push_tmp_commit_to_remote(remote)


def _merge_in_progress(repo: Path, remote: Path) -> None:
    create_tmp_branch(repo, "other")
    (repo / "README.md").write_text("other\n")
    _run_git("commit", "-am", "other", cwd=repo)
    _run_git("checkout", "main", cwd=repo)
    (repo / "README.md").write_text("main\n")
    _run_git("commit", "-am", "main", cwd=repo)
    _try_git(repo, "merge", "other")
    push_tmp_commit_to_remote(remote)


def _no_commits(repo: Path, _remote: Path) -> None:
    shutil.rmtree(repo / ".git")
    _run_git("init", "-b", "main", str(repo))


def _remote_head_without_local_branch(repo: Path, remote: Path) -> None:
    _run_git("push", "origin", "main:develop", cwd=repo)
    _run_git("remote", "set-head", "origin", "develop", cwd=repo)
    push_tmp_commit_to_remote(remote)


@pytest.mark.parametrize(
    ("setup", "integrate_strategy", "status", "detail"),
    [
        pytest.param(lambda _r, _m: None, "ask", "up-to-date", "", id="default-up-to-date"),
        pytest.param(_ahead_only, "ask", "up-to-date", "", id="default-only-ahead"),
        pytest.param(
            _behind,
            "ask",
            "updated",
            _logged(FAST_FORWARD_DETAIL, commits="1 commit"),
            id="default-behind",
        ),
        pytest.param(
            _behind_dirty,
            "ask",
            "updated",
            _logged(FAST_FORWARD_DETAIL, commits="1 commit"),
            id="default-behind-dirty",
        ),
        pytest.param(
            _diverged_on_default,
            "ask",
            "updated",
            _logged(REBASE_DETAIL, local_commits="1 local commit", new_commits="1 new commit"),
            id="default-diverged-rebases",
        ),
        pytest.param(
            _diverged_on_default,
            "merge",
            "updated",
            _logged(MERGE_DETAIL, new_commits="1 new commit"),
            id="default-diverged-merges",
        ),
        pytest.param(
            _diverged_on_default,
            "ff-only",
            "failed",
            _logged(DIVERGED_FF_ONLY_DETAIL, branch="main", upstream_ref="origin/main"),
            id="default-diverged-ff-only",
        ),
        pytest.param(
            _feature_default_behind,
            "ask",
            "updated",
            _logged(
                FEATURE_BRANCH_FAST_FORWARD_DETAIL,
                current="feat",
                default="main",
                commits="1 commit",
            ),
            id="feature-default-behind",
        ),
        pytest.param(
            _feature_default_diverged,
            "ask",
            "skipped",
            _logged(
                FEATURE_BRANCH_DIVERGED_DETAIL,
                current="feat",
                default="main",
                upstream_ref="origin/main",
            ),
            id="feature-default-diverged",
        ),
        pytest.param(
            _feature_default_in_worktree,
            "ask",
            "skipped",
            _logged(CHECKED_OUT_ELSEWHERE_DETAIL, default="main"),
            id="feature-default-in-worktree",
        ),
        pytest.param(
            _detached, "ask", "skipped", _logged(DETACHED_HEAD_DETAIL), id="detached-head"
        ),
        pytest.param(
            _no_upstream_remote,
            "ask",
            "skipped",
            _logged(MISSING_REMOTE_DETAIL, remote="origin"),
            id="no-upstream",
        ),
        pytest.param(
            _tracks_local_branch,
            "ask",
            "skipped",
            _logged(TRACKS_LOCAL_BRANCH_DETAIL),
            id="tracks-local-branch",
        ),
        pytest.param(
            _no_default_branch,
            "ask",
            "skipped",
            _logged(NO_DEFAULT_BRANCH_DETAIL),
            id="no-default-branch",
        ),
        pytest.param(
            _remote_head_without_local_branch,
            "ask",
            "updated",
            _logged(FAST_FORWARD_DETAIL, commits="1 commit"),
            id="remote-head-without-local-branch-falls-back-to-main",
        ),
        pytest.param(
            _merge_in_progress,
            "ask",
            "failed",
            _logged(MERGE_IN_PROGRESS_DETAIL),
            id="merge-in-progress",
        ),
        pytest.param(_no_commits, "ask", "skipped", _logged(NO_COMMITS_DETAIL), id="no-commits"),
    ],
)
def test_update_acts_on_repository_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setup: Callable[[Path, Path], None],
    integrate_strategy: str,
    status: str,
    detail: str,
) -> None:
    """Verify each state of a repository gets the action and result in the decision table."""
    # Given one repository in the state under test
    monkeypatch.setattr(
        update_command,
        "config",
        dataclasses.replace(update_command.config, integrate_strategy=integrate_strategy),
    )
    repo_set = _make_repo_set(tmp_path, "app")
    repo = repo_set.repos["app"]
    setup(repo, repo_set.remotes["app"])
    before = _snapshot(repo)
    heads_before = _branch_heads(repo)

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then the status and detail match, and the exit code follows the status
    seen_status, seen_detail = _line_for(result.output, repo)
    assert seen_status == status
    assert seen_detail.startswith(detail)
    assert result.exit_code == (1 if status == "failed" else 0)

    # Then local changes, stash, and the checked-out branch are as before the run
    assert _snapshot(repo)[1:] == before[1:]

    # Then only the default branch may move, and only when the repository was updated
    heads_after = _branch_heads(repo)
    main_before = heads_before.pop("refs/heads/main", None)
    main_after = heads_after.pop("refs/heads/main", None)
    assert heads_after == heads_before
    if status == "updated":
        assert main_after != main_before
        assert _git_out(repo, "merge-base", "main", "origin/main") == _git_out(
            repo, "rev-parse", "origin/main"
        )
    else:
        assert main_after == main_before


def test_update_aborts_conflict_on_default_branch_and_restores_changes(tmp_path: Path) -> None:
    """Verify a rebase conflict is aborted, leaving HEAD and uncommitted changes as before."""
    # Given a dirty default branch whose local commit conflicts with a remote commit
    repo_set = _make_repo_set(tmp_path, "site")
    repo = repo_set.repos["site"]
    (repo / "index.ts").write_text("local\n")
    _run_git("add", "index.ts", cwd=repo)
    _run_git("commit", "-m", "local index", cwd=repo)
    push_tmp_commit_to_remote(repo_set.remotes["site"], filename="index.ts", content="remote\n")
    (repo / "README.md").write_text("dirty edit\n")
    head_before = _git_out(repo, "rev-parse", "HEAD")
    stash_before = _git_out(repo, "stash", "list")

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 1
    status, detail = _line_for(result.output, repo)
    assert status == "failed"
    assert detail == join_log_details(
        (CONFLICT_IN_PATHS_DETAIL.format(operation="Rebase", paths="index.ts"), RESTORED_DETAIL)
    )
    assert _git_out(repo, "rev-parse", "HEAD") == head_before
    assert (repo / "README.md").read_text() == "dirty edit\n"
    assert _git_out(repo, "stash", "list") == stash_before
    assert not (repo / ".git" / "rebase-merge").exists()
    assert not (repo / ".git" / "rebase-apply").exists()


def test_update_resets_when_stash_does_not_apply_on_updated_branch(tmp_path: Path) -> None:
    """Verify the branch returns to its old commit and every edit and untracked file comes back."""
    # Given tracked edits and untracked files that conflict with the incoming commit
    repo_set = _make_repo_set(tmp_path, "app")
    repo = repo_set.repos["app"]
    push_tmp_commit_to_remote(repo_set.remotes["app"], filename="README.md", content="remote\n")
    (repo / "README.md").write_text("local edit\n")
    (repo / "notes.txt").write_text("untracked notes\n")
    head_before = _git_out(repo, "rev-parse", "HEAD")
    status_before = _git_out(repo, "status", "--porcelain")

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 1
    status, detail = _line_for(result.output, repo)
    assert status == "failed"
    assert detail == join_log_details((STASH_CONFLICT_DETAIL, RESTORED_DETAIL))
    assert _git_out(repo, "rev-parse", "HEAD") == head_before
    assert (repo / "README.md").read_text() == "local edit\n"
    assert (repo / "notes.txt").read_text() == "untracked notes\n"
    assert _git_out(repo, "status", "--porcelain") == status_before
    assert _git_out(repo, "stash", "list") == ""


def test_update_restores_changes_when_submodule_update_fails(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify a failed submodule update puts the branch and uncommitted changes back."""
    # Given a dirty repository behind its remote, and submodules that cannot be updated
    repo_set = _make_repo_set(tmp_path, "app")
    repo = repo_set.repos["app"]
    push_tmp_commit_to_remote(repo_set.remotes["app"])
    (repo / "README.md").write_text("local edit\n")
    head_before = _git_out(repo, "rev-parse", "HEAD")
    mocker.patch(
        "gx.lib.update.run_submodule_update",
        autospec=True,
        side_effect=SubmoduleUpdateError("submodule update failed", stderr="fatal: bad url"),
    )

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 1
    assert _line_for(result.output, repo) == (
        "failed",
        join_log_details(
            (SUBMODULE_FAILED_DETAIL.format(reason="fatal: bad url"), RESTORED_DETAIL)
        ),
    )
    assert _git_out(repo, "rev-parse", "HEAD") == head_before
    assert (repo / "README.md").read_text() == "local edit\n"
    assert _git_out(repo, "stash", "list") == ""


def test_update_keeps_changes_in_stash_when_they_never_apply(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify changes that do not apply even after the reset stay in the stash, never dropped."""
    # Given a dirty repository behind its remote, whose stash never applies
    repo_set = _make_repo_set(tmp_path, "app")
    repo = repo_set.repos["app"]
    push_tmp_commit_to_remote(repo_set.remotes["app"])
    (repo / "README.md").write_text("local edit\n")
    head_before = _git_out(repo, "rev-parse", "HEAD")
    mocker.patch(
        "gx.lib.update.pop_stash",
        autospec=True,
        side_effect=StashRestoreError("git stash pop failed"),
    )

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 1
    assert _line_for(result.output, repo) == (
        "failed",
        join_log_details((STASH_CONFLICT_DETAIL, KEPT_IN_STASH_DETAIL)),
    )
    assert _git_out(repo, "rev-parse", "HEAD") == head_before
    assert len(_git_out(repo, "stash", "list").splitlines()) == 1
    assert _git_out(repo, "stash", "show", "--name-only").strip() == "README.md"


def test_update_fails_only_the_repository_whose_fetch_failed(tmp_path: Path) -> None:
    """Verify one unreachable remote fails that repository while the others update."""
    # Given two repositories behind their remotes, one with a remote that points nowhere
    repo_set = _make_repo_set(tmp_path, "good", "broken")
    push_tmp_commit_to_remote(repo_set.remotes["good"])
    _run_git(
        "remote", "set-url", "origin", str(tmp_path / "missing.git"), cwd=repo_set.repos["broken"]
    )

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 1
    assert _line_for(result.output, repo_set.repos["broken"])[0] == "failed"
    assert _line_for(result.output, repo_set.repos["good"])[0] == "updated"


@pytest.mark.parametrize("step", ["resolve_target", "update_repository"])
def test_update_keeps_going_after_a_repository_raises(
    tmp_path: Path, mocker: MockerFixture, step: str
) -> None:
    """Verify an unexpected git error in any step fails one repository and the run continues."""
    # Given two repositories behind their remotes, one of which git cannot read mid-run
    repo_set = _make_repo_set(tmp_path, "broken", "good")
    for remote in repo_set.remotes.values():
        push_tmp_commit_to_remote(remote)
    real_step = getattr(update_command, step)

    def run_or_raise(repo_or_target, **kwargs):  # noqa: ANN202
        repo = getattr(repo_or_target, "repo", repo_or_target)
        if repo == repo_set.repos["broken"]:
            msg = f"{repo} is not a git repository"
            raise NotARepoError(msg)
        return real_step(repo_or_target, **kwargs)

    mocker.patch(f"gx.commands.update.{step}", side_effect=run_or_raise)

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 1
    assert _line_for(result.output, repo_set.repos["broken"]) == (
        "failed",
        f"{repo_set.repos['broken']} is not a git repository",
    )
    assert _line_for(result.output, repo_set.repos["good"])[0] == "updated"


def test_update_runs_git_without_credential_prompts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify fetches run with terminal prompts off, and the setting does not outlive the run."""
    # Given a remote whose upload-pack records the environment git passes it
    monkeypatch.delenv("GIT_TERMINAL_PROMPT", raising=False)
    repo_set = _make_repo_set(tmp_path, "app")
    recorded = tmp_path / "prompt-setting.txt"
    upload_pack = tmp_path / "upload-pack.sh"
    upload_pack.write_text(
        f'#!/bin/sh\necho "${{GIT_TERMINAL_PROMPT-unset}}" > {recorded}\nexec git upload-pack "$@"\n'
    )
    upload_pack.chmod(0o755)
    _run_git("config", "remote.origin.uploadpack", str(upload_pack), cwd=repo_set.repos["app"])

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 0
    assert recorded.read_text() == "0\n"
    assert "GIT_TERMINAL_PROMPT" not in os.environ


def test_update_dry_run_changes_nothing(tmp_path: Path) -> None:
    """Verify dry run reports what it would do and changes no ref, file, or stash."""
    # Given repositories behind, diverged, and behind on a feature branch, already fetched
    repo_set = _make_repo_set(tmp_path, "behind", "diverged", "feature")
    push_tmp_commit_to_remote(repo_set.remotes["behind"])
    (repo_set.repos["behind"] / "README.md").write_text("dirty\n")
    create_tmp_commit(repo_set.repos["diverged"], "local")
    push_tmp_commit_to_remote(repo_set.remotes["diverged"])
    create_tmp_branch(repo_set.repos["feature"], "feat")
    push_tmp_commit_to_remote(repo_set.remotes["feature"])
    for repo in repo_set.repos.values():
        _run_git("fetch", cwd=repo)
    before = {name: _snapshot(repo, ref_pattern="refs") for name, repo in repo_set.repos.items()}

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log", "-n"])

    # Then
    assert result.exit_code == 0
    assert _line_for(result.output, repo_set.repos["behind"]) == (
        "updated",
        _logged(WOULD_FAST_FORWARD_DETAIL, commits="1 commit"),
    )
    assert _line_for(result.output, repo_set.repos["diverged"]) == (
        "updated",
        _logged(WOULD_REBASE_DETAIL, local_commits="1 local commit", new_commits="1 new commit"),
    )
    assert _line_for(result.output, repo_set.repos["feature"]) == (
        "updated",
        _logged(
            FEATURE_BRANCH_WOULD_FAST_FORWARD_DETAIL,
            current="feat",
            default="main",
            commits="1 commit",
        ),
    )
    assert f"3 {WOULD_UPDATE_LABEL}" in result.output
    assert {
        name: _snapshot(repo, ref_pattern="refs") for name, repo in repo_set.repos.items()
    } == before


@pytest.mark.parametrize("extra_args", [[], ["-n"]], ids=["real", "dry-run"])
def test_update_fetch_only_moves_only_remote_tracking_refs(
    tmp_path: Path, extra_args: list[str]
) -> None:
    """Verify --fetch-only fetches the remote, leaves the local branch alone, and says so."""
    # Given a repository behind its remote
    repo_set = _make_repo_set(tmp_path, "app")
    repo = repo_set.repos["app"]
    push_tmp_commit_to_remote(repo_set.remotes["app"])
    main_before = _git_out(repo, "rev-parse", "main")
    tracking_before = _git_out(repo, "rev-parse", "origin/main")

    # When
    result = runner.invoke(
        app, ["update", str(repo_set.folder), "--log", "--fetch-only", *extra_args]
    )

    # Then the fetch is reported as done, with or without dry run
    assert result.exit_code == 0
    assert _line_for(result.output, repo) == ("updated", _logged(FETCHED_DETAIL, remote="origin"))
    assert "1 updated" in result.output
    assert "would" not in result.output
    assert _git_out(repo, "rev-parse", "main") == main_before
    assert _git_out(repo, "rev-parse", "origin/main") != tracking_before


def test_update_quiet_prints_nothing_when_nothing_failed(tmp_path: Path) -> None:
    """Verify -q stays silent for a cron run where every repository succeeded."""
    # Given an updatable repository and a missing folder
    repo_set = _make_repo_set(tmp_path, "app")
    push_tmp_commit_to_remote(repo_set.remotes["app"])

    # When
    result = runner.invoke(
        app, ["update", str(repo_set.folder), str(tmp_path / "missing"), "--log", "-q"]
    )

    # Then
    assert result.exit_code == 0
    assert result.output == ""


def test_update_quiet_prints_only_failures_and_summary(tmp_path: Path) -> None:
    """Verify -q prints the failed line and the summary, and exits 1."""
    # Given one updatable repository and one whose fetch fails
    repo_set = _make_repo_set(tmp_path, "good", "broken")
    push_tmp_commit_to_remote(repo_set.remotes["good"])
    _run_git(
        "remote", "set-url", "origin", str(tmp_path / "missing.git"), cwd=repo_set.repos["broken"]
    )

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--log", "-q"])

    # Then
    assert result.exit_code == 1
    lines = result.output.splitlines()
    assert len(lines) == 2
    assert _line_for(result.output, repo_set.repos["broken"])[0] == "failed"
    assert lines[1].split()[1:] == [
        "summary",
        "1",
        "updated,",
        "0",
        "up-to-date,",
        "0",
        "skipped,",
        "1",
        "failed",
    ]


def test_update_warns_about_missing_folder_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a missing folder next to a good one is a warning that shows its full path."""
    # Given a missing folder given as a relative path
    repo_set = _make_repo_set(tmp_path, "app")
    monkeypatch.chdir(tmp_path)

    # When
    result = runner.invoke(app, ["update", "./missing", str(repo_set.folder), "--log"])

    # Then
    assert result.exit_code == 0
    assert _line_for(result.output, tmp_path / "missing") == (
        "warning",
        f"folder {MISSING_FOLDER_MESSAGE}",
    )
    assert _line_for(result.output, repo_set.repos["app"])[0] == "up-to-date"


def test_update_terminal_output_names_updated_repository(tmp_path: Path) -> None:
    """Verify terminal mode shows the repository and what gx did to it."""
    # Given
    repo_set = _make_repo_set(tmp_path, "app")
    push_tmp_commit_to_remote(repo_set.remotes["app"])

    # When
    result = runner.invoke(app, ["update", str(repo_set.folder), "--no-log"])

    # Then
    assert result.exit_code == 0
    assert display_path(repo_set.repos["app"]) in result.output
    assert FAST_FORWARD_DETAIL.format(commits="1 commit") in result.output


@pytest.mark.parametrize(
    "case", ["missing-folder", "no-repository", "invalid-filter"], ids=lambda case: case
)
def test_update_log_mode_reports_run_errors_as_log_lines(tmp_path: Path, case: str) -> None:
    """Verify an error that stops the run prints as a plain log line, so log files stay parsable."""
    # Given a run that cannot start
    empty = tmp_path / "empty"
    empty.mkdir()
    args = {
        "missing-folder": [str(tmp_path / "missing")],
        "no-repository": [str(empty)],
        "invalid-filter": [str(empty), "--filter", "("],
    }[case]

    # When
    result = runner.invoke(app, ["update", *args, "--log"])

    # Then every line is an ASCII log line, and one of them is the error
    assert result.exit_code == 1
    lines = result.output.splitlines()
    assert lines
    assert all(line.isascii() and LOG_LINE.match(line) for line in lines)
    assert any(line.split()[1] == "error" for line in lines)
