# CLAUDE.md

`gx`: Python CLI (Typer + Rich) that wraps common git workflows. Entry point `gx.cli:main`.

## Commands

```bash
uv sync                # install dependencies
uv run gx [COMMAND]    # run the CLI
uv run duty lint       # ruff, ty, typos, prek hooks
uv run duty test       # pytest with coverage
```

- Run checks only through `uv run duty lint` and `uv run duty test`, not bare `pytest` or `prek`. The `test` and `prek` duties run through `gate-cache`: a gate skips when it already passed on the same working-tree content. A direct run neither reads nor writes the shared markers.
- `uv run gate-cache status`: gates passed on the current content. `GATE_CACHE_DISABLE=1 uv run duty test` forces a run. `duty test` with extra pytest arguments always runs.
- Run `uv run gate-cache --skill` and read its guide before adding, changing, or removing a gate in `duties.py`.

## Code rules

- Console output: `from nclutils import pp` (`pp.info`, `pp.step`, `pp.debug`, ...). Rich tables and panels: `pp.console().print(...)`. Never `print()` or `rich.Console()`.
- Git: call `git(...)` from `gx.lib.git`, never `subprocess`. Fail a command on a bad result with `raise_on_error(result)`.
- Dry run: mutating git commands return a synthetic success with empty output. A git subcommand that only reads goes in `READ_ONLY_GIT_COMMANDS` (`constants.py`), or `READ_ONLY_GIT_COMPOUND_COMMANDS` when only some of its arguments read, or dry run skips it. `git("fetch", ..., run_in_dry_run=True)` runs anyway, so a preview reads fresh remote refs.
- Verbosity: set it with `set_verbosity()` from `gx.lib.nclutils_logging`, not `pp.configure()`, so the git command log follows `-v`.
- An unborn HEAD (repo with no commits) makes commit-based git queries fail with "malformed object name". Check `has_commits()` from `gx.lib.branch` first.
- `gx pull`, `gx integrate`, and `gx update` share one reconcile engine in `gx.lib.sync`. Change divergence handling there, not in a command.
- New subcommand: a module in `src/gx/commands/` with its own `typer.Typer()` and `@app.callback(invoke_without_command=True)`, registered in `cli.py` with `app.add_typer()`. Take `-v` and `-n` from `gx.lib.options`.

## Tests

- `tests/unit/`: functions, git mocked. `tests/integration/`: the CLI through `CliRunner` against real temporary repos.
- Git repo fixtures and helpers (`tmp_git_repo`, `empty_git_repo`, `create_tmp_commit`, ...) live in `tests/conftest.py`. Use them, not hand-built repos.
- Tests run in parallel (pytest-xdist) and in random order (pytest-randomly). Every test must pass alone and in any order. Reproduce an order with `uv run duty test --randomly-seed=<seed>` (seed printed in the run header), or `--randomly-seed=last`.
- gx reads its config once, at import. `tests/conftest.py` hides the developer's config file and `GX_*` variables before gx loads. Set config in a test with `monkeypatch.setattr` on the `config` object or on `CONFIG_DIR`.
