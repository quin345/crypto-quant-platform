"""Autouse network guard and `live` marker handling (SPEC-002 section 5.2.1, AC13)."""
from __future__ import annotations

import os
import socket
import urllib.request

import pytest


def _blocked(*_a, **_k):
    raise RuntimeError("network disabled in unit tests")


@pytest.fixture(autouse=True)
def _no_network(request, monkeypatch):
    if request.node.get_closest_marker("live") is None:
        monkeypatch.setattr(urllib.request, "urlopen", _blocked)
        monkeypatch.setattr(socket, "create_connection", _blocked)
    yield


def pytest_collection_modifyitems(config, items):
    if os.environ.get("PORTFOLIO_LIVE") == "1":
        return
    skip = pytest.mark.skip(reason="live tests need PORTFOLIO_LIVE=1")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)
