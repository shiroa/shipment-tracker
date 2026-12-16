from __future__ import annotations

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--live", action="store_true", help="运行需要真实网站或浏览器的测试")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--live"):
        return
    skip_live = pytest.mark.skip(reason="在线测试默认跳过；显式加 --live 运行")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)
