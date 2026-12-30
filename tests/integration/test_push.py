"""Integration tests for gx push command."""

import pytest
from nclutils.pp.emitter import Step
from typer.testing import CliRunner

from gx.cli import app
from gx.lib.git import git
from tests.conftest import (
    checkout_tmp_branch,
    create_tmp_branch,
    create_tmp_commit,
    install_tmp_rejecting_hook,
    make_tmp_dirty,
    push_tmp_branch,
)

runner = CliRunner()


class TestPushIntegration:
    """Tests for push command against real repo."""

    def test_push_feature_branch(self, tmp_git_repo):
        """Verify push succeeds for a feature branch with commits."""
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "new feature")
        result = runner.invoke(app, ["push"])
        assert result.exit_code == 0
        assert "1 commit(s)" in result.output

    def test_push_already_up_to_date(self, tmp_git_repo):
        """Verify push succeeds silently when nothing to push."""
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "work")
        push_tmp_branch(tmp_git_repo)
        result = runner.invoke(app, ["push"])
        assert result.exit_code == 0

    def test_push_warns_dirty_tree(self, tmp_git_repo):
        """Verify push warns about dirty tree but still pushes."""
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "committed work")
        make_tmp_dirty(tmp_git_repo)
        result = runner.invoke(app, ["push"])
        assert result.exit_code == 0

    def test_push_to_default_branch_prompts(self, tmp_git_repo, mocker):
        """Verify push to main prompts for confirmation."""
        mock_confirm = mocker.patch(
            "gx.commands.push.Confirm.ask", autospec=True, return_value=False
        )
        create_tmp_commit(tmp_git_repo, "direct to main")
        result = runner.invoke(app, ["push"])
        assert result.exit_code == 0
        mock_confirm.assert_called_once()

    def test_push_no_verify_skips_pre_push_hook(self, tmp_git_repo):
        """Verify --no-verify pushes past a pre-push hook that would reject the push."""
        install_tmp_rejecting_hook(repo=tmp_git_repo, hook_name="pre-push")
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "new feature")

        blocked = runner.invoke(app, ["push"])
        assert blocked.exit_code == 1

        result = runner.invoke(app, ["push", "--no-verify"])
        assert result.exit_code == 0
        assert "1 commit(s)" in result.output

    def test_push_shows_why_pre_push_hook_failed(self, tmp_git_repo):
        """Verify a rejected push shows what the hook wrote to stdout and to stderr."""
        # Given a hook that explains itself on both streams, in color
        install_tmp_rejecting_hook(
            repo=tmp_git_repo,
            hook_name="pre-push",
            script="printf '\\033[31mLine is too long\\033[0m [E501]\\n'\necho 'permission denied' >&2",
        )
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "new feature")

        # When
        result = runner.invoke(app, ["push"])

        # Then the hook is named as the cause, not the remote or its credentials
        assert result.exit_code == 1
        assert "Line is too long [E501]" in result.output
        assert "permission denied" in result.output
        assert "--no-verify" in result.output
        assert "SSH key" not in result.output

    @pytest.mark.parametrize(
        ("verbosity_args", "is_shown"),
        [([], True), (["-vv"], False)],
        ids=["default", "streaming"],
    )
    def test_push_shows_hook_output_as_step_status(
        self, tmp_git_repo, mocker, verbosity_args, is_shown
    ):
        """Verify hook output becomes the step status, unless it already streams to the terminal."""
        # Given a pre-push hook that prints a line
        install_tmp_rejecting_hook(
            repo=tmp_git_repo, hook_name="pre-push", script="echo 'check yaml....Passed'"
        )
        create_tmp_branch(tmp_git_repo, "feat/test")
        create_tmp_commit(tmp_git_repo, "new feature")
        # Spied on because a status is drawn only in a terminal, which CliRunner is not
        status = mocker.spy(Step, "status")

        # When
        runner.invoke(app, ["push", *verbosity_args])

        # Then
        shown = [call.args[1] for call in status.call_args_list]
        assert ("check yaml....Passed" in shown) is is_shown

    def test_push_sends_current_branch_to_differently_named_upstream(self, tmp_git_repo):
        """Verify push publishes the current branch, not a local branch named like its upstream."""
        # Given a branch that tracks origin/feat/upstream-name, and a local branch of that name
        create_tmp_branch(tmp_git_repo, "feat/upstream-name")
        push_tmp_branch(tmp_git_repo)
        checkout_tmp_branch(tmp_git_repo, "main")
        create_tmp_branch(tmp_git_repo, "feat/local-name")
        git("branch", "--set-upstream-to=origin/feat/upstream-name")
        create_tmp_commit(tmp_git_repo, "work on local-name")
        local_tip = git("rev-parse", "HEAD").stdout

        # When
        result = runner.invoke(app, ["push"])

        # Then the current branch's commit lands on the upstream
        assert result.exit_code == 0
        remote_tip = git("ls-remote", "origin", "refs/heads/feat/upstream-name").stdout.split()[0]
        assert remote_tip == local_tip

    def test_push_to_default_branch_upstream_prompts(self, tmp_git_repo, mocker):
        """Verify a feature branch that tracks the default branch asks before pushing to it."""
        mock_confirm = mocker.patch(
            "gx.commands.push.Confirm.ask", autospec=True, return_value=False
        )
        create_tmp_branch(tmp_git_repo, "feat/tracks-main")
        git("branch", "--set-upstream-to=origin/main")
        create_tmp_commit(tmp_git_repo, "work")

        result = runner.invoke(app, ["push"])

        assert result.exit_code == 0
        mock_confirm.assert_called_once()
