from __future__ import annotations

import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from rich.console import Console

from leitwerk.metrics import format_duration


@dataclass
class StepHandle:
    """Allows callers to report the outcome and next action of a running step."""

    reporter: ProgressReporter
    label: str
    started_at: float
    _closed: bool = False

    def ok(self, status_line: str, *, usage: str = "", next_step: str = "") -> None:
        if self._closed:
            return
        self._closed = True
        elapsed = format_duration(time.monotonic() - self.started_at)
        usage_part = f", {usage}" if usage else ""
        self.reporter.emit(f"[OK]   {self.label} ({elapsed}{usage_part})")
        if status_line:
            self.reporter.emit(f"       Status: {status_line}")
        if next_step:
            self.reporter.emit(f"       Next:   {next_step}")

    def warn(self, status_line: str, *, usage: str = "", next_step: str = "") -> None:
        if self._closed:
            return
        self._closed = True
        elapsed = format_duration(time.monotonic() - self.started_at)
        usage_part = f", {usage}" if usage else ""
        self.reporter.emit(f"[WAIT] {self.label} ({elapsed}{usage_part})")
        if status_line:
            self.reporter.emit(f"       Status: {status_line}")
        if next_step:
            self.reporter.emit(f"       Next:   {next_step}")

    def fail(self, reason: str, *, next_step: str = "") -> None:
        if self._closed:
            return
        self._closed = True
        elapsed = format_duration(time.monotonic() - self.started_at)
        self.reporter.emit(f"[FAIL] {self.label} ({elapsed}): {reason}")
        if next_step:
            self.reporter.emit(f"       Next:   {next_step}")


class ProgressReporter:
    """User-oriented live terminal progress reporter writing strictly to stderr."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self._console = Console(stderr=True, highlight=False)
        self._is_tty = bool(enabled and sys.stderr.isatty())

    def emit(self, message: str) -> None:
        if not self.enabled:
            return
        print(message, file=sys.stderr, flush=True)

    def banner(
        self,
        title: str,
        *,
        goal: str,
        runtime: str = "",
        phase: str = "",
        model_profile: str = "",
    ) -> None:
        if not self.enabled:
            return
        rt_part = f" [runtime: {runtime}]" if runtime else ""
        phase_part = f" [phase: {phase}]" if phase else ""
        profile_part = f" [model-profile: {model_profile}]" if model_profile else ""
        self.emit(f"==> {title}{rt_part}{phase_part}{profile_part}")
        self.emit(f"    Goal: {goal}")

    def info(self, message: str) -> None:
        if not self.enabled:
            return
        self.emit(f"    ... {message}")

    def finish(self, outcome: str, *, summary: str, next_step: str) -> None:
        if not self.enabled:
            return
        self.emit(f"==> Done ({outcome}): {summary}")
        if next_step:
            self.emit(f"    Next: {next_step}")

    @contextmanager
    def step(
        self,
        label: str,
        *,
        goal: str,
    ) -> Iterator[StepHandle]:
        started = time.monotonic()
        handle = StepHandle(reporter=self, label=label, started_at=started)
        if not self.enabled:
            yield handle
            return

        if not self._is_tty:
            self.emit(f"[RUN]  {label} -- Goal: {goal}")
            yield handle
            return

        stop_event = threading.Event()
        base_text = f"{label} -- {goal}"
        with self._console.status(f"{base_text} (0s)", spinner="dots") as status:

            def _tick() -> None:
                while not stop_event.wait(1.0):
                    elapsed = format_duration(time.monotonic() - started)
                    status.update(f"{base_text} ({elapsed})")

            timer_thread = threading.Thread(target=_tick, daemon=True)
            timer_thread.start()
            try:
                yield handle
            finally:
                stop_event.set()
                timer_thread.join(timeout=0.2)
