"""Integration tests for gx status."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from typer.testing import CliRunner

from gx.cli import app
from tests.conftest import (
    checkout_tmp_branch,
    create_tmp_branch,
    create_tmp_commit,
    delete_tmp_remote_branch,
    push_tmp_branch,
)

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


def test_branch_panel_reports_each_branch_state(tmp_git_repo: Path) -> None:
    """Verify the branch panel shows main arrows, upstream state, merged, and age per branch."""
    create_tmp_branch(tmp_git_repo, "feat/ahead")
    create_tmp_commit(tmp_git_repo)
    push_tmp_branch(tmp_git_repo)
    create_tmp_commit(tmp_git_repo)

    checkout_tmp_branch(tmp_git_repo, "main")
    create_tmp_branch(tmp_git_repo, "feat/merged")
    push_tmp_branch(tmp_git_repo)
    delete_tmp_remote_branch(tmp_git_repo, "feat/merged")

    checkout_tmp_branch(tmp_git_repo, "main")
    create_tmp_branch(tmp_git_repo, "spike/local")
    create_tmp_commit(tmp_git_repo)
    checkout_tmp_branch(tmp_git_repo, "main")

    result = runner.invoke(app, ["status", "-b", "-a"], env={"COLUMNS": "120"})

    assert result.exit_code == 0, result.output
    rows = {
        cells[0]: cells[1:]
        for line in result.output.splitlines()
        if (cells := line.strip("│ *").split())
    }
    assert rows["feat/ahead"][:2] == ["↑2", "↑1"]
    # Seconds or minutes, so a slow run past the minute mark still passes
    assert re.fullmatch(r"\d+[sm]", rows["feat/ahead"][2])
    assert rows["feat/ahead"][3] == "ago"
    assert rows["feat/merged"][:2] == ["gone", "merged"]
    assert rows["spike/local"][:2] == ["↑1", "none"]
    assert rows["main"][0] == "✓"
