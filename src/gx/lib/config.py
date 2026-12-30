"""User configuration for gx, loaded from TOML file with env var overrides."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from nclutils import pp

from gx.constants import CONFIG_DIR

VALID_STRATEGIES: frozenset[str] = frozenset({"ask", "rebase", "merge", "ff-only"})
VALID_GRAPH_STYLES: frozenset[str] = frozenset({"auto", "unicode", "branch-symbols", "ascii"})


@dataclass(frozen=True)
class GxConfig:
    """User-configurable settings for gx.

    Immutable after creation. Defaults match the original hardcoded values
    so gx works identically without a config file.
    """

    branch_prefix: str = "feat"
    worktree_directory: str = ".worktrees"
    protected_branches: frozenset[str] = field(
        default_factory=lambda: frozenset({"main", "master", "develop"})
    )
    remote_name: str = "origin"
    nerd_font: bool = True
    show_author: bool = True
    integrate_strategy: str = "ask"
    graph_style: str = "auto"
    update_directories: tuple[str, ...] = ()
    update_depth: int = 1


def _load_toml() -> dict:
    """Load config from TOML file if it exists.

    Returns:
        A dict of parsed TOML data, or empty dict if the file is missing, unreadable,
        or invalid.
    """
    config_path = CONFIG_DIR / "config.toml"
    if not config_path.is_file():
        return {}

    try:
        with config_path.open("rb") as f:
            return tomllib.load(f)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        pp.warning(f"Invalid TOML in config file {config_path}, using defaults.")
        return {}
    except OSError as e:
        pp.warning(f"Could not read config file {config_path}: {e.strerror}. Using defaults.")
        return {}


def _extract_str(table: dict, key: str, config_path: str) -> str | None:
    """Extract a string value from a TOML table, warning if the type is wrong.

    Args:
        table: A TOML table dict.
        key: The key to look up in the table.
        config_path: Dotted config path for warning messages (e.g. "branches.prefix").

    Returns:
        The string value, or None if the key is absent or has the wrong type.
    """
    if key not in table:
        return None
    value = table[key]
    if isinstance(value, str):
        return value
    pp.warning(f"Config: {config_path} must be a string, got {type(value).__name__}. Skipping.")
    return None


def _extract_bool(table: dict, key: str, config_path: str) -> bool | None:
    """Extract a boolean value from a TOML table, warning if the type is wrong.

    Args:
        table: A TOML table dict.
        key: The key to look up in the table.
        config_path: Dotted config path for warning messages (e.g. "display.nerd_font").

    Returns:
        The boolean value, or None if the key is absent or has the wrong type.
    """
    if key not in table:
        return None
    value = table[key]
    if isinstance(value, bool):
        return value
    pp.warning(f"Config: {config_path} must be a boolean, got {type(value).__name__}. Skipping.")
    return None


def _valid_choice_or_warn(
    value: str, choices: frozenset[str], source: str, action: str
) -> str | None:
    """Return value if it is one of the allowed choices, else warn and drop it.

    Shared by the TOML and env-var readers so the two paths can never accept or
    reject different values.

    Args:
        value: The raw string.
        choices: The allowed values.
        source: Where the value came from, for the warning (e.g. "GX_INTEGRATE_STRATEGY").
        action: The verb describing the fallback (e.g. "Skipping", "Ignoring").

    Returns:
        The value if valid, otherwise None.
    """
    if value in choices:
        return value
    pp.warning(f"{source} must be one of {sorted(choices)}, got {value!r}. {action}.")
    return None


def _extract_display_values(display: dict) -> dict:
    """Extract and validate the [display] table.

    Args:
        display: The parsed `display` TOML table.

    Returns:
        A dict of validated config field names to values.
    """
    values: dict = {}
    if (nerd_font := _extract_bool(display, "nerd_font", "display.nerd_font")) is not None:
        values["nerd_font"] = nerd_font
    if (show_author := _extract_bool(display, "author", "display.author")) is not None:
        values["show_author"] = show_author
    if style := _extract_str(display, "graph_style", "display.graph_style"):
        valid = _valid_choice_or_warn(
            style, VALID_GRAPH_STYLES, "Config: display.graph_style", "Skipping"
        )
        if valid is not None:
            values["graph_style"] = valid
    return values


def _extract_table(data: dict, name: str) -> dict:
    """Return a top-level TOML table, warning when the key holds something else.

    Args:
        data: Parsed TOML dict.
        name: The table name (e.g. "branches").

    Returns:
        The table, or an empty dict if it is absent or not a table.
    """
    table = data.get(name, {})
    if isinstance(table, dict):
        return table
    pp.warning(f"Config: [{name}] must be a table, got {type(table).__name__}. Skipping.")
    return {}


@dataclass(frozen=True)
class _UpdateSettingSource:
    """Where [update] values came from, so warnings name the setting the user wrote.

    Attributes:
        directories_name: The name of the directories setting, for warnings.
        depth_name: The name of the depth setting, for warnings.
        action: The verb describing the fallback (e.g. "Skipping", "Ignoring").
    """

    directories_name: str
    depth_name: str
    action: str


_TOML_UPDATE_SOURCE = _UpdateSettingSource(
    directories_name="Config: update.directories",
    depth_name="Config: update.depth",
    action="Skipping",
)
_ENV_UPDATE_SOURCE = _UpdateSettingSource(
    directories_name="GX_UPDATE_DIRECTORIES", depth_name="GX_UPDATE_DEPTH", action="Ignoring"
)


def _extract_update_values(update: dict, *, source: _UpdateSettingSource) -> dict:
    """Extract and validate [update] values, so the TOML and env-var paths accept the same values.

    Args:
        update: The `update` table, or env-var values parsed into the same shape.
        source: Where the values came from, for warnings.

    Returns:
        A dict of validated config field names to values.
    """
    values: dict = {}
    if "directories" in update:
        directories = update["directories"]
        if isinstance(directories, list) and all(
            isinstance(d, str) and d.strip() for d in directories
        ):
            values["update_directories"] = tuple(directories)
        else:
            pp.warning(
                f"{source.directories_name} must be a list of non-empty strings, "
                f"got {directories!r}. {source.action}."
            )
    if "depth" in update:
        depth = update["depth"]
        # bool is an int subclass, so exclude it explicitly
        if isinstance(depth, int) and not isinstance(depth, bool) and depth >= 1:
            values["update_depth"] = depth
        else:
            pp.warning(
                f"{source.depth_name} must be an integer >= 1, got {depth!r}. {source.action}."
            )
    return values


def _extract_toml_values(data: dict) -> dict:
    """Extract and validate known config values from parsed TOML data.

    Args:
        data: Parsed TOML dict (possibly with nested tables).

    Returns:
        A flat dict of validated config field names to values.
    """
    values: dict = {}

    branches = _extract_table(data, "branches")
    if prefix := _extract_str(branches, "prefix", "branches.prefix"):
        values["branch_prefix"] = prefix
    if "protected" in branches:
        protected = branches["protected"]
        if isinstance(protected, list) and all(isinstance(b, str) for b in protected):
            values["protected_branches"] = frozenset(protected)
        else:
            pp.warning(
                f"Config: branches.protected must be a list of strings, got {protected!r}. "
                "Skipping."
            )

    worktree = _extract_table(data, "worktree")
    if directory := _extract_str(worktree, "directory", "worktree.directory"):
        values["worktree_directory"] = directory

    remote = _extract_table(data, "remote")
    if name := _extract_str(remote, "name", "remote.name"):
        values["remote_name"] = name

    values.update(_extract_display_values(_extract_table(data, "display")))

    integrate = _extract_table(data, "integrate")
    if strategy := _extract_str(integrate, "strategy", "integrate.strategy"):
        valid = _valid_choice_or_warn(
            strategy, VALID_STRATEGIES, "Config: integrate.strategy", "Skipping"
        )
        if valid is not None:
            values["integrate_strategy"] = valid

    values.update(
        _extract_update_values(update=_extract_table(data, "update"), source=_TOML_UPDATE_SOURCE)
    )

    return values


def _load_update_env_overrides() -> dict:
    """Load config overrides from the GX_UPDATE_* environment variables.

    Parses each value into the shape the [update] table uses, then validates it the same way. A
    value that cannot be parsed is passed on as the raw string, so the warning shows what the user
    set.

    Returns:
        A dict of config field names to override values.
    """
    update: dict = {}
    if val := os.environ.get("GX_UPDATE_DIRECTORIES"):
        update["directories"] = [d.strip() for d in val.split(",") if d.strip()] or val
    if val := os.environ.get("GX_UPDATE_DEPTH"):
        try:
            update["depth"] = int(val)
        except ValueError:
            update["depth"] = val
    return _extract_update_values(update=update, source=_ENV_UPDATE_SOURCE)


def _read_env_switch(name: str) -> bool | None:
    """Read an on/off environment variable, treating all but an explicit falsy token as on.

    Args:
        name: The environment variable to read.

    Returns:
        bool | None: The switch value, or None when the variable is not set.
    """
    value = os.environ.get(name)
    if value is None:
        return None
    return value.strip().lower() not in {"0", "false", "no", "off", ""}


def _load_display_env_overrides() -> dict:
    """Load config overrides from the environment variables for the [display] settings.

    Returns:
        A dict of config field names to override values.
    """
    overrides: dict = {}
    if (nerd_font := _read_env_switch("GX_NERD_FONT")) is not None:
        overrides["nerd_font"] = nerd_font
    if (show_author := _read_env_switch("GX_AUTHOR")) is not None:
        overrides["show_author"] = show_author
    if val := os.environ.get("GX_GRAPH_STYLE"):
        valid = _valid_choice_or_warn(val, VALID_GRAPH_STYLES, "GX_GRAPH_STYLE", "Ignoring")
        if valid is not None:
            overrides["graph_style"] = val
    return overrides


def _load_env_overrides() -> dict:
    """Load config overrides from GX_* environment variables.

    Returns:
        A dict of config field names to override values.
    """
    overrides: dict = {}

    if val := os.environ.get("GX_BRANCH_PREFIX"):
        overrides["branch_prefix"] = val

    if val := os.environ.get("GX_WORKTREE_DIRECTORY"):
        overrides["worktree_directory"] = val

    if val := os.environ.get("GX_PROTECTED_BRANCHES"):
        branches = frozenset(b.strip() for b in val.split(",") if b.strip())
        overrides["protected_branches"] = branches

    if val := os.environ.get("GX_REMOTE_NAME"):
        overrides["remote_name"] = val

    if val := os.environ.get("GX_INTEGRATE_STRATEGY"):
        valid = _valid_choice_or_warn(val, VALID_STRATEGIES, "GX_INTEGRATE_STRATEGY", "Ignoring")
        if valid is not None:
            overrides["integrate_strategy"] = val

    overrides.update(_load_display_env_overrides())
    overrides.update(_load_update_env_overrides())

    return overrides


def _build_config() -> GxConfig:
    """Build a GxConfig from defaults, TOML file, and env var overrides."""
    toml_data = _load_toml()
    values = _extract_toml_values(toml_data)
    env_overrides = _load_env_overrides()
    values.update(env_overrides)
    return GxConfig(**values)


config: GxConfig = _build_config()


def resolve_worktree_directory(repo_root: Path) -> Path:
    """Resolve the configured worktree directory to an absolute path.

    Absolute or home-relative paths (~/...) are used as-is.
    Relative paths are resolved against the repo root.

    Args:
        repo_root: The root directory of the current git repository.

    Returns:
        An absolute Path to the worktree directory.
    """
    expanded = Path(config.worktree_directory).expanduser()

    if expanded.is_absolute():
        return expanded

    return repo_root / expanded
