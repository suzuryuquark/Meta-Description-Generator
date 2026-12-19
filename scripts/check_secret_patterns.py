"""Fail a release check when likely committed secrets are present."""

from __future__ import annotations

import argparse
import os
import re
import types
from collections.abc import Iterable, Iterator
from pathlib import Path

EXCLUDED_DIRECTORY_NAMES = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    ".venv-build",
    "__pycache__",
    "build",
    "dist",
    "venv",
}
PATTERNS = (
    re.compile(b"AI" + b"za" + rb"[0-9A-Za-z_-]{30,64}"),
    re.compile(b"AK" + b"IA" + rb"[0-9A-Z]{16}"),
    re.compile(b"-----BEGIN " + b"PRIVATE KEY-----"),
)
CHUNK_SIZE = 1024 * 1024
OVERLAP_SIZE = 256
TEXT_RESOURCE_SUFFIXES = {
    ".cfg",
    ".csv",
    ".env",
    ".ini",
    ".json",
    ".md",
    ".toml",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}


def _walk_files(directory: Path) -> Iterator[Path]:
    with os.scandir(directory) as entries:
        for entry in entries:
            candidate = Path(entry.path)
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in EXCLUDED_DIRECTORY_NAMES:
                    yield from _walk_files(candidate)
                continue
            if entry.is_file(follow_symlinks=False):
                yield candidate


def iter_files(paths: Iterable[Path]) -> Iterator[Path]:
    for path in paths:
        if path.is_symlink():
            continue
        if path.is_file():
            yield path
            continue
        if path.is_dir():
            yield from _walk_files(path)
            continue
        raise FileNotFoundError(path)


def _bytes_contain_secret(data: bytes) -> bool:
    return any(pattern.search(data) for pattern in PATTERNS)


def _code_contains_secret(code: types.CodeType) -> bool:
    for value in code.co_consts:
        if isinstance(value, types.CodeType):
            if _code_contains_secret(value):
                return True
        elif isinstance(value, str):
            if _bytes_contain_secret(value.encode("utf-8", errors="ignore")):
                return True
        elif isinstance(value, bytes) and _bytes_contain_secret(value):
            return True
    return False


def contains_secret_pattern(path: Path) -> bool:
    tail = b""
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            searchable = tail + chunk
            if _bytes_contain_secret(searchable):
                return True
            tail = searchable[-OVERLAP_SIZE:]
    return False


def contains_pyinstaller_secret(path: Path) -> bool:
    try:
        from PyInstaller.archive.readers import CArchiveReader
    except ImportError as exc:
        raise RuntimeError("PyInstaller is required to inspect the packaged archive") from exc

    archive = CArchiveReader(str(path))
    for name, entry in archive.toc.items():
        typecode = entry[-1]
        if typecode == "z":
            embedded = archive.open_embedded_archive(name)
            for module_name in embedded.toc:
                value = embedded.extract(module_name)
                if isinstance(value, types.CodeType) and _code_contains_secret(value):
                    return True
                if isinstance(value, bytes) and _bytes_contain_secret(value):
                    return True
            continue
        if typecode not in {"m", "s"} and Path(name).suffix.lower() not in TEXT_RESOURCE_SUFFIXES:
            continue
        value = archive.extract(name)
        if isinstance(value, bytes) and _bytes_contain_secret(value):
            return True
    return False


def find_secret_candidates(
    paths: Iterable[Path], *, inspect_pyinstaller_archives: bool = False
) -> list[Path]:
    matches = []
    for path in iter_files(paths):
        if inspect_pyinstaller_archives and path.suffix.lower() == ".exe":
            matched = contains_pyinstaller_secret(path)
        else:
            matched = contains_secret_pattern(path)
        if matched:
            matches.append(path)
    return matches


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument(
        "--pyinstaller-archive",
        action="store_true",
        help="also inspect decompressed PyInstaller archive entries",
    )
    args = parser.parse_args()
    try:
        matches = find_secret_candidates(
            args.paths, inspect_pyinstaller_archives=args.pyinstaller_archive
        )
    except (OSError, RuntimeError) as exc:
        # A release scan must fail closed. Report only the affected path, never
        # file contents or a candidate secret.
        filename = getattr(exc, "filename", None)
        print(f"Secret-pattern scan could not complete: {filename or type(exc).__name__}")
        return 2
    if matches:
        # Report filenames only. Never echo a candidate secret or its line.
        print("Potential secret patterns found in:")
        for path in matches:
            print(f"- {path}")
        return 1
    print("Potential secret patterns found: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
