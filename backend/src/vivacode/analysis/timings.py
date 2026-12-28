"""Per-step timings for one repository import (M3, PBI-14)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal

ImportStep = Literal["clone_inspect", "blame", "extract", "complexity", "history", "save"]


@dataclass(slots=True)
class ImportTimings:
    """Seconds spent in each import step, kept up to date so a failed import can log them too.

    A value stays `None`, and a step stays out of `seconds`, until the import reaches it.
    """

    started: float = field(default_factory=time.perf_counter)
    seconds: dict[ImportStep, float] = field(default_factory=dict)
    failed_step: ImportStep | None = None
    file_count: int | None = None
    total_lines: int | None = None
    history_skipped: bool | None = None
    late_commits_skipped: bool | None = None

    @contextmanager
    def measure(self, step: ImportStep) -> Iterator[None]:
        """Add the time spent inside the block to `step`, also when the block raises."""
        step_started = time.perf_counter()
        try:
            yield
        except Exception:
            self.failed_step = step
            raise
        finally:
            elapsed = time.perf_counter() - step_started
            self.seconds[step] = self.seconds.get(step, 0.0) + elapsed

    def total_seconds(self) -> float:
        """Return the seconds since the import started."""
        return time.perf_counter() - self.started
