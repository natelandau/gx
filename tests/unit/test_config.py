"""Tests for gx config loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from gx.lib.config import (
    GxConfig,
    _build_config,
    _extract_toml_values,
    _load_env_overrides,
    resolve_worktree_directory,
)


class TestBuildConfigDefaults:
    """Tests for _build_config with no file or env vars."""

    def test_returns_defaults_when_no_file(self, tmp_path, monkeypatch):
        """Verify _build_config returns defaults when config file does not exist."""
        # Given CONFIG_DIR points to an empty temp directory
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then all defaults are used
        assert cfg.branch_prefix == "feat"
        assert cfg.worktree_directory == ".worktrees"
        assert cfg.protected_branches == frozenset({"main", "master", "develop"})
        assert cfg.remote_name == "origin"


class TestTomlLoading:
    """Tests for loading config from TOML file."""

    def test_loads_all_keys_from_toml(self, tmp_path, monkeypatch):
        """Verify all TOML keys override defaults."""
        # Given a config file with all keys set
        config_file = tmp_path / "config.toml"
        config_file.write_text(
            '[branches]\nprefix = "feature"\nprotected = ["main", "production"]\n\n'
            '[worktree]\ndirectory = "wt"\n\n'
            '[remote]\nname = "upstream"\n'
        )
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then all values come from TOML
        assert cfg.branch_prefix == "feature"
        assert cfg.worktree_directory == "wt"
        assert cfg.protected_branches == frozenset({"main", "production"})
        assert cfg.remote_name == "upstream"

    def test_loads_partial_toml(self, tmp_path, monkeypatch):
        """Verify partial TOML only overrides specified keys."""
        # Given a config file with only branch prefix set
        config_file = tmp_path / "config.toml"
        config_file.write_text('[branches]\nprefix = "feature"\n')
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then only branch_prefix is overridden
        assert cfg.branch_prefix == "feature"
        assert cfg.worktree_directory == ".worktrees"
        assert cfg.protected_branches == frozenset({"main", "master", "develop"})
        assert cfg.remote_name == "origin"

    def test_ignores_unknown_keys(self, tmp_path, monkeypatch):
        """Verify unknown TOML keys are silently ignored."""
        # Given a config file with an unknown key
        config_file = tmp_path / "config.toml"
        config_file.write_text('[branches]\nprefix = "feature"\n\n[unknown]\nfoo = "bar"\n')
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then known keys load and unknown keys are ignored
        assert cfg.branch_prefix == "feature"

    @pytest.mark.parametrize(
        "content",
        [b"this is not valid toml [[[", b'[branches]\nprefix = "\xff"\n'],
        ids=["bad-syntax", "bad-utf8"],
    )
    def test_warns_on_invalid_toml(self, tmp_path, monkeypatch, capsys, content):
        """Verify an invalid config file warns and falls back to defaults."""
        # Given a config file that is not valid TOML
        (tmp_path / "config.toml").write_bytes(content)
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then defaults are used and a warning is printed
        assert cfg.branch_prefix == "feat"
        captured = capsys.readouterr()
        assert "config" in captured.err.lower() or "toml" in captured.err.lower()

    def test_warns_on_unreadable_file(self, tmp_path, monkeypatch, mocker, capsys):
        """Verify an unreadable config file warns and falls back to defaults."""
        # Given a config file that cannot be opened
        (tmp_path / "config.toml").write_text('[branches]\nprefix = "feature"\n')
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        mocker.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied"))

        # When building config
        cfg = _build_config()

        # Then defaults are used and a warning is printed
        assert cfg.branch_prefix == "feat"
        assert capsys.readouterr().err

    @pytest.mark.parametrize(
        ("content", "named_in_warning"),
        [("[branches]\nprefix = 123\n", "prefix"), ('branches = "main"\n', "branches")],
        ids=["key", "table"],
    )
    def test_warns_on_wrong_type(self, tmp_path, monkeypatch, capsys, content, named_in_warning):
        """Verify a key or table of the wrong type warns and is skipped."""
        # Given a config file with a value of the wrong type
        (tmp_path / "config.toml").write_text(content)
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then the default is used and a warning names the bad setting
        assert cfg.branch_prefix == "feat"
        assert named_in_warning in capsys.readouterr().err.lower()

    @pytest.mark.parametrize(
        ("key", "field"), [("nerd_font", "nerd_font"), ("author", "show_author")]
    )
    def test_loads_display_switch_from_toml(self, tmp_path, monkeypatch, key, field):
        """Verify each [display] boolean is read from TOML."""
        # Given a config file that turns the setting off
        config_file = tmp_path / "config.toml"
        config_file.write_text(f"[display]\n{key} = false\n")
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then the setting is off
        assert getattr(cfg, field) is False

    def test_warns_on_nerd_font_wrong_type(self, tmp_path, monkeypatch, capsys):
        """Verify a non-boolean display.nerd_font warns and keeps the default."""
        # Given a config file with a string instead of a boolean
        config_file = tmp_path / "config.toml"
        config_file.write_text('[display]\nnerd_font = "yes"\n')
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)

        # When building config
        cfg = _build_config()

        # Then the default is kept and a warning names the key
        assert cfg.nerd_font is True
        captured = capsys.readouterr()
        assert "nerd_font" in captured.err.lower()


class TestEnvVarOverrides:
    """Tests for environment variable overrides."""

    def test_env_overrides_defaults(self, tmp_path, monkeypatch):
        """Verify env vars override default values."""
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        monkeypatch.setenv("GX_BRANCH_PREFIX", "feature")
        monkeypatch.setenv("GX_REMOTE_NAME", "upstream")
        cfg = _build_config()
        assert cfg.branch_prefix == "feature"
        assert cfg.remote_name == "upstream"

    def test_env_overrides_toml(self, tmp_path, monkeypatch):
        """Verify env vars take priority over TOML values."""
        config_file = tmp_path / "config.toml"
        config_file.write_text('[branches]\nprefix = "feature"\n')
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        monkeypatch.setenv("GX_BRANCH_PREFIX", "fix")
        cfg = _build_config()
        assert cfg.branch_prefix == "fix"

    def test_env_worktree_directory(self, tmp_path, monkeypatch):
        """Verify GX_WORKTREE_DIRECTORY env var works."""
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        monkeypatch.setenv("GX_WORKTREE_DIRECTORY", "~/worktrees")
        cfg = _build_config()
        assert cfg.worktree_directory == "~/worktrees"

    def test_env_protected_branches_comma_separated(self, tmp_path, monkeypatch):
        """Verify GX_PROTECTED_BRANCHES parses comma-separated values."""
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        monkeypatch.setenv("GX_PROTECTED_BRANCHES", "main, production")
        cfg = _build_config()
        assert cfg.protected_branches == frozenset({"main", "production"})

    def test_env_protected_branches_filters_empty(self, tmp_path, monkeypatch):
        """Verify trailing commas don't produce empty entries."""
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        monkeypatch.setenv("GX_PROTECTED_BRANCHES", "main, master,")
        cfg = _build_config()
        assert cfg.protected_branches == frozenset({"main", "master"})

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("false", False), ("0", False), ("no", False), ("off", False), ("true", True)],
    )
    @pytest.mark.parametrize(
        ("variable", "field"), [("GX_NERD_FONT", "nerd_font"), ("GX_AUTHOR", "show_author")]
    )
    def test_env_switch_parses_truthiness(
        self, tmp_path, monkeypatch, variable, field, value, expected
    ):
        """Verify boolean variables parse common truthy/falsy strings."""
        monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
        monkeypatch.setenv(variable, value)
        cfg = _build_config()
        assert getattr(cfg, field) is expected


