import importlib.util
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest


def load_test_module(name: str):
    path = Path(__file__).resolve().parent.parent / name
    spec = importlib.util.spec_from_file_location("test_safety_target", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("returncode", [0, 1, 2, -1])
def test_startup_rejects_every_early_exit(returncode):
    module = load_test_module("test_startup.py")
    with pytest.raises(AssertionError):
        module.assert_startup_ready(returncode, module.READY)


def test_startup_requires_handshake_and_no_error():
    module = load_test_module("test_startup.py")
    for output in ("", "still running", module.READY + "\nTraceback (most recent call last)"):
        with pytest.raises(AssertionError):
            module.assert_startup_ready(None, output)
    module.assert_startup_ready(None, module.READY)


@pytest.mark.parametrize("opt_in", [False, True])
def test_live_api_requires_explicit_opt_in_even_with_inherited_key(monkeypatch, opt_in):
    module = load_test_module("conftest.py")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-inherited-key")
    marks: list[Any] = []
    item = SimpleNamespace(keywords={"live_api": True}, add_marker=marks.append)
    module.pytest_collection_modifyitems(SimpleNamespace(getoption=lambda _: opt_in), [item])
    assert bool(marks) is (not opt_in)
