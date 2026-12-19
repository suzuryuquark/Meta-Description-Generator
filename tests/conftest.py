import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-live-api",
        action="store_true",
        default=False,
        help="Explicitly permit live Gemini API tests (requires GEMINI_API_KEY).",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--run-live-api"):
        return
    skip = pytest.mark.skip(reason="実APIテストには明示的な --run-live-api が必要です")
    for item in items:
        if "live_api" in item.keywords:
            item.add_marker(skip)
