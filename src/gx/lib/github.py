"""GitHub CLI helpers: availability check, remote-url predicate, and PR-state lookup."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlsplit

from nclutils import pp
from nclutils.sh import ShellCommandTimeoutError, run_command, which

from gx.constants import GH_TIMEOUT
from gx.lib.config import config
from gx.lib.git import git

PrState = Literal["MERGED", "OPEN", "CLOSED"]

GITHUB_HOST = "github.com"


def gh_available() -> bool:
    """Return whether the gh CLI is installed and on PATH."""
    return which("gh") is not None


def _remote_host(remote_url: str) -> str:
    """Return the lowercase host of a URL or scp-style (`user@host:path`) git remote."""
    if "://" in remote_url:
        return (urlsplit(remote_url).hostname or "").lower()
    host = remote_url.split(":", 1)[0] if ":" in remote_url else ""
    return host.rsplit("@", 1)[-1].lower()


def is_github_remote(remote_url: str) -> bool:
    """Return whether a remote URL points to GitHub.

    Accept `github.com`, its subdomains such as `ssh.github.com`, and SSH host aliases
    named `github.com-<account>`, a common way to use several GitHub accounts.

    Args:
        remote_url: The git remote URL to check.
    """
    host = _remote_host(remote_url)
    return (
        host == GITHUB_HOST
        or host.endswith(f".{GITHUB_HOST}")
        or host.startswith(f"{GITHUB_HOST}-")
    )


def pr_state(branch: str) -> PrState | None:
    """Return the PR state for a branch via gh, or None if it cannot be determined.

    Useful as an authoritative merge signal before destructive cleanup operations.
    Only returns a value when gh is installed, the configured remote is on GitHub,
    and a PR exists for the branch.

    Args:
        branch: The local branch name to look up a PR for.

    Returns:
        The PR state, or None when gh is unavailable, the remote is not on GitHub,
        no PR exists for the branch, or the gh call fails or times out.
    """
    if not gh_available():
        return None

    remote_url = git("remote", "get-url", config.remote_name)
    if not remote_url.ok or not is_github_remote(remote_url.stdout):
        return None

    try:
        result = run_command(
            ["gh", "pr", "view", branch, "--json", "state", "-q", ".state"],
            timeout=GH_TIMEOUT,
            check=False,
        )
    except ShellCommandTimeoutError as e:
        pp.debug(f"gh pr view {branch} timed out after {e.timeout}s")
        return None
    if not result.ok:
        return None

    if result.stdout in ("MERGED", "OPEN", "CLOSED"):
        return result.stdout

    return None
