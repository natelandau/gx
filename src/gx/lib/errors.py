"""Typed errors raised by the sync engine so callers decide how to report them."""

from __future__ import annotations

from typing import Literal


class SyncError(Exception):
    """Base class for a failed sync step, carrying git's stderr for the caller to show."""

    def __init__(self, message: str, *, stderr: str = "") -> None:
        """Store the message and git's stderr.

        Args:
            message: Description of the failure, including the failing value and expectation.
            stderr: Standard error output of the failed git command. Defaults to "".
        """
        super().__init__(message)
        self.stderr = stderr


class StashError(SyncError):
    """Local changes could not be stashed."""


class StashRestoreError(SyncError):
    """Stashed changes could not be restored; the entry stays in the stash."""


class SubmoduleUpdateError(SyncError):
    """Submodules could not be updated."""


class FetchError(SyncError):
    """A fetch from a remote failed."""


class FastForwardError(SyncError):
    """A fast-forward could not be applied."""


class ReconcileError(SyncError):
    """A rebase or merge did not finish, so callers can catch both outcomes at once."""


class ReconcileFailedError(ReconcileError):
    """A rebase or merge failed and left no operation in progress."""


class ReconcileStoppedError(ReconcileError):
    """A rebase or merge stopped before finishing and is still in progress."""

    def __init__(
        self,
        message: str,
        *,
        operation: Literal["rebase", "merge"],
        stopped_by_hook: bool,
        stderr: str = "",
    ) -> None:
        """Store why the operation stopped.

        Args:
            message: Description of the failure.
            operation: Which operation stopped.
            stopped_by_hook: Whether a git hook, not a conflict, stopped it.
            stderr: Standard error output of the failed git command. Defaults to "".
        """
        super().__init__(message, stderr=stderr)
        self.operation = operation
        self.stopped_by_hook = stopped_by_hook
