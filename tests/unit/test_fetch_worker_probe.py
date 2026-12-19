import subprocess
import sys
from pathlib import Path


def test_offline_worker_probe_through_real_entrypoint():
    result = subprocess.run(
        [sys.executable, "main.py", "--check-fetch-worker"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, "offline worker probe failed"
