"""Tests for repository discovery in gx.lib.update."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import gx.lib.git as gx_git
from gx.lib.update import (
    SSH_BATCH_MODE_SETTING,
    DiscoveryResult,
    UpdateTarget,
    failure_line,
    fetch_target,
    find_repositories,
)
from gx.lib.update_report import display_path
from tests.conftest import _run_git, create_tmp_repo_with_remote


def _repo(path: Path) -> None:
    (path / ".git").mkdir(parents=True)


def _build_tree(root: Path) -> None:
    """Build repositories, a linked worktree, and a checkout made with --separate-git-dir."""
    _run_git("init", "-b", "main", str(root / "a"))
    _run_git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@test.com",
        "commit",
        "--allow-empty",
        "-m",
        "init",
        cwd=root / "a",
    )
    _run_git("worktree", "add", "-b", "linked", str(root / "linked"), cwd=root / "a")
    _run_git(
        "init", "--separate-git-dir", str(root.parent / "separate.git"), str(root / "separate")
    )
    _repo(root / "b")
    _repo(root / "group" / "c")
    _repo(root / "a" / "inner")
    _repo(root / ".hidden" / "h")
    (root / "plain").mkdir()


@pytest.mark.parametrize(
    ("depth", "path_filter", "expected"),
    [
        pytest.param(
            1, None, ["a", "b", "separate"], id="depth-1-skips-nested-hidden-and-linked-worktree"
        ),
        pytest.param(
            2,
            None,
            ["a", "b", "group/c", "separate"],
            id="depth-2-finds-nested-not-inside-repo",
        ),
        pytest.param(2, re.compile(r"^group/"), ["group/c"], id="filter-on-relative-path"),
        pytest.param(1, re.compile(r"^zzz"), [], id="filter-excludes-all"),
    ],
)
def test_find_repositories_rules(tmp_path, depth, path_filter, expected) -> None:
    """Verify depth, repository boundaries, skips, and filter rules."""
    # Given a tree of repositories, a linked worktree, and a hidden folder
    root = tmp_path / "root"
    root.mkdir()
    _build_tree(root)

    # When discovering
    result = find_repositories([root], depth=depth, path_filter=path_filter)

    # Then only qualifying main checkouts are found
    assert result.repositories == tuple(root / name for name in expected)
    assert result.missing_folders == ()
    assert result.unreadable_folders == ()


def test_given_folder_that_is_a_repository_is_included_without_descending(tmp_path) -> None:
    """Verify a given repository folder counts and is not searched further."""
    # Given a repository containing another repository
    _repo(tmp_path / "outer")
    _repo(tmp_path / "outer" / "inner")

    # When discovering from the repository itself
    result = find_repositories([tmp_path / "outer"], depth=3, path_filter=None)

    # Then only the outer repository is found
    assert result.repositories == (tmp_path / "outer",)


def test_overlapping_folders_are_deduplicated_and_sorted(tmp_path) -> None:
    """Verify the same repository found twice is reported once, sorted."""
    # Given overlapping search folders
    _repo(tmp_path / "z")
    _repo(tmp_path / "g" / "a")

    # When discovering from a parent and its child
    result = find_repositories(
        [tmp_path, tmp_path / "g", tmp_path / "g"], depth=2, path_filter=None
    )

    # Then each repository appears once in sorted order
    assert result.repositories == (tmp_path / "g" / "a", tmp_path / "z")


def _commit_empty(repo: Path) -> None:
    _run_git(
        "-c", "user.name=Test", "-c", "user.email=test@test.com",
        "commit", "--allow-empty", "-m", "init", cwd=repo,
    )  # fmt: skip


def test_submodule_is_not_a_repository_to_update(tmp_path) -> None:
    """Verify a submodule folder, which has a .git file and a superproject, is dropped."""
    # Given a superproject with a submodule
    _run_git("init", "-b", "main", str(tmp_path / "library"))
    _commit_empty(tmp_path / "library")
    _run_git("init", "-b", "main", str(tmp_path / "super"))
    _commit_empty(tmp_path / "super")
    _run_git(
        "-c", "protocol.file.allow=always",
        "submodule", "add", str(tmp_path / "library"), "vendored",
        cwd=tmp_path / "super",
    )  # fmt: skip

    # When discovering from the submodule folder itself
    result = find_repositories([tmp_path / "super" / "vendored"], depth=1, path_filter=None)

    # Then it is not reported as a repository or as unreadable
    assert result == DiscoveryResult(repositories=(), missing_folders=(), unreadable_folders=())


def test_two_paths_to_one_repository_are_reported_once(tmp_path) -> None:
    """Verify a symlink to a repository does not make it a second repository to fetch."""
    # Given a repository and a symlink to it in the same folder
    _repo(tmp_path / "root" / "real")
    (tmp_path / "root" / "zlink").symlink_to(tmp_path / "root" / "real")

    # When discovering
    result = find_repositories([tmp_path / "root"], depth=1, path_filter=None)

    # Then the repository is reported once
    assert result.repositories == (tmp_path / "root" / "real",)


def test_missing_and_non_folder_inputs_are_reported(tmp_path) -> None:
    """Verify a missing folder and a file given as a folder are reported."""
    # Given a missing path and a regular file
    file_path = tmp_path / "file.txt"
    file_path.write_text("x")
    missing = tmp_path / "nope"

    # When discovering
    result = find_repositories([missing, file_path], depth=1, path_filter=None)

    # Then each lands in its own bucket
    assert result == DiscoveryResult(
        repositories=(), missing_folders=(missing,), unreadable_folders=(file_path,)
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_unreadable_folders_are_reported_and_do_not_stop_the_run(tmp_path) -> None:
    """Verify given and nested unreadable folders are reported while others are found."""
    # Given a readable repository, an unreadable given folder, an unreadable nested folder,
    # and a given folder inside a parent that cannot be searched
    _repo(tmp_path / "ok" / "r")
    locked_given = tmp_path / "locked_given"
    locked_given.mkdir()
    locked_nested = tmp_path / "ok" / "locked_nested"
    locked_nested.mkdir()
    inside_locked_parent = tmp_path / "locked_parent" / "inside"
    inside_locked_parent.mkdir(parents=True)
    locked_given.chmod(0o000)
    locked_nested.chmod(0o000)
    inside_locked_parent.parent.chmod(0o000)
    try:
        # When discovering
        result = find_repositories(
            [tmp_path / "ok", locked_given, inside_locked_parent], depth=2, path_filter=None
        )
    finally:
        locked_given.chmod(0o700)
        locked_nested.chmod(0o700)
        inside_locked_parent.parent.chmod(0o700)

    # Then the readable repository is found and every locked folder is reported
    assert result.repositories == (tmp_path / "ok" / "r",)
    assert set(result.unreadable_folders) == {locked_given, locked_nested, inside_locked_parent}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        pytest.param(Path("/home/user/repos/gx"), "~/repos/gx", id="under-home"),
        pytest.param(Path("/home/user"), "~", id="home-itself"),
        pytest.param(Path("/opt/x"), "/opt/x", id="outside-home"),
    ],
)
def test_display_path_abbreviates_home_folder(monkeypatch, path: Path, expected: str) -> None:
    """Verify paths under home show as ~ and others are unchanged."""
    # Given a fixed home folder
    monkeypatch.setattr(Path, "home", lambda: Path("/home/user"))

    # When / Then
    assert display_path(path) == expected


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        pytest.param(
            "From /tmp/remote\nfatal: couldn't find remote ref main\n",
            "fatal: couldn't find remote ref main",
            id="fatal-after-from",
        ),
        pytest.param(
            "From github.com:me/app\n ! [rejected]  main -> main  (non-fast-forward)\n",
            "! [rejected]  main -> main  (non-fast-forward)",
            id="rejected-ref",
        ),
        pytest.param(
            "hint: something\nerror: cannot lock ref\n", "error: cannot lock ref", id="error"
        ),
        pytest.param("From .\nsome other message\n", "some other message", id="skips-from-line"),
        pytest.param("\nFrom .\n", "From .", id="only-from-line"),
        pytest.param("", "", id="empty"),
    ],
)
def test_failure_line_picks_the_most_useful_line(stderr: str, expected: str) -> None:
    """Verify the failure detail names git's error instead of a progress line."""
    assert failure_line(stderr) == expected


