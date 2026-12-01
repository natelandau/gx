# Contributing to gx

This guide explains how to set up a development environment, run the checks, and send a change.

## Set up the project

You need [uv](https://docs.astral.sh/uv/) and git. uv installs the correct Python version for you.

1. Clone the repository:

    ```sh
    git clone https://github.com/natelandau/gx.git
    cd gx
    ```

2. Install the project and its development tools:

    ```sh
    uv sync
    ```

3. Install the git hooks:

    ```sh
    uv run prek install
    ```

4. Run your local copy of gx:

    ```sh
    uv run gx --help
    ```

The git hooks run when you commit and when you push:

- Each commit: the linters run, the tests run if Python files changed, and the commit message is checked.
- Each push: the messages of all commits that are not on the remote default branch are checked again.

## Run the checks

Run the linters and the tests before you open a pull request. CI runs the same two commands.

```sh
uv run duty lint    # ruff, ty, typos, and the git hooks
uv run duty test    # pytest with a coverage report
```

To format your code, run `uv run ruff format`. The lint step checks formatting but does not change files.

The test and hook steps skip when they already passed on the same files, so a second run is fast. To force a full test run, use `GATE_CACHE_DISABLE=1 uv run duty test`.

## Write tests

Tests are in two folders:

- `tests/unit/` tests single functions, with git calls mocked.
- `tests/integration/` runs the CLI against real temporary git repositories.

`tests/conftest.py` has fixtures that create these repositories, such as `tmp_git_repo` and `empty_git_repo`. Use them instead of building a repository by hand.

The tests run in parallel and in random order. Every test must pass alone and in any order. The run header prints the random seed. If a test fails only in some orders, run that order again:

```sh
uv run duty test --randomly-seed=SEED
```

To run part of the suite, pass pytest arguments to `duty test`. For example, `uv run duty test tests/unit/test_push.py`.

## Commit messages and pull requests

Commit messages and pull request titles use [Conventional Commits](https://www.conventionalcommits.org):

```text
type(scope): subject
```

- Use one of these types: `build`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `style`, `test`.
- The scope is optional. It names the area that changes, such as `push` or `log`.
- Start the subject with a lowercase letter. Keep the first line to 60 characters or less.

Pull requests are squashed when they merge. The pull request title becomes the commit subject, so CI checks the title with the same rules.
