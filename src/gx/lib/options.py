"""Shared Typer options and arguments for gx commands."""

import typer

VERBOSE_OPTION: int = typer.Option(
    0,
    "--verbose",
    "-v",
    count=True,
    help="Increase verbosity (-v debug, -vv trace).",
)

DRY_RUN_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--dry-run",
    "-n",
    help="Show what would be done without making changes. Fetches from the remote first so the preview is current.",
)

REBASE_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--rebase",
    help="Reconcile by rebasing (linear history). Skips the prompt.",
)

MERGE_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--merge",
    help="Reconcile by creating a merge commit. Skips the prompt.",
)

FF_ONLY_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--ff-only",
    help="Only fast-forward; fail if the branch has diverged.",
)

NO_VERIFY_RECONCILE_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--no-verify",
    help="Skip the pre-rebase, pre-merge-commit, and commit-msg hooks when reconciling a diverged branch.",
)

NO_VERIFY_PUSH_OPTION: bool = typer.Option(
    False,  # noqa: FBT003
    "--no-verify",
    help="Skip the pre-push hook.",
)
