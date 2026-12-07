"""Shared display helpers for rendering Rich panels and grids.

Provides reusable renderers for branch status panels, working tree status,
and key-value grids used across gx commands (status, info).

Usage in commands:
    from gx.lib.display import format_age, kv_grid, render_branch_panel, render_working_tree_panel
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from rich.panel import Panel
from rich.table import Table
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gx.lib.branch import BranchRow

_COMMIT_TYPES = "feat|fix|refactor|perf|build|ci|docs|style|test|chore|bump"

# Largest unit first, so format_age picks the coarsest unit that fits
_AGE_UNITS: tuple[tuple[int, str], ...] = (
    (365 * 86400, "y"),
    # An average month, so 360 to 364 days reads as 11mo rather than 12mo
    (365 * 86400 // 12, "mo"),
    (86400, "d"),
    (3600, "h"),
    (60, "m"),
)


def commit_text(line: str) -> Text:
    """Color SHAs, conventional-commit types/scopes, and PR refs in a commit line."""
    text = Text(line)
    text.highlight_regex(r"\b[0-9a-f]{7,12}\b", "yellow")
    text.highlight_regex(rf"\b(?:{_COMMIT_TYPES})(?:\([^)]+\))?!?:", "cyan")
    text.highlight_regex(r"\(#\d+\)", "magenta")
    return text


def kv_grid(rows: Sequence[tuple[str | Text, str | Text]]) -> Table:
    """Build a right-aligned label / left-aligned value grid for info panels.

    Args:
        rows: Pairs of (label, value) where value may be a plain string or
            a pre-styled Rich Text object.

    Returns:
        A Rich Table configured as a two-column grid.
    """
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="dim", justify="right")
    grid.add_column(style="default")
    # Wrap plain strings so values like a GitHub description holding `[/x]` are not
    # parsed as Rich markup, which would drop the text or raise MarkupError
    for label, value in rows:
        grid.add_row(
            Text(label) if isinstance(label, str) else label,
            Text(value) if isinstance(value, str) else value,
        )
    return grid


def format_age(timestamp: float, *, now: float | None = None) -> str:
    """Format how long ago a moment was, compactly, for dashboard columns.

    Args:
        timestamp: The moment as a Unix timestamp.
        now: The current Unix time. Defaults to the system clock.

    Returns:
        str: The elapsed time, such as "45s ago", "3h ago", "2mo ago", or "1y ago".
    """
    current = datetime.now(tz=UTC).timestamp() if now is None else now
    # Clamp so a timestamp in the future from clock skew reads as now
    elapsed = max(0, int(current - timestamp))
    for unit_seconds, suffix in _AGE_UNITS:
        if elapsed >= unit_seconds:
            return f"{elapsed // unit_seconds}{suffix} ago"
    return f"{elapsed}s ago"


def _arrows_text(ahead: int, behind: int) -> Text:
    """Return ↑N for commits ahead and ↓N for commits behind, omitting zero counts."""
    text = Text()
    if ahead:
        text.append(f"↑{ahead}", style="green")
    if ahead and behind:
        text.append(" ")
    if behind:
        text.append(f"↓{behind}", style="red")
    return text


def _remote_text(row: BranchRow) -> Text:
    """Return the branch's state against its upstream: arrows, ✓, gone, or none."""
    if row.upstream_gone:
        return Text("gone", style="yellow")
    if row.tracking_ref is None:
        return Text("none", style="dim")
    if row.ahead_remote is None or row.behind_remote is None:
        return Text()
    if not row.ahead_remote and not row.behind_remote:
        return Text("✓", style="green")
    return _arrows_text(ahead=row.ahead_remote, behind=row.behind_remote)


def _changes_text(row: BranchRow) -> Text:
    """Return file-count and stash sigils, or "merged" for a merged branch with no changes.

    Renders +N ~N !N ?N for staged, modified, unmerged, and untracked counts, then
    ≡N for stashes. Only includes non-zero counts.
    """
    text = Text()
    parts: list[tuple[str, int, str]] = [
        ("+", row.staged, "green"),
        ("~", row.modified, "red"),
        ("!", row.unmerged, "bold yellow"),
        ("?", row.untracked, "cyan"),
        ("≡", row.stashes, "cyan"),
    ]
    for sigil, count, style in parts:
        if count:
            if text:
                text.append(" ")
            text.append(f"{sigil}{count}", style=style)
    if not text and row.is_merged:
        text.append("merged", style="magenta")
    return text


def render_branch_panel(rows: list[BranchRow]) -> Panel | None:
    """Render branch rows as a Rich Panel with a headed table, one row per branch.

    Columns show the current-branch marker and name, commits ahead/behind the
    default branch, state against the upstream, uncommitted changes and stashes,
    and the age of the last commit. Returns None when the row list is empty.

    Args:
        rows: The collected BranchRow data to render.

    Returns:
        A Rich Panel ready for console output, or None if rows is empty.
    """
    if not rows:
        return None

    table = Table(box=None, padding=(0, 1), pad_edge=False, show_edge=False, header_style="dim")
    # Rich shrinks only wrappable columns, so the branch column stays wrappable while
    # its text truncates: a narrow terminal shortens names and keeps every count whole
    table.add_column("branch")
    table.add_column(rows[0].target, no_wrap=True)
    table.add_column("remote", no_wrap=True)
    table.add_column("changes", no_wrap=True)
    table.add_column("updated", no_wrap=True, justify="right")

    for row in rows:
        # Style the appended span, not the Text, so only the current branch is bold
        name_text = Text(no_wrap=True, overflow="ellipsis")
        name_text.append(
            f"* {row.branch}" if row.is_current else f"  {row.branch}",
            style="bold default" if row.is_current else "default",
        )
        if row.is_worktree:
            name_text.append(" [wt]", style="dim")

        age_text = Text()
        if row.last_commit_time is not None:
            age_text.append(format_age(row.last_commit_time), style="dim")

        table.add_row(
            name_text,
            _arrows_text(ahead=row.ahead_target, behind=row.behind_target),
            _remote_text(row),
            _changes_text(row),
            age_text,
        )

    return Panel(table, title="Branches", border_style="dim")


def render_working_tree_panel(
    *,
    staged: int,
    modified: int,
    unmerged: int,
    untracked: int,
) -> Panel:
    """Render condensed working tree file status as a Rich Panel.

    Shows counts for each category when non-zero, or a clean indicator when
    all counts are zero.

    Args:
        staged: Number of staged files.
        modified: Number of modified (unstaged) files.
        unmerged: Number of files with merge conflicts.
        untracked: Number of untracked files.

    Returns:
        A Rich Panel showing working tree status.
    """
    text = Text()
    total = staged + modified + unmerged + untracked

    if total == 0:
        text.append("✓ Clean", style="green")
    else:
        parts: list[tuple[str, int, str]] = [
            (f"+{staged} staged", staged, "green"),
            (f"~{modified} modified", modified, "red"),
            (f"!{unmerged} unmerged", unmerged, "bold yellow"),
            (f"?{untracked} untracked", untracked, "cyan"),
        ]
        first = True
        for label, count, style in parts:
            if count:
                if not first:
                    text.append("  ")
                text.append(label, style=style)
                first = False

    return Panel(text, title="Working Tree", border_style="dim")
