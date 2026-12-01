"""Tests for gx constants."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from gx.constants import xdg_config_home

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("value", ["", "relative/config"])
def test_xdg_config_home_ignores_empty_or_relative_value(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify an empty or relative XDG_CONFIG_HOME falls back to ~/.config."""
    # Given a home directory and an invalid XDG_CONFIG_HOME
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", value)

    # When / Then
    assert xdg_config_home() == tmp_path / ".config"


def test_xdg_config_home_uses_absolute_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify an absolute XDG_CONFIG_HOME is used as the config base directory."""
    # Given an absolute XDG_CONFIG_HOME
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    # When / Then
    assert xdg_config_home() == tmp_path
