import os
import socket
import sys
import types
from pathlib import Path

import pytest

from portfolio import cli
from portfolio.types import ConfigError, NoDataError, UnsafeDataRootError

REAL_MODULES = ("portfolio.paths", "portfolio.config", "portfolio.model")


@pytest.fixture(autouse=True)
def _restore_umask_and_block_network(monkeypatch):
    old = os.umask(0o077)
    os.umask(old)

    def boom(*a, **k):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    yield
    os.umask(old)


def _stub(monkeypatch, name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    monkeypatch.setitem(sys.modules, name, mod)


def test_demo_writes_private_file(tmp_path, capsys):
    out = tmp_path / "sub" / "demo.html"
    assert cli.main(["demo", "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    # the Trades and Transactions section adds exactly one inline script (filters and paging)
    assert "SAMPLE DATA" in text and text.count("<script>") == 1 and "<script src" not in text
    assert (out.stat().st_mode & 0o777) == 0o600
    assert str(out) in capsys.readouterr().out


def test_demo_is_deterministic_and_needs_no_data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DATA_ROOT", str(tmp_path / "does-not-exist"))
    a, b = tmp_path / "a.html", tmp_path / "b.html"
    assert cli.main(["--data-root", str(tmp_path / "nope"), "-v", "demo", "--out", str(a)]) == 0
    assert cli.main(["demo", "--out", str(b), "--data-root", str(tmp_path / "nope")]) == 0
    assert a.read_bytes() == b.read_bytes()
    assert not (tmp_path / "does-not-exist").exists() and not (tmp_path / "nope").exists()


def test_usage_errors_return_int():
    assert cli.main(["demo"]) == 2
    assert cli.main([]) == 2
    assert cli.main(["--help"]) == 0


def _stub_paths(monkeypatch, tmp_path, *, safe=True, model_exc=None, cfg_exc=None):
    paths = types.SimpleNamespace(root=tmp_path, reports=tmp_path / "reports", logs=tmp_path / "logs")
    seen = {}

    def resolve_paths(env=None, *, data_root=None, create=True):
        seen["data_root"] = data_root
        return paths

    def assert_safe(p):
        if not safe:
            raise UnsafeDataRootError("inside a git working tree")

    def load_config(p):
        if cfg_exc:
            raise cfg_exc
        return types.SimpleNamespace(general=types.SimpleNamespace(dashboard_filename="dashboard.html"))

    def build_model(cfg, p, *, now_ms):
        if model_exc:
            raise model_exc
        from portfolio.dashboard.sample import sample_model
        return sample_model("full")

    _stub(monkeypatch, "portfolio.paths", resolve_paths=resolve_paths, assert_safe_data_root=assert_safe)
    _stub(monkeypatch, "portfolio.config", load_config=load_config)
    _stub(monkeypatch, "portfolio.model", build_dashboard_model=build_model)
    _stub(monkeypatch, "portfolio.timeutil", now_ms=lambda: 1_796_552_100_000)
    return seen


def test_dashboard_no_data_exits_4(monkeypatch, tmp_path, capsys):
    _stub_paths(monkeypatch, tmp_path, model_exc=NoDataError("no coverage"))
    assert cli.main(["dashboard"]) == 4
    err = capsys.readouterr().err
    assert "no coverage" in err and "Traceback" not in err


def test_dashboard_writes_default_report(monkeypatch, tmp_path, capsys):
    seen = _stub_paths(monkeypatch, tmp_path)
    assert cli.main(["--data-root", str(tmp_path), "dashboard"]) == 0
    out = tmp_path / "reports" / "dashboard.html"
    assert out.exists() and (out.stat().st_mode & 0o777) == 0o600
    assert seen["data_root"] == tmp_path and str(out) in capsys.readouterr().out
    custom = tmp_path / "x.html"
    assert cli.main(["dashboard", "--out", str(custom)]) == 0 and custom.exists()


def test_unsafe_root_and_config_error_codes(monkeypatch, tmp_path, capsys):
    _stub_paths(monkeypatch, tmp_path, safe=False)
    assert cli.main(["dashboard"]) == 3
    assert "git working tree" in capsys.readouterr().err
    _stub_paths(monkeypatch, tmp_path, cfg_exc=ConfigError("bad config"))
    assert cli.main(["build"]) == 2
    assert "bad config" in capsys.readouterr().err


def test_verbose_prints_traceback(monkeypatch, tmp_path, capsys):
    _stub_paths(monkeypatch, tmp_path, cfg_exc=ConfigError("bad config"))
    assert cli.main(["-v", "build"]) == 2
    assert "Traceback" in capsys.readouterr().err


def test_real_data_root_inside_git_dir_exits_3(tmp_path):
    pytest.importorskip("portfolio.paths")
    pytest.importorskip("portfolio.config")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    root = repo / "data"
    root.mkdir()
    assert cli.main(["--data-root", str(root), "dashboard"]) == 3
