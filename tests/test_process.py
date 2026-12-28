from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from latex2word import process
from latex2word.process import run_command


def test_captures_stdout_stderr_and_exit_code():
    code = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    result = run_command([sys.executable, "-c", code], timeout=30)
    assert (result.stdout.strip(), result.stderr.strip(), result.returncode) == ("out", "err", 3)
    assert result.ok is False and result.timed_out is False and result.error is None


def test_timeout_is_reported_not_raised():
    code = "import sys, time; print('partial', flush=True); time.sleep(30)"
    result = run_command([sys.executable, "-c", code], timeout=1.5)
    assert result.timed_out is True
    assert result.returncode is None
    assert result.ok is False


def test_timeout_also_stops_a_grandchild_that_holds_the_output_pipes():
    grandchild = "import time; time.sleep(60)"
    code = f"import subprocess, sys; print('partial', flush=True); subprocess.run([sys.executable, '-c', {grandchild!r}])"
    started = time.monotonic()
    result = run_command([sys.executable, "-c", code], timeout=3)
    assert result.timed_out is True and result.stdout.strip() == "partial"
    assert time.monotonic() - started < 25


def test_missing_executable_is_reported_not_raised(tmp_path: Path):
    result = run_command([str(tmp_path / "no-such-tool")], timeout=5)
    assert result.error is not None
    assert result.returncode is None and result.ok is False


def test_stdin_is_closed_so_filters_cannot_hang():
    code = "import sys; print(repr(sys.stdin.read()))"
    result = run_command([sys.executable, "-c", code], timeout=30)
    assert result.stdout.strip() == "''"


def test_arguments_are_passed_verbatim_without_a_shell():
    tricky = "a b & echo injected; $HOME"
    result = run_command([sys.executable, "-c", "import sys; print(sys.argv[1])", tricky], timeout=30)
    assert result.stdout.strip() == tricky


def test_subprocess_is_called_with_argv_list_and_no_shell(monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, Any] = {}

    class FakePopen:
        returncode = 0

        def __init__(self, args: Any, **kwargs: Any) -> None:
            seen["args"], seen["kwargs"] = args, kwargs

        def communicate(self, data: Any = None, timeout: Any = None) -> tuple[bytes, bytes]:
            seen["data"], seen["timeout"] = data, timeout
            return b"ok", b""

    monkeypatch.setattr(process.subprocess, "Popen", FakePopen)
    run_command(["tool", "--version"], timeout=5)
    assert seen["args"] == ["tool", "--version"]
    assert seen["kwargs"]["shell"] is False and seen["kwargs"]["stdin"] == subprocess.DEVNULL
    assert seen["kwargs"]["stdout"] == seen["kwargs"]["stderr"] == subprocess.PIPE
    assert seen["timeout"] == 5 and seen["data"] is None


@pytest.mark.parametrize(("args", "timeout"), [([], 5), (["x"], 0), (["x"], -1)])
def test_invalid_arguments_rejected(args: list[str], timeout: float):
    with pytest.raises(ValueError):
        run_command(args, timeout=timeout)
