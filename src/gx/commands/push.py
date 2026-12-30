"""Push subcommand for gx."""

from __future__ import annotations

from typing import TYPE_CHECKING

import typer
from nclutils import pp
from nclutils.git import current_branch, tracking_branch
from rich.prompt import Confirm
from rich.text import Text

from gx.lib.branch import default_branch
from gx.lib.config import config
from gx.lib.display import commit_text
from gx.lib.git import check_git_repo, get_dry_run, git, set_dry_run
from gx.lib.nclutils_logging import set_verbosity
from gx.lib.options import DRY_RUN_OPTION, NO_VERIFY_PUSH_OPTION, VERBOSE_OPTION

if TYPE_CHECKING:
    from nclutils.sh import CompletedCommand

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}

# Starts the summary line git prints for a ref the push did not update
_REJECTED_REF_MARKER = "! ["

app = typer.Typer(rich_markup_mode="rich", context_settings=CONTEXT_SETTINGS)


def _count_dirty_files() -> tuple[int, int]:
    """Count modified/staged and untracked files in the working tree.

    Returns:
        (modified, untracked) counts from `git status --porcelain`.
    """
    result = git("status", "--porcelain")
    if not result.ok or not result.stdout:
        return (0, 0)

    modified = 0
    untracked = 0
    for line in result.stdout.splitlines():
        if line.startswith("??"):
            untracked += 1
        else:
            modified += 1

    return (modified, untracked)


def _resolve_push_target(branch: str) -> tuple[str, str]:
    """Determine the remote and branch to push to.

    Use the configured tracking branch if available, otherwise fall back to
    origin and the given branch name. The --set-upstream flag on the push
    command will establish tracking on first push. A branch that tracks a
    local branch (remote `.`) has nowhere to publish, so it is treated as
    having no upstream.

    Args:
        branch: The current local branch name (already validated as non-None).
    """
    tracking = tracking_branch()
    if tracking is not None and tracking[0] != ".":
        return tracking

    return (config.remote_name, branch)


def _confirm_default_push(default: str) -> bool:
    """Ask before pushing to the default branch, so a stray push to main needs a yes.

    Args:
        default: The repository's default branch.

    Returns:
        bool: True when the user confirms. False when they decline or stdin is closed,
            as in a non-interactive run.
    """
    try:
        return Confirm.ask(f"You're about to push directly to {default}. Continue?")
    except EOFError:
        pp.warning(f"No confirmation could be read to push to {default}. Pass --force to skip it.")
        return False


def _warn_dirty_tree() -> None:
    """Print a warning about uncommitted changes that won't be pushed."""
    modified, untracked = _count_dirty_files()

    if modified == 0 and untracked == 0:
        return

    parts: list[str] = []
    if modified > 0:
        parts.append(f"{modified} modified file{'s' if modified != 1 else ''}")
    if untracked > 0:
        parts.append(f"{untracked} untracked file{'s' if untracked != 1 else ''}")

    pp.warning(f"{' and '.join(parts)} won't be included in this push.")


def _push_error_details(result: CompletedCommand) -> list[str]:
    """Reduce a failed push's output to the lines that explain the failure.

    Drops blank ``remote:`` padding and the ``To <url>`` line, and strips the
    ``remote:`` prefix so server messages read as plain text.

    Args:
        result: The failed ``git push`` result.
    """
    details: list[str] = []
    # A pre-push hook writes to git's stdout. A rejected ref means the hook passed, so its
    # output would only bury the remote's reason.
    if _REJECTED_REF_MARKER not in result.stderr:
        # Hooks can force color, and raw escape codes would break the detail layout
        plain_lines = (Text.from_ansi(line).plain for line in result.stdout.splitlines())
        details.extend(line.rstrip() for line in plain_lines if line.strip())
    for raw in result.stderr.splitlines():
        line = raw.strip()
        if line.startswith("remote:"):
            line = line.removeprefix("remote:").strip()
        elif line.startswith("To "):
            continue
        if not line:
            continue
        details.append(line)
    return details


def _is_stopped_by_hook(stderr: str) -> bool:
    """Return True if a local pre-push hook, not git or the remote, stopped the push.

    Git never names the hook. It prints only its closing "failed to push" line, without the
    rejected ref, fatal error, or unknown refspec that accompanies every other failure.

    Args:
        stderr: The stderr captured from ``git push``.
    """
    other_causes = (_REJECTED_REF_MARKER, "fatal:", "error: src refspec")
    return "error: failed to push some refs" in stderr and not any(
        cause in stderr for cause in other_causes
    )


