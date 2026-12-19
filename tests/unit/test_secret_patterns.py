import os
from pathlib import Path

import pytest

from scripts.check_secret_patterns import _code_contains_secret, find_secret_candidates, main


def test_secret_scan_detects_google_key_shape_without_printing_value(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    secret = "AI" + "za" + "A" * 35
    candidate = tmp_path / "settings.txt"
    candidate.write_text(f"key={secret}", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["check_secret_patterns.py", str(tmp_path)])

    assert main() == 1

    output = capsys.readouterr().out
    assert "settings.txt" in output
    assert secret not in output


def test_secret_scan_skips_build_directories_and_accepts_normal_source(tmp_path: Path) -> None:
    safe = tmp_path / "app.py"
    safe.write_text("API_KEY = 'dummy-api-key'", encoding="utf-8")
    excluded = tmp_path / "dist"
    excluded.mkdir()
    (excluded / "artifact.exe").write_bytes(b"AI" + b"za" + b"B" * 35)

    assert find_secret_candidates([tmp_path]) == []


def test_secret_scan_matches_pattern_across_read_chunks(tmp_path: Path) -> None:
    candidate = tmp_path / "large.bin"
    candidate.write_bytes(b"x" * (1024 * 1024 - 2) + b"AI" + b"za" + b"C" * 35)

    assert find_secret_candidates([candidate]) == [candidate]


def test_secret_scan_fails_closed_when_file_cannot_be_read(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    candidate = tmp_path / "unreadable.bin"
    candidate.write_bytes(b"safe")
    original_open = Path.open

    def fail_candidate_open(path, *args, **kwargs):
        if path == candidate:
            raise OSError(13, "access denied", str(path))
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_candidate_open)
    monkeypatch.setattr("sys.argv", ["check_secret_patterns.py", str(candidate)])

    assert main() == 2
    assert "unreadable.bin" in capsys.readouterr().out


def test_secret_scan_rejects_nonexistent_input(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        find_secret_candidates([tmp_path / "missing"])


def test_secret_scan_propagates_directory_enumeration_failure(tmp_path: Path, monkeypatch) -> None:
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    original_scandir = os.scandir

    def fail_blocked_directory(path):
        if Path(path) == blocked:
            raise OSError(13, "access denied", str(path))
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", fail_blocked_directory)

    with pytest.raises(OSError):
        find_secret_candidates([tmp_path])


def test_secret_scan_detects_key_in_compiled_code_object() -> None:
    secret = "AI" + "za" + "D" * 35
    code = compile(f"API_KEY = {secret!r}", "packaged_module.py", "exec")

    assert _code_contains_secret(code)