class TestResolveWorktreeDirectory:
    """Tests for resolve_worktree_directory()."""

    def test_relative_path_resolves_against_repo_root(self, tmp_path, monkeypatch):
        """Verify relative path is resolved against the repo root."""
        monkeypatch.setattr("gx.lib.config.config", GxConfig(worktree_directory=".worktrees"))
        result = resolve_worktree_directory(tmp_path)
        assert result == tmp_path / ".worktrees"

    def test_absolute_path_used_as_is(self, tmp_path, monkeypatch):
        """Verify absolute path is used without modification."""
        absolute_dir = str(tmp_path / "worktrees")
        monkeypatch.setattr("gx.lib.config.config", GxConfig(worktree_directory=absolute_dir))
        result = resolve_worktree_directory(tmp_path / "repo")
        assert result == Path(absolute_dir)

    def test_home_relative_path_expands(self, monkeypatch):
        """Verify ~/path expands the home directory."""
        monkeypatch.setattr("gx.lib.config.config", GxConfig(worktree_directory="~/worktrees"))
        result = resolve_worktree_directory(Path("/some/repo"))
        assert result == Path.home() / "worktrees"
        assert result.is_absolute()


def test_extract_toml_values_integrate_strategy_valid() -> None:
    """Verify a valid integrate.strategy is read from TOML."""
    # Given TOML with a valid strategy
    data = {"integrate": {"strategy": "rebase"}}
    # When extracting values
    values = _extract_toml_values(data)
    # Then the strategy is picked up
    assert values["integrate_strategy"] == "rebase"


