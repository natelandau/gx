"""Report `gx update` progress and results in terminal, log, and quiet modes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from nclutils import pp
from rich.text import Text

from gx.lib.update import RepoOutcome

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence

    from gx.lib.update import RepoResult

STATUS_WIDTH = 10

# Summary label for updated repositories in a dry run
WOULD_UPDATE_LABEL = "would update"


def display_path(path: Path) -> str:
    """Shorten a path for display so users see `~` instead of their home folder.

    Args:
        path: The path to display.

    Returns:
        The path with the home folder replaced by `~`, or the path unchanged when outside home.
    """
    try:
        relative = path.relative_to(Path.home())
    except ValueError:
        return str(path)
    return "~" if relative == Path() else f"~/{relative.as_posix()}"


def format_log_line(timestamp: datetime, status: str, path: str, detail: str = "") -> str:
    """Format one log-mode line so grep and log tools see a stable, single-line record.

    Args:
        timestamp: When the line is written, in local time.
        status: The status word, such as `updated` or `summary`.
        path: The repository or folder shown, or the summary text.
        detail: Short explanation. Defaults to "", which leaves it out.

    Returns:
        str: `<time> <status padded> <path>  <detail>`, with no trailing spaces.
    """
    line = f"{timestamp.strftime('%Y-%m-%dT%H:%M:%S')} {status:<{STATUS_WIDTH}}  {path}"
    return f"{line}  {detail}" if detail else line


def _lowercase_lead(text: str) -> str:
    """Lowercase the first letter, keeping a leading acronym such as HEAD."""
    first_word = text.split(" ", 1)[0]
    if not text or (len(first_word) > 1 and first_word.isupper()):
        return text
    return text[0].lower() + text[1:]


def join_log_details(details: Sequence[str]) -> str:
    """Join a result's details into one phrase, so a log line reads as one lowercase record.

    Lowercases the first letter of each detail, except a leading acronym such as HEAD.

    Args:
        details: The details, in display order.

    Returns:
        str: The details joined with "; ".
    """
    return "; ".join(_lowercase_lead(detail) for detail in details)


class UpdateReporter:
    """Own every output decision of `gx update`, so the command holds no output rule."""

    def __init__(self, *, log_mode: bool, quiet: bool, dry_run: bool) -> None:
        """Choose the output mode.

        Args:
            log_mode: Print plain, timestamped lines instead of styled terminal output.
            quiet: Print only failed repositories and the summary, and only when one failed.
            dry_run: Word updated results and the summary as what would happen.
        """
        self.log_mode = log_mode
        self.quiet = quiet
        self.dry_run = dry_run

    def _log(self, status: str, path: str, detail: str = "") -> None:
        line = format_log_line(
            timestamp=datetime.now().astimezone(), status=status, path=path, detail=detail
        )
        pp.console().print(line, markup=False, highlight=False, emoji=False, soft_wrap=True)

    @contextmanager
    def fetch_step(self, count: int) -> Generator[None]:
        """Show a spinner while repositories fetch, in terminal mode only.

        Args:
            count: How many repositories are fetched.

        Yields:
            None: Control returns to the caller to run the fetch.
        """
        if self.log_mode or self.quiet:
            yield
            return
        noun = "repository" if count == 1 else "repositories"
        with pp.step(f"Fetch {count} {noun}"):
            yield

    def error(self, message: str) -> None:
        """Report an error that stops the run, in the same format as the rest of the output.

        Prints even in quiet mode, because the run exits 1.

        Args:
            message: What is wrong, such as an invalid --filter pattern.
        """
        if self.log_mode:
            self._log(status="error", path=message)
        else:
            pp.error(message)

    def warning(self, path: Path, message: str) -> None:
        """Report a folder that cannot be searched; quiet hides it so cron stays silent.

        Args:
            path: The folder.
            message: What is wrong, such as `does not exist`.
        """
        if self.quiet:
            return
        shown = display_path(path)
        if self.log_mode:
            self._log(status="warning", path=shown, detail=f"folder {message}")
        else:
            pp.warning(f"Folder {shown} {message}. Skipping.")

    def result(self, result: RepoResult) -> None:
        """Report what happened to one repository.

        Args:
            result: The repository's outcome and details.
        """
        failed = result.outcome is RepoOutcome.FAILED
        if self.quiet and not failed:
            return
        shown = display_path(result.repo)
        if self.log_mode:
            self._log(
                status=result.outcome.value, path=shown, detail=join_log_details(result.details)
            )
            return

        details = list(result.details)
        match result.outcome:
            case RepoOutcome.UPDATED if self.dry_run:
                pp.dryrun(shown, details=details)
            case RepoOutcome.UPDATED:
                pp.success(shown, details=details)
            case RepoOutcome.UP_TO_DATE:
                pp.info(f"{shown}  up to date", style="dim", marker="· ")
            case RepoOutcome.SKIPPED:
                pp.info(Text.assemble(("- ", "yellow"), f"{shown}  skipped"), details=details)
            case RepoOutcome.FAILED:
                pp.error(shown, details=details)

    def summary(self, results: Sequence[RepoResult]) -> None:
        """Report how many repositories ended in each outcome.

        Args:
            results: Every repository's result.
        """
        counts = dict.fromkeys(RepoOutcome, 0)
        for result in results:
            counts[result.outcome] += 1
        if self.quiet and not counts[RepoOutcome.FAILED]:
            return

        updated = WOULD_UPDATE_LABEL if self.dry_run else "updated"
        up_to_date = "up-to-date" if self.log_mode else "up to date"
        text = (
            f"{counts[RepoOutcome.UPDATED]} {updated}, "
            f"{counts[RepoOutcome.UP_TO_DATE]} {up_to_date}, "
            f"{counts[RepoOutcome.SKIPPED]} skipped, "
            f"{counts[RepoOutcome.FAILED]} failed"
        )
        if self.log_mode:
            self._log(status="summary", path=text)
        else:
            pp.console().print()
            pp.info(text)
