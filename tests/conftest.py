"""Fixtures and configuration for the tests."""

from __future__ import annotations

import os
import subprocess
import uuid
from typing import TYPE_CHECKING

# gx reads its config file and GX_* overrides once, at import, so the developer's own settings
# must be hidden before any gx module loads. No config file can exist under /dev/null.
os.environ["XDG_CONFIG_HOME"] = os.devnull
for _var in [name for name in os.environ if name.startswith("GX_")]:
    del os.environ[_var]

import pytest  # noqa: E402
from nclutils.pp.constants import Verbosity  # noqa: E402

from gx.lib.git import set_dry_run  # noqa: E402
from gx.lib.nclutils_logging import set_verbosity  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    """Reset verbosity and dry-run after each test."""
    yield
    set_verbosity(Verbosity.INFO)
    set_dry_run(enabled=False)


# When pytest runs as a git hook (e.g. pre-commit), git sets GIT_DIR,
# GIT_INDEX_FILE, GIT_WORK_TREE, etc. on the hook process. They leak into
# every git subprocess the test launches and make those commands operate
# on the parent repo's state instead of the per-test tmp repo, e.g.
# `git worktree add` fails with "fatal: .git/index: ... Not a directory".
_LEAKY_GIT_ENV_VARS = (
    "GIT_DIR",
    "GIT_INDEX_FILE",
    "GIT_WORK_TREE",
    "GIT_PREFIX",
    "GIT_OBJECT_DIRECTORY",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_REFLOG_ACTION",
    "GIT_AUTHOR_DATE",
    "GIT_COMMITTER_DATE",
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
    "GIT_EDITOR",
)


@pytest.fixture(autouse=True)
def _isolate_git_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate git subprocesses from the developer's environment.

    Strips inherited GIT_* state vars and pins the global/system config to
    /dev/null so the developer's ~/.gitconfig (gpgsign, hooksPath, aliases,
    pull.rebase, signing keys, templates, etc.) cannot influence tests.
    """
    for var in _LEAKY_GIT_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")


@pytest.fixture
def tmp_git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create an isolated git repo with a local bare remote.

    Sets up:
    - A bare remote at tmp_path/remote.git
    - A cloned working repo at tmp_path/repo
    - An initial commit with README.md and .gitignore (ignoring .worktrees/)
    - Git user config for commits
    - Process cwd set to the repo

    Returns:
        Path to the working repo directory.
    """
    remote = tmp_path / "remote.git"
    repo = tmp_path / "repo"

    _run_git("init", "-b", "main", "--bare", str(remote))
    _run_git("clone", str(remote), str(repo))

    _run_git("config", "user.name", "Test", cwd=repo)
    _run_git("config", "user.email", "test@test.com", cwd=repo)

    (repo / "README.md").write_text("init")
    (repo / ".gitignore").write_text(".worktrees/\n")
    _run_git("add", ".", cwd=repo)
    _run_git("commit", "-m", "init", cwd=repo)
    _run_git("push", "-u", "origin", "main", cwd=repo)

    monkeypatch.chdir(repo)
    return repo


@pytest.fixture
def empty_git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a brand-new git repo with an unborn HEAD (no commits, no remote).

    Mirrors the state of a freshly ``git init``'d project before the first
    commit: HEAD points at a branch ref that resolves to no commit object.

    Returns:
        Path to the working repo directory.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git("init", "-b", "main", str(repo))
    _run_git("config", "user.name", "Test", cwd=repo)
    _run_git("config", "user.email", "test@test.com", cwd=repo)

    monkeypatch.chdir(repo)
    return repo