@pytest.mark.parametrize(
    ("env", "repo_ssh_command", "expected_batch_mode"),
    [
        pytest.param({}, None, True, id="nothing-set"),
        pytest.param({}, "ssh -i ~/.ssh/work", False, id="repo-sets-ssh-command"),
        pytest.param({"GIT_SSH_COMMAND": "ssh -v"}, None, False, id="env-ssh-command"),
        pytest.param({"GIT_SSH": "/usr/bin/ssh"}, None, False, id="env-ssh"),
    ],
)
def test_fetch_target_stops_ssh_prompts_unless_user_chose_ssh_command(
    tmp_path, mocker, monkeypatch, env, repo_ssh_command, *, expected_batch_mode
) -> None:
    """Verify each fetch runs SSH in batch mode unless the user configured an SSH command."""
    # Given a repository and the user's SSH settings
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    repo = create_tmp_repo_with_remote(tmp_path / "app", tmp_path / "app.git")
    if repo_ssh_command is not None:
        _run_git("config", "core.sshCommand", repo_ssh_command, cwd=repo)
    run_command = mocker.spy(gx_git, "run_command")

    # When
    failure = fetch_target(
        UpdateTarget(repo=repo, default_branch="main", remote="origin", remote_branch="main")
    )

    # Then
    assert failure is None
    fetch_argv = next(
        call.args[0] for call in run_command.call_args_list if "fetch" in call.args[0]
    )
    assert (SSH_BATCH_MODE_SETTING in fetch_argv) is expected_batch_mode
