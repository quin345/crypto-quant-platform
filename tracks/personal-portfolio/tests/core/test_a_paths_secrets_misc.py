import logging
import os
import stat

import pytest
from a_helpers import ADDR, TXH, make_paths

from portfolio import timeutil
from portfolio.logutil import RedactingFilter, setup_logging
from portfolio.mask import mask_address, mask_hex, mask_text
from portfolio.paths import assert_safe_data_root, resolve_paths
from portfolio.secrets import load_binance_credentials
from portfolio.types import UnsafeDataRootError


# ---------------------------------------------------------------- paths
def test_resolve_paths_precedence_and_creation(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    p = resolve_paths({"PORTFOLIO_DATA_ROOT": str(a)}, data_root=b)
    assert p.root == b.resolve() and b.is_dir()
    p2 = resolve_paths({"PORTFOLIO_DATA_ROOT": str(a)})
    assert p2.root == a.resolve()
    for d in (p2.raw, p2.normalized, p2.snapshots, p2.reports, p2.logs):
        assert d.is_dir() and stat.S_IMODE(d.stat().st_mode) == 0o700
    assert p2.config_file == a.resolve() / "config.toml" and p2.env_file == a.resolve() / ".env"


def test_resolve_paths_default_home_and_no_create(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    p = resolve_paths({}, create=False)
    assert p.root == (tmp_path / "portfolio-data").resolve()
    assert not p.root.exists()


def test_assert_safe_data_root(tmp_path):
    clean = resolve_paths(data_root=tmp_path / "clean")
    assert_safe_data_root(clean)                                 # passes
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(UnsafeDataRootError):
        assert_safe_data_root(resolve_paths(data_root=repo))     # root has .git
    with pytest.raises(UnsafeDataRootError):
        assert_safe_data_root(resolve_paths(data_root=repo / "sub" / "data"))  # ancestor has .git
    wt = tmp_path / "worktree"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: /elsewhere")               # .git as a file (worktree)
    with pytest.raises(UnsafeDataRootError):
        assert_safe_data_root(resolve_paths(data_root=wt / "d"))


def test_assert_safe_data_root_not_a_directory(tmp_path):
    p = resolve_paths(data_root=tmp_path / "x", create=False)
    with pytest.raises(UnsafeDataRootError):
        assert_safe_data_root(p)


# ---------------------------------------------------------------- secrets
def test_env_beats_dotenv_and_repr_hides(tmp_path):
    p = make_paths(tmp_path)
    p.env_file.write_text("BINANCE_API_KEY=filekey\nBINANCE_API_SECRET=filesecret\n")
    os.chmod(p.env_file, 0o600)
    c = load_binance_credentials(p, {"BINANCE_API_KEY": "envkey", "BINANCE_API_SECRET": "envsecret"})
    assert (c.api_key, c.api_secret) == ("envkey", "envsecret")
    assert "envkey" not in repr(c) and "envsecret" not in repr(c) and "envkey" not in str(c)
    c2 = load_binance_credentials(p, {})
    assert (c2.api_key, c2.api_secret) == ("filekey", "filesecret")


def test_only_one_present_returns_none(tmp_path, caplog):
    caplog.set_level("WARNING")
    p = make_paths(tmp_path)
    assert load_binance_credentials(p, {"BINANCE_API_KEY": "k"}) is None
    p.env_file.write_text("BINANCE_API_KEY=onlykey\n")
    os.chmod(p.env_file, 0o600)
    assert load_binance_credentials(p, {}) is None
    assert "onlykey" not in caplog.text
    assert load_binance_credentials(p, {"BINANCE_API_SECRET": "s"}) is None


def test_dotenv_syntax(tmp_path):
    p = make_paths(tmp_path)
    p.env_file.write_text('# comment\n\nexport BINANCE_API_KEY="quoted key"\n'
                          "BINANCE_API_SECRET='sec#ret'   \nOTHER=1\n")
    os.chmod(p.env_file, 0o600)
    c = load_binance_credentials(p, {})
    assert (c.api_key, c.api_secret) == ("quoted key", "sec#ret")


def test_loose_permissions_warn_not_fail(tmp_path, caplog):
    caplog.set_level("WARNING")
    p = make_paths(tmp_path)
    p.env_file.write_text("BINANCE_API_KEY=k1\nBINANCE_API_SECRET=s1\n")
    os.chmod(p.env_file, 0o644)
    assert load_binance_credentials(p, {}) is not None
    assert "chmod 600" in caplog.text and "k1" not in caplog.text and "s1" not in caplog.text


def test_no_credentials(tmp_path):
    assert load_binance_credentials(make_paths(tmp_path), {}) is None


# ---------------------------------------------------------------- mask / time
def test_mask():
    assert mask_address("0x66cf1234567890abcdef1234567890abcdef2e76") == "0x66cf…2e76"
    assert mask_address("short") == "short"
    assert mask_hex(TXH) == TXH[:6] + "…" + TXH[-4:]
    assert ADDR not in mask_text(f"a {ADDR} b {TXH}") and TXH not in mask_text(TXH)
    assert mask_text("no hex here 0x12") == "no hex here 0x12"


def test_timeutil():
    t = 1_764_547_200_123   # 2025-12-01T00:00:00.123Z
    assert timeutil.month_key(t) == "2025-12"
    assert timeutil.day_start_ms(t) == 1_764_547_200_000
    rid = timeutil.new_run_id(t, set())
    assert rid == "20251201T000000Z"
    assert timeutil.new_run_id(t, {rid}) == rid + "-2"
    assert timeutil.new_run_id(t, {rid, rid + "-2"}) == rid + "-3"
    assert timeutil.run_id_to_ms(rid) == 1_764_547_200_000
    assert timeutil.run_id_to_ms(rid + "-2") == 1_764_547_200_000
    with pytest.raises(ValueError):
        timeutil.run_id_to_ms("garbage")
    assert timeutil.month_key(1_767_225_599_999) == "2025-12" and timeutil.month_key(1_767_225_600_000) == "2026-01"
    assert timeutil.now_ms() > 1_700_000_000_000


# ---------------------------------------------------------------- logging
def test_redaction_filter():
    f = RedactingFilter(["SECRETVALUE", "KEY123"])
    s = f.redact(f"x SECRETVALUE y KEY123 /a?b=1&signature=ABCDEF0123 addr {ADDR} tx {TXH}")
    assert "SECRETVALUE" not in s and "KEY123" not in s and "ABCDEF0123" not in s
    assert ADDR not in s and TXH not in s
    assert mask_address(ADDR) in s and mask_hex(TXH) in s


def test_setup_logging_redacts_file_and_stderr(tmp_path, capsys):
    p = make_paths(tmp_path)
    setup_logging(p, "RID1", ["topsecret"])
    try:
        logging.getLogger("portfolio.test").info("hello %s and %s", "topsecret", ADDR)
        try:
            raise ValueError("boom topsecret")
        except ValueError:
            logging.getLogger("portfolio.test").exception("failed")
        for h in logging.getLogger("portfolio").handlers:
            h.flush()
        text = (p.logs / "run-RID1.log").read_text()
        assert "hello" in text and "topsecret" not in text and ADDR not in text
        assert "boom" in text
        assert stat.S_IMODE((p.logs / "run-RID1.log").stat().st_mode) == 0o600
        err = capsys.readouterr().err
        assert "topsecret" not in err and ADDR not in err
    finally:
        for h in list(logging.getLogger("portfolio").handlers):
            logging.getLogger("portfolio").removeHandler(h)
            h.close()