def _run_git(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a git command for test setup. Raises on failure."""
    return subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def create_tmp_branch(repo: Path, name: str) -> None:
    """Create and check out a new branch."""
    _run_git("checkout", "-b", name, cwd=repo)


def checkout_tmp_branch(repo: Path, name: str) -> None:
    """Check out an existing branch."""
    _run_git("checkout", name, cwd=repo)


def create_tmp_commit(
    repo: Path,
    message: str = "test commit",
    filename: str | None = None,
    content: str | None = None,
) -> None:
    """Write a file, stage, and commit. Auto-generates filename and content if not given."""
    if filename is None:
        filename = f"file-{uuid.uuid4().hex[:8]}.txt"
    (repo / filename).write_text(f"content for {filename}\n" if content is None else content)
    _run_git("add", filename, cwd=repo)
    _run_git("commit", "-m", message, cwd=repo)


def push_tmp_branch(repo: Path, name: str | None = None) -> None:
    """Push current or named branch to origin with --set-upstream."""
    if name is None:
        _run_git("push", "-u", "origin", "HEAD", cwd=repo)
    else:
        _run_git("push", "-u", "origin", name, cwd=repo)


def merge_tmp_branch(repo: Path, source: str, into: str) -> None:
    """Merge source into target. Checks out `into`, merges, stays on `into`.

    Callers must checkout_tmp_branch() back to desired branch after calling this.
    """
    _run_git("checkout", into, cwd=repo)
    _run_git("merge", source, "--no-ff", "-m", f"Merge {source} into {into}", cwd=repo)


def squash_merge_tmp_branch(repo: Path, source: str, into: str) -> None:
    """Land source on target as one squash commit. Checks out `into` and stays on it."""
    _run_git("checkout", into, cwd=repo)
    _run_git("merge", "--squash", source, cwd=repo)
    _run_git("commit", "-m", f"Squash {source}", cwd=repo)


def delete_tmp_remote_branch(repo: Path, name: str) -> None:
    """Delete a branch on the remote and prune tracking refs.

    After this, the local branch will show as [gone] in `git branch -vv`.
    """
    _run_git("push", "origin", "--delete", name, cwd=repo)
    _run_git("fetch", "--prune", cwd=repo)


def remove_tmp_remote(repo: Path, name: str = "origin") -> None:
    """Remove a remote, leaving a repo that only has local branches."""
    _run_git("remote", "remove", name, cwd=repo)


def reset_tmp_branch(repo: Path, ref: str) -> None:
    """Hard-reset the current branch to `ref`, such as to leave it behind its upstream."""
    _run_git("reset", "--hard", ref, cwd=repo)


def unset_tmp_upstream(repo: Path, name: str | None = None) -> None:
    """Remove the upstream of the current or named branch, as if it was never pushed."""
    _run_git("branch", "--unset-upstream", *([name] if name else []), cwd=repo)


def create_tmp_worktree(repo: Path, branch: str, worktree_path: Path | None = None) -> Path:
    """Create a git worktree. Returns the worktree path."""
    if worktree_path is None:
        worktree_path = repo / ".worktrees" / branch.replace("/", "-")
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    _run_git("worktree", "add", str(worktree_path), "-b", branch, cwd=repo)
    return worktree_path


def make_tmp_dirty(repo: Path, filename: str = "dirty.txt") -> None:
    """Create an uncommitted file in the working tree."""
    (repo / filename).write_text("dirty\n")


def create_tmp_stash(repo: Path, branch: str | None = None) -> None:
    """Create a dirty file and stash it.

    If branch is given, checks out that branch first, stashes, then stays on it.
    """
    if branch is not None:
        _run_git("checkout", branch, cwd=repo)
    filename = f"stash-{uuid.uuid4().hex[:8]}.txt"
    (repo / filename).write_text("stash content\n")
    _run_git("add", filename, cwd=repo)
    _run_git("stash", "--include-untracked", cwd=repo)


def install_tmp_rejecting_hook(repo: Path, hook_name: str, *, script: str = "") -> None:
    """Install a git hook that always fails, so a test can prove gx skips or honors it.

    Args:
        repo: Repository to install the hook in.
        hook_name: The git hook to install, such as "pre-push".
        script: Shell lines to run before the hook fails, such as an `echo` of its reason.
    """
    # Outside the working tree, so the hooks never show as untracked files
    hooks = repo.parent / "hooks"
    hooks.mkdir(exist_ok=True)
    hook = hooks / hook_name
    hook.write_text(f"#!/bin/sh\n{script}\nexit 1\n")
    hook.chmod(0o755)
    # A local hooksPath overrides any global one on the developer's machine
    _run_git("config", "core.hooksPath", str(hooks), cwd=repo)


def detach_tmp_head(repo: Path) -> None:
    """Detach HEAD at the current commit."""
    _run_git("checkout", "--detach", "HEAD", cwd=repo)


def push_tmp_remote_commit(repo: Path) -> None:
    """Simulate a remote commit by cloning into a second working copy and pushing."""
    remote_dir = repo.parent / "remote.git"
    second_clone = repo.parent / "second-clone"
    _run_git("clone", str(remote_dir), str(second_clone))
    _run_git("config", "user.name", "Other", cwd=second_clone)
    _run_git("config", "user.email", "other@test.com", cwd=second_clone)
    (second_clone / "remote-change.txt").write_text("from remote")
    _run_git("add", ".", cwd=second_clone)
    _run_git("commit", "-m", "remote commit", cwd=second_clone)
    _run_git("push", cwd=second_clone)


def create_tmp_divergence(repo: Path, branch: str, main: str = "main") -> None:
    """Create a branch that has diverged from main (both ahead and behind).

    After this call, repo is on `branch` which is ahead of and behind `main`.
    """
    _run_git("checkout", branch, cwd=repo)
    create_tmp_commit(repo, message=f"diverge on {branch}")
    _run_git("checkout", main, cwd=repo)
    create_tmp_commit(repo, message=f"diverge on {main}")
    _run_git("checkout", branch, cwd=repo)


def create_tmp_repo_with_remote(repo: Path, remote: Path, *, branch: str = "main") -> Path:
    """Create a repo with one commit pushed to its own bare remote, for tests that need many repos.

    Mirrors `tmp_git_repo` without changing the process working folder. The remote's HEAD is
    never resolved in the clone, so the repo has no `origin/HEAD`.

    Returns:
        Path to the working repo directory.
    """
    remote.parent.mkdir(parents=True, exist_ok=True)
    repo.parent.mkdir(parents=True, exist_ok=True)
    _run_git("init", "-b", branch, "--bare", str(remote))
    _run_git("clone", str(remote), str(repo))
    _run_git("config", "user.name", "Test", cwd=repo)
    _run_git("config", "user.email", "test@test.com", cwd=repo)
    (repo / "README.md").write_text("init\n")
    _run_git("add", ".", cwd=repo)
    _run_git("commit", "-m", "init", cwd=repo)
    _run_git("push", "-u", "origin", branch, cwd=repo)
    return repo


def push_tmp_commit_to_remote(
    remote: Path, filename: str = "remote-change.txt", content: str = "from remote\n"
) -> None:
    """Push a commit to a bare remote from a throwaway clone, as another developer would."""
    clone = remote.parent / f"clone-{uuid.uuid4().hex[:8]}"
    _run_git("clone", str(remote), str(clone))
    _run_git("config", "user.name", "Other", cwd=clone)
    _run_git("config", "user.email", "other@test.com", cwd=clone)
    (clone / filename).write_text(content)
    _run_git("add", filename, cwd=clone)
    _run_git("commit", "-m", f"remote change to {filename}", cwd=clone)
    _run_git("push", cwd=clone)