def test_extract_toml_values_integrate_strategy_invalid_falls_back(capsys) -> None:
    """Verify an invalid integrate.strategy is dropped so the default applies."""
    # Given TOML with an invalid strategy
    data = {"integrate": {"strategy": "bogus"}}
    # When extracting values
    values = _extract_toml_values(data)
    # Then the invalid value is not applied
    assert "integrate_strategy" not in values
    # And a warning is emitted
    captured = capsys.readouterr()
    assert "integrate.strategy" in captured.err.lower()


def test_load_env_overrides_integrate_strategy(monkeypatch) -> None:
    """Verify GX_INTEGRATE_STRATEGY overrides the strategy."""
    # Given the env var set to a valid strategy
    monkeypatch.setenv("GX_INTEGRATE_STRATEGY", "merge")
    # When loading env overrides
    overrides = _load_env_overrides()
    # Then the override is present
    assert overrides["integrate_strategy"] == "merge"


def test_load_env_overrides_integrate_strategy_invalid_falls_back(monkeypatch, capsys) -> None:
    """Verify an invalid GX_INTEGRATE_STRATEGY is rejected and falls back to default."""
    # Given the env var set to an invalid strategy
    monkeypatch.setenv("GX_INTEGRATE_STRATEGY", "bogus")
    # When loading env overrides
    overrides = _load_env_overrides()
    # Then the invalid value is not applied
    assert "integrate_strategy" not in overrides
    # And a warning is emitted
    captured = capsys.readouterr()
    assert "gx_integrate_strategy" in captured.err.lower()


def test_loads_graph_style_from_toml(tmp_path, monkeypatch) -> None:
    """Verify display.graph_style is read from TOML."""
    # Given a config file selecting ascii
    (tmp_path / "config.toml").write_text('[display]\ngraph_style = "ascii"\n')
    monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
    monkeypatch.delenv("GX_GRAPH_STYLE", raising=False)

    # When building config
    cfg = _build_config()

    # Then the style is applied
    assert cfg.graph_style == "ascii"


def test_invalid_graph_style_in_toml_warns_and_skips(tmp_path, monkeypatch, capsys) -> None:
    """Verify an invalid display.graph_style warns and keeps the default."""
    # Given a config file with an unknown style
    (tmp_path / "config.toml").write_text('[display]\ngraph_style = "fancy"\n')
    monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
    monkeypatch.delenv("GX_GRAPH_STYLE", raising=False)

    # When building config
    cfg = _build_config()

    # Then the default is kept and a warning names the key
    assert cfg.graph_style == "auto"
    assert "display.graph_style" in capsys.readouterr().err.lower()


def test_graph_style_env_override(tmp_path, monkeypatch) -> None:
    """Verify GX_GRAPH_STYLE overrides the TOML value."""
    # Given a TOML style and a different env style
    (tmp_path / "config.toml").write_text('[display]\ngraph_style = "ascii"\n')
    monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
    monkeypatch.setenv("GX_GRAPH_STYLE", "branch-symbols")

    # When building config
    cfg = _build_config()

    # Then the env value wins
    assert cfg.graph_style == "branch-symbols"


