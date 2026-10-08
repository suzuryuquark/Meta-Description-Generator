import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

READY = "MDG_STARTUP_READY"
ERROR_MARKERS = ("Traceback (most recent call last)", "Unhandled error", "Task exception")
pytestmark = pytest.mark.gui


def assert_startup_ready(returncode: int | None, output: str) -> None:
    """An early exit (even zero) is not a successfully initialized desktop window."""
    assert returncode is None, "アプリが初期化確認前に終了しました"
    assert READY in output, "UI初期化完了を確認できませんでした"
    assert not any(marker in output for marker in ERROR_MARKERS), "起動中に例外が発生しました"


def test_startup() -> None:
    app = Path(__file__).resolve().parent.parent / "main.py"
    environment = os.environ.copy()
    environment["MDG_STARTUP_PROBE"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    process = subprocess.Popen(
        [sys.executable, str(app)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    lines: queue.Queue[str] = queue.Queue()

    def collect() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line)

    reader = threading.Thread(target=collect, daemon=True)
    reader.start()
    output = ""
    try:
        deadline = time.monotonic() + 30
        ready_at = None
        while time.monotonic() < deadline:
            try:
                output += lines.get(timeout=0.1)
            except queue.Empty:
                pass
            if process.poll() is not None or any(marker in output for marker in ERROR_MARKERS):
                break
            if READY in output:
                ready_at = ready_at or time.monotonic()
                if time.monotonic() - ready_at >= 1:
                    break
        # Do not echo arbitrary startup output: it may contain local data or credentials.
        assert_startup_ready(process.poll(), output)
    finally:
        if process.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            else:
                process.terminate()
        process.wait(timeout=10)
        reader.join(timeout=2)
        if process.stdout is not None:
            process.stdout.close()
