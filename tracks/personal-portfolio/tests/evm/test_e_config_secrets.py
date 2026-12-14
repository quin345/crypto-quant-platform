"""WP-E config section and key loading."""
from __future__ import annotations

import pytest
from evm_helpers import CANARY

from portfolio.config import parse_config
from portfolio.secrets import load_etherscan_key
from portfolio.types import ConfigError, Paths


def test_evm_defaults_disabled():
    cfg = parse_config("schema_version = 1\n")
    assert cfg.evm.enabled is False and cfg.evm.chains == () and cfg.evm.rate_per_sec == 5.0


def test_evm_chains_and_native_symbols():
    cfg = parse_config('schema_version = 1\n[evm]\nenabled = true\n[evm.chains]\nethereum = 1\n'
                       'bsc = 56\npolygon = 137\ncustomnet = 999\n[evm.native_symbols]\ncustomnet = "XYZ"\n')
    assert [(c.name, c.chain_id, c.native_symbol) for c in cfg.evm.chains] == [
        ("ethereum", 1, "ETH"), ("bsc", 56, "BNB"), ("polygon", 137, "POL"), ("customnet", 999, "XYZ")]


@pytest.mark.parametrize("body", ["[evm.chains]\nnochain = 987654\n", "[evm.chains]\nethereum = 0\n",
                                  "[evm]\nkey_env = \"lower\"\n", "[evm]\nbogus = 1\n",
                                  "[evm]\nrate_per_sec = 0\n"])
def test_evm_config_errors(body):
    with pytest.raises(ConfigError):
        parse_config("schema_version = 1\n" + body)


def _paths(tmp_path):
    return Paths(tmp_path, tmp_path / "config.toml", tmp_path / ".env", tmp_path / "raw",
                 tmp_path / "n", tmp_path / "s", tmp_path / "r", tmp_path / "l")


def test_key_from_env_then_env_file(tmp_path):
    p = _paths(tmp_path)
    assert load_etherscan_key(p, env={}) is None
    (tmp_path / ".env").write_text(f'ETHERSCAN_API_KEY="{CANARY}"\n')
    assert load_etherscan_key(p, env={}) == CANARY
    assert load_etherscan_key(p, env={"ETHERSCAN_API_KEY": "fromenv"}) == "fromenv"
    assert load_etherscan_key(p, "OTHER_VAR", env={}) is None
