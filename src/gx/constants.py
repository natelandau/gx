"""Constants for the gx package."""

import os
from pathlib import Path
from typing import Literal

PACKAGE_NAME = (
    __package__.replace("_", "-").replace(".", "-").replace(" ", "-") if __package__ else "gx"
)


def xdg_config_home() -> Path:
    """Return the XDG config base directory, falling back to ``~/.config``.

    The XDG spec treats an empty or relative ``XDG_CONFIG_HOME`` as unset, so such
    a value never sends the config lookup into the current directory.
    """
    configured = Path(os.environ.get("XDG_CONFIG_HOME", "")).expanduser()
    if configured.is_absolute():
        return configured
    return Path("~/.config").expanduser()


CONFIG_DIR = xdg_config_home() / PACKAGE_NAME


READ_ONLY_GIT_COMMANDS: frozenset[str] = frozenset(
    {
        "status",
        "log",
        "diff",
        "show",
        "rev-parse",
        "ls-files",
        "describe",
        "merge-base",
        "for-each-ref",
        "rev-list",
        "shortlog",
        "check-ref-format",
        "check-ignore",
        "cherry",
    }
)

READ_ONLY_GIT_COMPOUND_COMMANDS: dict[str, frozenset[str]] = {
    "branch": frozenset(
        {"--merged", "--no-merged", "-vv", "--list", "-l", "-a", "--all", "-r", "--remotes"}
    ),
    "config": frozenset({"--get", "--get-all", "--get-regexp", "--list", "-l"}),
    "remote": frozenset({"-v", "--verbose", "get-url", "show"}),
    "stash": frozenset({"list"}),
    "worktree": frozenset({"list"}),
}

# Subcommands whose bare form, with no further arguments, only lists
READ_ONLY_BARE_GIT_COMMANDS: frozenset[str] = frozenset({"branch", "remote"})

# A listing flag such as `-r` does not make `git branch -r -d <name>` read-only
MUTATING_GIT_COMPOUND_FLAGS: dict[str, frozenset[str]] = {
    "branch": frozenset(
        {
            "-d",
            "-D",
            "--delete",
            "-m",
            "-M",
            "--move",
            "-c",
            "-C",
            "--copy",
            "-f",
            "--force",
            "-u",
            "--set-upstream-to",
            "--unset-upstream",
            "--edit-description",
            "-t",
            "--track",
            "--no-track",
        }
    ),
}

# `--all` alone also walks stash WIP/index commits and git-notes commits, which are not history
LOG_REF_EXCLUDES: tuple[str, ...] = ("--exclude=refs/stash", "--exclude=refs/notes/*")
LOG_ALL_REFS_ARGS: tuple[str, ...] = (*LOG_REF_EXCLUDES, "--all")

GH_TIMEOUT = 15

StaleReason = Literal["gone", "merged", "squash-merged", "empty"]
