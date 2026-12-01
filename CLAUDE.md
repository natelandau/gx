# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

`gx` is a Python CLI tool that wraps common git commands (push, pull, feature branch management, branch cleanup). Built with Typer and Rich.

## Running

```bash
uv run gx [COMMAND]
uv run gx --help
uv run gx push
uv run gx done               # Clean up after merged PR
```

## Development

```bash
uv sync                  # Install dependencies
uv run duty lint         # Run all linters (ruff, ty, typos, prek)
uv run duty test         # Run tests with coverage
uv run ruff check src/   # Check code quality
uv run ruff format src/  # Format code
```

The `test` and `prek` duties run through `gate-cache`, so each one skips when it already passed on the same working-tree content. The ruff, ty, and typos duties are fast and always run. `uv run gate-cache status` shows which gates passed. `GATE_CACHE_DISABLE=1 uv run duty test` forces a run. `duty test` with extra pytest arguments always runs.

- Run checks only through `uv run duty lint` and `uv run duty test`, never by calling pytest or prek directly. A direct run neither reads nor writes the shared gate-cache markers.
- Run `uv run gate-cache --skill` and read its guide before adding, changing, or removing a gate in `duties.py`.

## Architecture

### Package Structure

```
src/gx/
    __init__.py              # Version string
    cli.py                   # Root Typer app, subcommand registration, main()
    constants.py             # Package constants (read-only command sets, paths)
    commands/
        __init__.py
        clean.py             # Branch/worktree cleanup (UI, confirmation, removal)
        done.py              # Post-merge cleanup: checkout main, pull, delete branch
        feat.py              # Feature branch/worktree management
        info.py              # Repository dashboard
        integrate.py        # Reconcile a diverged branch (rebase vs merge)
        log.py               # Git log subcommand
        pull.py              # Pull subcommand
        push.py              # Push subcommand
        status.py            # Status subcommand
    lib/
        __init__.py
        branch.py            # Branch queries: current, default, merged/gone/empty
        config.py            # User config (GxConfig), TOML loading, env overrides
        display.py           # Shared Rich renderers: branch panel, working tree panel
        git.py               # Git subprocess wrapper, raise_on_error, dry-run
        github.py            # GitHub CLI wrapper (gh)
        graph_layout.py      # Commit-graph lane layout and glyph drawing (charsets, cells)
        info_panels.py       # RepoPanel, GitHubPanel, StashPanel, WorktreePanel classes
        log_badges.py        # Typed ref badges and sync suffixes for the log graph
        log_context.py       # Branch ownership, reachability, and colors for the log graph
        log_graph.py         # LogGraph class: --graph built on graph_layout, fork-point window, folds
        log_panel.py         # LogPanel class: git log rendering with inline ref badges
        options.py           # Shared Typer options (VERBOSE_OPTION, DRY_RUN_OPTION)
        refs.py              # Ref decoration parser (%D) and remote helpers (names, host glyphs)
        stale_analyzer.py    # StaleAnalyzer class: identifies stale branches/worktrees
        status_panel.py      # StatusPanel class: porcelain parsing + file tree rendering
        worktree.py          # Worktree management: list (enriched), create, remove
```

### CLI Wiring

- Root `typer.Typer()` in `cli.py` registers subcommands via `app.add_typer()`
- Each subcommand module exports its own `typer.Typer()` instance
- Subcommands use `@app.callback(invoke_without_command=True)` to allow future sub-subcommands
- Entry point: `gx.cli:main` (configured in `pyproject.toml`)

### Console Output

- Output is handled by the external `nclutils` package via its `pp` printer. Never call `print()` or instantiate `rich.Console()` directly
- Import the printer: `from nclutils import pp`
    - `pp.step("message")`: context manager that shows a spinner while running and `✓`/`✗` on completion
        - Use `s.sub("text")` inside `with pp.step(...) as s:` to queue sub-items
    - `pp.success(msg, details=[...])`: terminal success line with optional sub-items
    - `pp.info(msg)`: informational line
    - `pp.debug(msg)`: shown with `-v`
    - `pp.trace(msg)`: shown with `-vv`
    - `pp.dryrun(msg)`: always shown, prefixed `[dry-run]`
    - `pp.warning(msg, details=[...])` / `pp.error(msg, details=[...])`: stderr; pass a list for follow-up lines
- For tables/panels/direct Rich usage: `pp.console().print(...)`
- Verbosity set via `-v`/`-vv` flags on root command, wired through `pp.configure(verbosity=...)`

### Git Execution

- Git commands run through `src/gx/lib/git.py`. Never call `subprocess` directly
- Import: `from gx.lib.git import git, raise_on_error, check_git_installed, check_git_repo, set_dry_run, get_dry_run`
- `git("push", "origin", "main")` returns an `nclutils` `CompletedCommand`
    - `.ok`: True if returncode == 0
    - `.stdout` / `.stderr`: captured output
    - `.command_line`: full command string
