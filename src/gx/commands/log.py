"""Log subcommand for gx."""

from __future__ import annotations

import typer
from nclutils import pp

from gx.lib.git import check_git_repo, set_dry_run
from gx.lib.log_graph import LogGraph
from gx.lib.log_panel import LogPanel
from gx.lib.nclutils_logging import set_verbosity
from gx.lib.options import DRY_RUN_OPTION, VERBOSE_OPTION

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


DEFAULT_COUNT = 15

COUNT_OPTION: int | None = typer.Option(
    None,
    "--count",
    "-c",
    help=f"Number of commits to show (default {DEFAULT_COUNT}). With --graph, show exactly the newest N commits, unfolded.",
    show_default=False,
    ge=1,
)
FULL_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--full",
    help="Show full commit bodies, or every commit with --graph.",
)
GRAPH_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--graph",
    "-g",
    help="Show branch graph.",
)
AUTHOR_OPTION: bool | None = typer.Option(
    None,
    "--author/--no-author",
    help="Show or hide commit authors. Overrides display.author.",
    show_default=False,
)


def _run_graph_mode(count: int | None, *, fold: bool, show_author: bool | None) -> None:
    """Execute graph rendering mode.

    Without an explicit count the graph reaches back to every branch's fork point;
    an explicit count caps it at the newest commits and shows every one of them.
    """
    capped = count is not None
    graph = LogGraph(
        count=count or DEFAULT_COUNT,
        fold=fold and not capped,
        cap=capped,
        show_author=show_author,
    )
    lines = graph.render(width=pp.console().width)
    if not lines:
        pp.warning("No commits found.")
        return

    # Wrapped lines would spill into the graph lanes, so long ones are cut instead.
    for line in lines:
        pp.console().print(line, no_wrap=True, overflow="ellipsis", crop=True)


@app.callback(invoke_without_command=True)
def log(
    ctx: typer.Context,  # noqa: ARG001
    count: int | None = COUNT_OPTION,
    full: bool = FULL_OPTION,  # noqa: FBT001
    graph: bool = GRAPH_OPTION,  # noqa: FBT001
    author: bool | None = AUTHOR_OPTION,  # noqa: FBT001
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,  # noqa: FBT001
) -> None:
    """Show a pretty commit log.

    Displays a scannable list of recent commits with color-coded SHA, relative time, subject, and author. Inline badges show where branches and tags point.

    [bold]Modes:[/bold]

    - Default: clean grid with aligned columns inside a panel
    - --full: includes commit bodies below each entry
    - --graph: branch graph reaching back to where each local branch forks, with long runs of commits folded, each branch colored, ref badges by type with sync state (`↑n↓m`, `⇅`), a `↑` after the SHA of unpushed commits, worktree marks (`⌂ folder`), an `◌ uncommitted` line above dirty branch tips, `merged`/`gone` marks, a color legend below, and a `gx clean` hint when branches are stale
    - --graph --full: branch graph with every commit shown

    [bold]Examples:[/bold]

      gx log                Show last 15 commits
      gx log -c 30          Show last 30 commits
      gx log --full         Include commit bodies
      gx log --no-author    Leave out the author column
      gx log --graph        Show graph of all branches
      gx log --graph -c 20  Show graph of the newest 20 commits, unfolded
      gx log --graph --full Show graph without folding commits
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)
    check_git_repo()

    if graph:
        _run_graph_mode(count, fold=not full, show_author=author)
    else:
        panel = LogPanel(
            count=count or DEFAULT_COUNT, title="Log", show_body=full, show_author=author
        ).render()
        if panel:
            pp.console().print(panel)
        else:
            pp.warning("No commits found.")
