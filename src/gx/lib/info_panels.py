"""Reusable info dashboard panels for repository metadata.

Provides RepoPanel, GitHubPanel, StashPanel, and WorktreePanel classes shared
by the info command. Each class follows the same pattern: accept data in
__init__, call render() to produce a Rich Panel (or None).

Usage:
    from gx.lib.info_panels import RepoPanel, GitHubPanel, StashPanel, WorktreePanel

    panel = RepoPanel(root, remote).render()
    console.print(panel)
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from nclutils.sh import run_command
from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from gx.constants import GH_TIMEOUT
from gx.lib.display import kv_grid
from gx.lib.git import git
from gx.lib.github import gh_available, is_github_remote
from gx.lib.worktree import list_worktrees, missing_worktrees, read_worktree_entries

if TYPE_CHECKING:
    from nclutils.git import Remote

_BYTES_PER_UNIT = 1024
_SECONDS_PER_MINUTE = 60
_SECONDS_PER_HOUR = 3600
_SECONDS_PER_DAY = 86400


def _human_size(size_bytes: int) -> str:
    """Format a byte count as a human-readable string with appropriate unit.

    Args:
        size_bytes: Number of bytes to format.
    """
    value: float = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if value < _BYTES_PER_UNIT:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= _BYTES_PER_UNIT
    return f"{value:.1f} TB"


def _git_path(*args: str) -> Path | None:
    """Resolve a `git rev-parse` path query to an absolute path.

    Git prints these paths relative to the working directory, which may be a
    subdirectory of the repository root.

    Args:
        *args: The rev-parse path option, such as "--git-common-dir".

    Returns:
        Path | None: The absolute path, or None when git fails.
    """
    result = git("rev-parse", *args)
    if not result.ok or not result.stdout:
        return None
    return Path(result.stdout).resolve()


def _git_dir_size(git_common_dir: Path | None) -> str:
    """Return the .git directory size as a human-readable string, or em-dash if unknown."""
    if git_common_dir is None or not git_common_dir.is_dir():
        return "\u2014"
    total = 0
    for path in git_common_dir.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:
            # A concurrent git process (gc, fetch, a lock file) removed it mid-walk
            continue
    return _human_size(total)


def _last_fetch_time(fetch_heads: list[Path]) -> str:
    """Return a human-readable time since the newest fetch, or "Never" if not known.

    Args:
        fetch_heads: Candidate FETCH_HEAD files. Git writes one per worktree.
    """
    mtimes = [path.stat().st_mtime for path in fetch_heads if path.is_file()]
    if not mtimes:
        return "Never"

    now = datetime.now(tz=UTC).timestamp()
    # Clamp so a FETCH_HEAD stamped in the future by clock skew reads as now
    elapsed = max(0, int(now - max(mtimes)))

    if elapsed < _SECONDS_PER_MINUTE:
        return f"{elapsed}s ago"
    if elapsed < _SECONDS_PER_HOUR:
        return f"{elapsed // _SECONDS_PER_MINUTE}m ago"
    if elapsed < _SECONDS_PER_DAY:
        return f"{elapsed // _SECONDS_PER_HOUR}h ago"
    return f"{elapsed // _SECONDS_PER_DAY}d ago"


def _submodule_count(root: Path) -> int:
    """Count the number of submodules declared in .gitmodules.

    Args:
        root: The repository root path.
    """
    gitmodules = root / ".gitmodules"
    if not gitmodules.exists():
        return 0

    content = gitmodules.read_text()
    return content.count("[submodule ")


def _repo_age() -> str:
    """Return the relative age of the oldest root commit reachable from HEAD, or em-dash.

    `git log --reverse --max-count=1` limits before reversing and so returns the newest
    commit; listing root commits instead stays cheap on long histories.
    """
    result = git("log", "--max-parents=0", "--format=%ct%x09%ar", "HEAD")
    if not result.ok or not result.stdout:
        return "—"
    oldest = min(result.stdout.splitlines(), key=lambda line: int(line.split("\t", 1)[0]))
    return oldest.split("\t", 1)[1]


def _open_count_text(data: dict[str, object], field: str, style: str) -> Text:
    """Return the open-item total from `gh repo view` JSON as styled Text, or em-dash.

    Args:
        data: Parsed `gh repo view --json` output.
        field: The connection field, "pullRequests" or "issues".
        style: Rich style for the count.
    """
    connection = data.get(field)
    count = connection.get("totalCount") if isinstance(connection, dict) else None
    return Text(str(count), style=style) if isinstance(count, int) else Text("—")


class RepoPanel:
    """Repository metadata panel (path, remote, HEAD, tags, commits, age, size).

    Args:
        root: Repository root path.
        remote: The primary configured remote, or None for repos without one.
    """

    def __init__(self, root: Path, remote: Remote | None) -> None:
        self.root = root
        self.remote = remote

    def render(self) -> Panel:
        """Build a Rich Panel showing repository metadata as a key-value grid."""
        url_text: str | Text = "\u2014"
        if self.remote:
            web_url = self.remote.web_url
            url_text = Text(web_url, style=f"link {web_url}") if web_url else self.remote.url

        head_result = git("rev-parse", "--short", "HEAD")
        head_val: str | Text = (
            Text(head_result.stdout, style="yellow")
            if head_result.ok and head_result.stdout
            else "\u2014"
        )

        tag_result = git("describe", "--tags", "--abbrev=0")
        tag_val: str | Text = (
            Text(tag_result.stdout, style="bold yellow")
            if tag_result.ok and tag_result.stdout
            else "\u2014"
        )

        commit_result = git("rev-list", "--count", "HEAD")
        commit_val = commit_result.stdout if commit_result.ok and commit_result.stdout else "\u2014"

        contrib_result = git("shortlog", "-sn", "--no-merges", "HEAD")
        contrib_val = (
            str(len(contrib_result.stdout.splitlines()))
            if contrib_result.ok and contrib_result.stdout
            else "\u2014"
        )

        sub_count = _submodule_count(self.root)
        git_common_dir = _git_path("--git-common-dir")
        fetch_heads = [
            path
            for path in (
                _git_path("--git-path", "FETCH_HEAD"),
                git_common_dir / "FETCH_HEAD" if git_common_dir else None,
            )
            if path is not None
        ]

        rows: list[tuple[str | Text, str | Text]] = [
            ("Path", str(self.root)),
            ("Remote", self.remote.name if self.remote else "None"),
            ("URL", url_text),
            ("HEAD", head_val),
            ("Latest tag", tag_val),
            ("Commits", commit_val),
            ("Contributors", contrib_val),
            ("Repo age", _repo_age()),
            ("Disk size", _git_dir_size(git_common_dir)),
            ("Last fetch", _last_fetch_time(fetch_heads)),
        ]
        if sub_count:
            rows.append(("Submodules", str(sub_count)))

        return Panel(kv_grid(rows), title="Repository", border_style="dim")


class GitHubPanel:
    """GitHub repository metadata panel (description, visibility, stars, PRs, issues).

    Args:
        remote: The primary configured remote, or None.
    """

    def __init__(self, remote: Remote | None) -> None:
        self.remote = remote

    def render(self) -> Panel | None:
        """Build a Rich Panel showing GitHub repository metadata.

        Returns None when gh is unavailable, the remote is not a GitHub URL,
        or the gh command fails.
        """
        if self.remote is None or not gh_available() or not is_github_remote(self.remote.url):
            return None

        result = run_command(
            [
                "gh",
                "repo",
                "view",
                "--json",
                # issues and pullRequests are uncapped open totals; `gh pr list` stops at 30
                "description,visibility,stargazerCount,isFork,parent,issues,pullRequests",
            ],
            timeout=GH_TIMEOUT,
            check=False,
        )
        if not result.ok:
            return None

        try:
            data = json.loads(result.stdout)
        except (json.JSONDecodeError, TypeError):
            return None

        description = data.get("description") or "\u2014"
        visibility = str(data.get("visibility", "")).capitalize() or "\u2014"
        stars = str(data.get("stargazerCount", 0))

        is_fork = data.get("isFork", False)
        fork_val: str | Text = "No"
        if is_fork:
            parent = data.get("parent") or {}
            parent_name = parent.get("nameWithOwner", "unknown")
            fork_val = Text(f"Yes \u2014 {parent_name}", style="dim")

        pr_text = _open_count_text(data, "pullRequests", "green")
        issue_text = _open_count_text(data, "issues", "red")

        rows: list[tuple[str | Text, str | Text]] = [
            ("Description", description),
            ("Visibility", visibility),
            ("Stars", stars),
        ]
        if is_fork:
            rows.append(("Fork", fork_val))
        rows.extend(
            [
                ("Open PRs", pr_text),
                ("Open issues", issue_text),
            ]
        )

        return Panel(kv_grid(rows), title="GitHub", border_style="dim")


class StashPanel:
    """Stash counts per branch panel.

    Args:
        stashes: Mapping of branch name to stash count.
    """

    def __init__(self, stashes: dict[str, int]) -> None:
        self.stashes = stashes

    def render(self) -> Panel | None:
        """Build a Rich Panel showing stash counts per branch.

        Returns None when there are no stashes.
        """
        if not self.stashes:
            return None

        total = sum(self.stashes.values())
        rows: list[tuple[str | Text, str | Text]] = [("Total", str(total))]
        rows.extend(
            (Text(branch, style="cyan"), str(self.stashes[branch]))
            for branch in sorted(self.stashes)
        )

        return Panel(kv_grid(rows), title="Stashes", border_style="dim")


class WorktreePanel:
    """Non-main worktree listing panel.

    Args:
        root: Repository root path, used to compute relative paths.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def render(self) -> Panel | None:
        """Build a Rich Panel listing non-main worktrees with their paths.

        Notes registrations whose folder is gone. Returns None when only the main
        worktree exists and nothing is missing.
        """
        entries = read_worktree_entries()
        worktrees = [wt for wt in list_worktrees(entries) if not wt.is_main]
        missing = missing_worktrees(entries)
        if not worktrees and not missing:
            return None

        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="cyan")
        grid.add_column(style="dim")

        for wt in worktrees:
            branch = wt.branch or "(detached)"
            try:
                rel_path = str(wt.path.relative_to(self.root))
            except ValueError:
                rel_path = str(wt.path)
            # Text keeps a bracketed path from being parsed as Rich markup
            grid.add_row(Text(branch), Text(rel_path))

        if not missing:
            return Panel(grid, title="Worktrees", border_style="dim")

        noun = "worktree" if len(missing) == 1 else "worktrees"
        note = Text(f"{len(missing)} missing {noun}: git worktree prune", style="dim")
        content = Group(grid, note) if worktrees else note
        return Panel(content, title="Worktrees", border_style="dim")
