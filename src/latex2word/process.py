"""Run external commands safely.

Every command is an argument vector (never a shell string), runs with captured
stdout/stderr, a mandatory timeout, and no inherited stdin. Failures to start,
timeouts and non-zero exits are reported in the result rather than raised.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from latex2word.logging_utils import log_event

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandResult:
    """Outcome of one external command."""

    args: tuple[str, ...]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_s: float
    error: str | None = None

    @property
    def ok(self) -> bool:
        """True only for a command that started, finished in time, and exited 0."""
        return self.error is None and not self.timed_out and self.returncode == 0


def _as_text(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        data = data.decode("utf-8", errors="replace")
    return data.replace("\r\n", "\n")


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    """Stop the command and everything it started.

    A grandchild (Pandoc's ``rsvg-convert``, TeX's helpers) inherits the output pipes: were it left running, reading
    those pipes would block for as long as it lives, whatever the timeout.
    """
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)  # the command leads its own session, hence its own group
        except (ProcessLookupError, PermissionError):
            pass
    process.kill()


def _communicate(argv: list[str], data: bytes | None, timeout: float, kwargs: dict[str, Any]) -> tuple[int, bytes, bytes, bool]:
    """Exit code, stdout, stderr and whether the timeout expired; never waits much longer than ``timeout``."""
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=os.name != "nt", **kwargs)
    try:
        stdout, stderr = process.communicate(data, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        try:
            stdout, stderr = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # a detached descendant still holds the pipes: give its output up
            stdout, stderr = b"", b""
        return process.wait(), stdout, stderr, True
    except BaseException:
        _kill_tree(process)
        raise
    return process.returncode, stdout, stderr, False


def run_command(
    args: Sequence[str | Path],
    *,
    timeout: float,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
) -> CommandResult:
    """Run ``args`` without a shell and return a :class:`CommandResult`.

    ``timeout`` is mandatory (seconds, > 0). Without ``input_text`` the child's
    stdin is closed (``DEVNULL``) so that filter-style programs cannot hang
    waiting for input. When it expires, the command and all its descendants are stopped.

    The streams are exchanged as bytes (UTF-8, undecodable bytes replaced) so that no
    newline translation depends on the host: ``input_text`` reaches the child exactly as
    given, and CRLF in the output is reported as LF on every platform.
    """
    argv = tuple(str(arg) for arg in args)
    if not argv:
        raise ValueError("args must not be empty")
    if timeout <= 0:
        raise ValueError("timeout must be positive")

    kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": dict(env) if env is not None else None,
        "shell": False,
        "stdin": subprocess.DEVNULL if input_text is None else subprocess.PIPE,
    }
    data = None if input_text is None else input_text.encode("utf-8")

    started = time.monotonic()
    try:
        returncode, stdout, stderr, timed_out = _communicate(list(argv), data, timeout, kwargs)
    except OSError as exc:
        result = CommandResult(argv, None, "", "", False, time.monotonic() - started, error=str(exc))
    else:
        result = CommandResult(
            argv,
            None if timed_out else returncode,
            _as_text(stdout),
            _as_text(stderr),
            timed_out,
            time.monotonic() - started,
        )
    log_event(
        _log,
        logging.DEBUG,
        "command finished",
        argv=" ".join(argv),
        returncode=result.returncode,
        timed_out=result.timed_out,
        error=result.error,
        duration_s=f"{result.duration_s:.2f}",
    )
    return result