- `raise_on_error(result)`: prints stderr via `pp.error()` and raises `typer.Exit(1)` on failure, returns the result on success (chainable)
- Commands time out after 30 s by default (`timeout=None` disables); a timed-out command returns a failed result
- Command logging: `debug()` logs the command (visible with `-v`), `trace()` pipes stdout/stderr lines (visible with `-vv`)
- Dry-run: `--dry-run`/`-n` flag on each subcommand. Mutating commands return synthetic success; read-only commands defined in `READ_ONLY_GIT_COMMANDS` (constants.py) always execute
- `check_git_installed()`: called once in root CLI callback; verifies git is on PATH
- `check_git_repo()`: call in each subcommand callback; verifies cwd is a git repo

### Branch Queries

- Branch queries run through `src/gx/lib/branch.py`
- Import: `from gx.lib.branch import current_branch, default_branch, has_commits, is_merged, is_gone, is_empty, has_upstream, tracking_branch`
- `current_branch()`: returns branch name or `None` for detached HEAD
- `default_branch()`: detects default branch (remote → local main → local master → current branch)
- `has_commits()`: True if the repo has at least one commit; `False` for an unborn HEAD (brand-new repo). Gate commit-dependent queries (merged/gone/empty, ahead/behind) on it so they don't abort with "malformed object name"
- `has_upstream()` / `tracking_branch()`: check/get remote tracking info
- `is_merged(branch, target)`: True if branch is merged into target
- `is_gone(branch)`: True if upstream was deleted on remote
- `is_empty(branch, target)`: True if zero commits ahead of target

### Worktree Management

- Worktree operations run through `src/gx/lib/worktree.py`
- Import: `from gx.lib.worktree import list_worktrees, missing_worktrees, checked_out_branches, create_worktree, remove_worktree, WorktreeInfo`
- `list_worktrees()`: returns `list[WorktreeInfo]` enriched with branch status flags; registrations whose folder is gone (prunable) are left out
- `missing_worktrees()`: paths of unlocked registrations whose folder is gone, for telling the user to run `git worktree prune`
- `checked_out_branches()`: branches held by any non-prunable registration (including locked ones with no folder), which git refuses to delete
- `WorktreeInfo` fields: `path`, `branch`, `commit`, `is_bare`, `is_main`, `is_merged`, `is_gone`, `is_empty`, `is_locked`
- `create_worktree(path, branch)`: prunes stale registrations, then creates worktree with new branch
- `remove_worktree(path)`: removes worktree
- `is_main` and `is_locked` worktrees are never cleanup candidates

### Sync and Reconcile

- The reconcile engine lives in `src/gx/lib/sync.py`, shared by `pull` and `integrate`: one engine, two entry points
- Import: `from gx.lib.sync import SyncState, Strategy, classify_sync_state, resolve_strategy, reconcile_divergence`
- `classify_sync_state(ahead, behind)`: returns `SyncState.UP_TO_DATE`, `FAST_FORWARD`, or `DIVERGED` from ahead/behind counts
- `resolve_strategy(...)`: picks a `Strategy` (`REBASE`/`MERGE`/`FF_ONLY`) by precedence: explicit flag, then `integrate.strategy` config, then `None` to signal the caller should prompt
- `reconcile_divergence(...)`: orchestrates a diverged branch, previewing the commits on each side, resolving the strategy, and executing the rebase or merge, reporting conflicts and rolling back a stash on failure
- `integrate.strategy` config (`ask`/`rebase`/`merge`/`ff-only`, default `ask`) drives the default reconcile strategy for both `gx pull` and `gx integrate`

### Adding a New Subcommand

1. Create `src/gx/commands/<name>.py` with its own `typer.Typer()` and `@app.callback()`
2. In `cli.py`, import and register: `app.add_typer(<name>.app, name="<name>")`
3. Add tests in `tests/`

### Testing

- `tests/integration/` used for testing the CLI
- `tests/unit/` used for testing the underlying functionality of the package
- Tests run in parallel (pytest-xdist) and in random order (pytest-randomly). Every test must pass alone and in any order. The seed is printed in the run header. Reproduce an order with `uv run duty test --randomly-seed=<seed>`, or `--randomly-seed=last` for the previous run.
- `tests/conftest.py` hides the developer's gx config file and `GX_*` variables before any gx module loads, because gx reads its config once at import. Set config in a test with `monkeypatch.setattr` on the `config` object or on `CONFIG_DIR`.

## Conventions

- Functions: `snake_case`
- Constants: `UPPER_SNAKE_CASE`
- Docstrings: Google format
- Type hints on all function signatures
- Ruff for linting and formatting
