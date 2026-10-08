"""Real desktop close-event dispatch and normal Python process termination."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_shutdown import MAX_IDLE_SHUTDOWN_SECONDS


@pytest.mark.gui
def test_window_close_is_intercepted_and_process_exits_cleanly():
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from scripts.check_shutdown import check_shutdown; "
            "result = check_shutdown(); print('MDG_SHUTDOWN_COMPLETE', flush=True); "
            "raise SystemExit(result)",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    )
    try:
        output, _ = process.communicate(timeout=35)
        assert process.returncode == 0, "shutdown process failed"
        assert b"MDG_SHUTDOWN_COMPLETE" in output, "shutdown bypassed normal Python return"
        match = re.search(rb"MDG_IDLE_SHUTDOWN_MS=(\d+)", output)
        assert match is not None, "shutdown duration was not reported"
        assert int(match.group(1)) <= MAX_IDLE_SHUTDOWN_SECONDS * 1000
    finally:
        if process.poll() is None:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True,
                    timeout=10,
                )
            else:
                process.terminate()
        process.wait(timeout=10)
        if process.stdout is not None:
            process.stdout.close()