def test_invalid_graph_style_env_ignored(tmp_path, monkeypatch, capsys) -> None:
    """Verify an invalid GX_GRAPH_STYLE is ignored with a warning."""
    # Given a valid TOML style and an invalid env style
    (tmp_path / "config.toml").write_text('[display]\ngraph_style = "ascii"\n')
    monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
    monkeypatch.setenv("GX_GRAPH_STYLE", "nope")

    # When building config
    cfg = _build_config()

    # Then the TOML value is kept and a warning is emitted
    assert cfg.graph_style == "ascii"
    assert "gx_graph_style" in capsys.readouterr().err.lower()


@pytest.mark.parametrize(
    ("toml_text", "env", "expected_directories", "expected_depth"),
    [
        pytest.param("", {}, (), 1, id="defaults"),
        pytest.param(
            '[update]\ndirectories = ["~/a", "~/b"]\ndepth = 2\n',
            {},
            ("~/a", "~/b"),
            2,
            id="toml-values",
        ),
        pytest.param(
            '[update]\ndirectories = ["~/x"]\ndepth = 2\n',
            {"GX_UPDATE_DIRECTORIES": "~/a, ~/b", "GX_UPDATE_DEPTH": "3"},
            ("~/a", "~/b"),
            3,
            id="env-wins-over-toml",
        ),
    ],
)
def test_update_config_sources(
    tmp_path, monkeypatch, toml_text, env, expected_directories, expected_depth
) -> None:
    """Verify [update] values come from TOML and env vars override them."""
    # Given a config file and env vars
    (tmp_path / "config.toml").write_text(toml_text)
    monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
    monkeypatch.delenv("GX_UPDATE_DIRECTORIES", raising=False)
    monkeypatch.delenv("GX_UPDATE_DEPTH", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    # When building config
    cfg = _build_config()

    # Then the expected values apply
    assert cfg.update_directories == expected_directories
    assert cfg.update_depth == expected_depth


@pytest.mark.parametrize(
    ("toml_text", "env", "warned_name"),
    [
        pytest.param("[update]\ndepth = 0\n", {}, "update.depth", id="toml-depth-zero"),
        pytest.param('[update]\ndepth = "2"\n', {}, "update.depth", id="toml-depth-string"),
        pytest.param("[update]\ndepth = true\n", {}, "update.depth", id="toml-depth-bool"),
        pytest.param(
            '[update]\ndirectories = "~/repos"\n', {}, "update.directories", id="toml-dirs-string"
        ),
        pytest.param(
            '[update]\ndirectories = ["~/repos", ""]\n',
            {},
            "update.directories",
            id="toml-dirs-empty-string",
        ),
        pytest.param(
            "", {"GX_UPDATE_DIRECTORIES": " , "}, "gx_update_directories", id="env-dirs-blank"
        ),
        pytest.param("", {"GX_UPDATE_DEPTH": "zero"}, "gx_update_depth", id="env-depth-text"),
        pytest.param("", {"GX_UPDATE_DEPTH": "0"}, "gx_update_depth", id="env-depth-zero"),
    ],
)
def test_invalid_update_config_warns_and_keeps_default(
    tmp_path, monkeypatch, capsys, toml_text, env, warned_name
) -> None:
    """Verify invalid [update] values warn and leave the defaults in place."""
    # Given an invalid config file or env var
    (tmp_path / "config.toml").write_text(toml_text)
    monkeypatch.setattr("gx.lib.config.CONFIG_DIR", tmp_path)
    monkeypatch.delenv("GX_UPDATE_DIRECTORIES", raising=False)
    monkeypatch.delenv("GX_UPDATE_DEPTH", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    # When building config
    cfg = _build_config()

    # Then defaults are kept and a warning names the setting
    assert cfg.update_directories == ()
    assert cfg.update_depth == 1
    assert warned_name in capsys.readouterr().err.lower()
