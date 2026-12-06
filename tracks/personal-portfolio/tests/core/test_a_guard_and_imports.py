import ast
import socket
import urllib.request
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "portfolio"
WP_A = ["__init__", "paths", "config", "defaults", "secrets", "logutil", "timeutil", "mask",
        "raw_store", "tables", "pricing", "snapshot", "build", "model", "types",
        "metrics/__init__", "metrics/nav", "metrics/flows", "metrics/income", "metrics/idle",
        "metrics/quality", "metrics/warnings"]
FORBIDDEN = {"net", "binance", "onchain", "normalize", "collect", "dashboard", "cli", "__main__"}


def test_network_blocked_in_unit_tests():     # AC13
    with pytest.raises(RuntimeError, match="network disabled"):
        urllib.request.urlopen("http://example.invalid/")
    with pytest.raises(RuntimeError, match="network disabled"):
        socket.create_connection(("example.invalid", 80))


@pytest.mark.live
def test_live_marker_is_skipped_by_default():
    pytest.fail("live tests must not run without -m live and PORTFOLIO_LIVE=1")


@pytest.mark.parametrize("mod", WP_A)
def test_no_top_level_import_of_other_wp_packages(mod):
    tree = ast.parse((SRC / f"{mod}.py").read_text())
    for node in tree.body:                     # module level only (lazy imports are allowed)
        names = []
        if isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        for n in names:
            parts = n.split(".")
            if parts[0] == "portfolio" and len(parts) > 1:
                assert parts[1] not in FORBIDDEN, f"{mod}: top-level import of {n}"
            assert parts[0] not in {"requests", "httpx", "aiohttp"}


def test_no_clock_reads_outside_timeutil():
    for p in SRC.rglob("*.py"):
        if p.name in {"timeutil.py"} or "dashboard" in p.parts or p.name in {"cli.py", "collect.py"}:
            continue
        txt = p.read_text()
        if p.relative_to(SRC).parts[0] in {"binance", "onchain", "net", "normalize"}:
            continue
        assert "time.time(" not in txt and "datetime.now(" not in txt and "utcnow" not in txt, p.name