def _push_failure_hint(
    result: CompletedCommand, *, branch: str, remote_branch: str, default: str, force: bool
) -> tuple[str, str | None]:
    """Classify a failed push and return a headline and an optional next step.

    Args:
        result: The failed ``git push`` result.
        branch: The local branch being pushed.
        remote_branch: The branch being pushed to on the remote.
        default: The repository's default branch.
        force: Whether the push used --force-with-lease.
    """
    # Checked first, because a hook's own message can contain any of the phrases matched below
    if _is_stopped_by_hook(result.stderr):
        return (
            "The pre-push hook stopped the push.",
            "Fix what the hook reported, then push again. To skip the hook, use `gx push --no-verify`.",
        )

    stderr = result.stderr.lower()

    # GH006 is GitHub's protected-branch rejection, GH013 its repository-ruleset rejection
    if any(s in stderr for s in ("gh006", "gh013", "protected branch", "rule violation")):
        hint = (
            "Move your commits to a feature branch with `gx feat --local`, then push it and open a pull request."
            if branch == default
            else "Push to a different branch and open a pull request instead."
        )
        return (f"The remote does not allow pushing to {remote_branch}.", hint)

    if "stale info" in stderr:
        return (
            "The remote branch changed since your last fetch, so --force-with-lease refused to overwrite it.",
            "Run `git fetch` and review the remote commits before force pushing again.",
        )

    if "fetch first" in stderr or "non-fast-forward" in stderr:
        hint = "Run `gx pull` to integrate them, then push again."
        if not force:
            hint += " Use `gx push --force` only if you intend to overwrite them."
        return ("The remote has commits that are not in your local branch.", hint)

    if any(
        s in stderr
        for s in ("permission denied", "denied to", "could not read from remote repository")
    ):
        return (
            "Could not authenticate with the remote, or you lack write access.",
            "Check your SSH key or credentials and your access to the repository.",
        )

    return ("Push failed.", None)


def _report_push_failure(
    result: CompletedCommand, *, branch: str, remote_branch: str, default: str, force: bool
) -> None:
    """Print a classified push error with git's own explanation beneath it.

    Args:
        result: The failed ``git push`` result.
        branch: The local branch being pushed.
        remote_branch: The branch being pushed to on the remote.
        default: The repository's default branch.
        force: Whether the push used --force-with-lease.
    """
    headline, hint = _push_failure_hint(
        result, branch=branch, remote_branch=remote_branch, default=default, force=force
    )
    details = _push_error_details(result) or [f"Command failed: {result.command_line}"]
    if hint:
        details.append(hint)
    pp.error(headline, details=details)


def _print_summary(
    remote_ref_before: str | None, remote: str, remote_branch: str, default: str
) -> None:
    """Print a summary of commits that were pushed (or would be pushed in dry-run).

    Args:
        remote_ref_before: SHA of remote tracking ref before push, or None for first push.
        remote: The remote name.
        remote_branch: The remote branch name.
        default: The default branch name, used as fallback range for first pushes.
    """
    if remote_ref_before is not None:
        log_range = f"{remote_ref_before}..HEAD"
    else:
        log_range = f"{default}..HEAD"

    log_result = git("log", "--oneline", log_range)
    if not log_result.ok or not log_result.stdout:
        return

    commits = log_result.stdout.splitlines()
    verb = "Would push" if get_dry_run() else "Push"
    pp.success(
        f"{verb} {len(commits)} commit(s) to {remote}/{remote_branch}",
        details=[commit_text(c) for c in commits],
    )


FORCE_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--force",
    "-f",
    help="Force push using --force-with-lease (safer than --force). Skips the default-branch confirmation prompt.",
)

TAGS_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--tags",
    "-t",
    help="Include all local tags in the push.",
)


@app.callback(invoke_without_command=True)
def push(
    ctx: typer.Context,  # noqa: ARG001
    verbose: int = VERBOSE_OPTION,
    dry_run: bool = DRY_RUN_OPTION,  # noqa: FBT001
    force: bool = FORCE_OPTION,  # noqa: FBT001
    tags: bool = TAGS_OPTION,  # noqa: FBT001
    no_verify: bool = NO_VERIFY_PUSH_OPTION,  # noqa: FBT001
) -> None:
    """Push commits to the remote tracking branch.

    Pushes the current branch to its configured upstream, or to origin/<branch> if no upstream is set. Automatically sets up tracking on first push.

    [bold]Safety guards:[/bold]

    - Warns about uncommitted or untracked files that won't be included
    - Asks for confirmation before pushing directly to the default branch (main/master)
    - Uses --force-with-lease instead of --force to prevent overwriting others' work

    [bold]Examples:[/bold]

      gx push              Push current branch
      gx push -f           Force push with lease
      gx push -t           Push commits and all tags
      gx push --no-verify  Push without running the pre-push hook
      gx push -n           Preview what would be pushed
    """
    if verbose:
        set_verbosity(verbose)
    if dry_run:
        set_dry_run(enabled=True)
    check_git_repo()

    branch = current_branch()
    if branch is None:
        pp.error("Cannot push in detached HEAD state.")
        raise typer.Exit(1)

    _warn_dirty_tree()

    default = default_branch()
    remote, remote_branch = _resolve_push_target(branch)

    if not force and default in {branch, remote_branch} and not _confirm_default_push(default):
        pp.info("Cancelled push")
        raise typer.Exit(0)

    remote_ref_result = git("rev-parse", f"{remote}/{remote_branch}")
    remote_ref_before = remote_ref_result.stdout if remote_ref_result.ok else None

    # A bare `remote_branch` refspec pushes the local branch of that name, not the current one
    refspec = branch if branch == remote_branch else f"{branch}:{remote_branch}"
    push_args = ["push", "--set-upstream", remote, refspec]
    if force:
        push_args.append("--force-with-lease")
    if tags:
        push_args.append("--tags")
    if no_verify:
        push_args.append("--no-verify")

    with pp.step(f"Push to {remote}/{remote_branch}") as s:
        result = git(*push_args, on_line=lambda line: s.status(line.text))
        if not result.ok:
            s.fail(f"Push to {remote}/{remote_branch} failed")

    if not result.ok:
        _report_push_failure(
            result, branch=branch, remote_branch=remote_branch, default=default, force=force
        )
        raise typer.Exit(1)

    _print_summary(remote_ref_before, remote, remote_branch, default)
