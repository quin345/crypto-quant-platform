from pathlib import Path

import re

import pytest
from a_helpers import make_cfg

from portfolio.config import load_config, parse_config
from portfolio.types import ConfigError, Paths, TokenKind

EXAMPLE = Path(__file__).resolve().parents[2] / "config.example.toml"


def test_example_parses_and_merges_defaults():
    cfg = parse_config(EXAMPLE.read_text())
    assert cfg.general.dust_usd == 1.0
    assert "base" not in cfg.networks                       # enabled = false
    bsc = cfg.networks["bsc"]
    assert len(bsc.tokens) == 5                              # 4 defaults + 1 user
    assert {t.kind for t in bsc.tokens} == {TokenKind.TOKEN, TokenKind.UNKNOWN}
    user = [t for t in bsc.tokens if t.kind == TokenKind.UNKNOWN][0]
    assert user.price_symbol is None and user.address.endswith("02")
    rh = cfg.networks["robinhood"]
    assert rh.discovery_blocks == 200000 and rh.logs_max_block_range == 30000
    assert rh.min_interval_ms == 500
    assert [l.factory for l in rh.lp_managers] == [None]
    assert len(cfg.wallets) == 1 and cfg.wallets[0].networks == (
        "ethereum", "bsc", "arbitrum", "robinhood")
    assert cfg.binance.window_days["futures_income"] == 7
    assert cfg.pricing.usdt_usd_symbols == ("USDTUSD",)


def test_example_file_identical_to_spec_block():
    spec = (Path(__file__).resolve().parents[4] / "architecture/specs/SPEC-002-Portfolio-Dashboard.md")
    if not spec.exists():
        pytest.skip("spec not available")
    text = spec.read_text().split("### 5.7.4")[1].split("```toml\n")[1].split("```")[0]
    # SPEC-003 packages append their own delimited sections to the example file.
    example = re.sub(r"\n# ---- BEGIN SPEC-003 WP-\w.*?# ---- END SPEC-003 WP-\w[^\n]*\n", "",
                     EXAMPLE.read_text(), flags=re.S)
    assert example == text


def test_minimal_config_defaults():
    cfg = make_cfg()
    assert cfg.general.mask_addresses is True
    assert set(cfg.networks) == {"ethereum", "bsc", "base", "arbitrum", "robinhood"}
    assert cfg.wallets == ()
    assert [t.symbol for t in cfg.networks["bsc"].tokens] == ["USDT", "USDC", "WBNB", "BTCB"]
    assert [l.protocol for l in cfg.networks["bsc"].lp_managers] == ["pancakeswap_v3", "uniswap_v3"]


def test_user_token_replaces_default_same_address():
    addr = "0x55D398326F99059FF775485246999027B3197955"
    cfg = make_cfg(f'[[networks.bsc.tokens]]\naddress = "{addr}"\nsymbol = "FOO"\nkind = "spam"\n')
    toks = cfg.networks["bsc"].tokens
    assert len(toks) == 4
    foo = [t for t in toks if t.symbol == "FOO"][0]
    assert foo.address == addr.lower() and foo.price_symbol is None and foo.kind == TokenKind.SPAM


def test_wallet_address_lowercased_and_networks_default_all_enabled():
    cfg = make_cfg('[networks.base]\nenabled = false\n[[wallets]]\nlabel = "w1"\n'
                   'address = "0xABCDEFabcdefABCDEFabcdefABCDEFabcdefABCD"\n')
    w = cfg.wallets[0]
    assert w.address == w.address.lower()
    assert w.networks == ("ethereum", "bsc", "arbitrum", "robinhood")


def test_wallet_disabled_network_skipped_with_warning(caplog):
    caplog.set_level("WARNING")
    cfg = make_cfg('[networks.base]\nenabled = false\n[[wallets]]\nlabel = "w1"\n'
                   f'address = "0x{"1" * 40}"\nnetworks = ["base", "bsc"]\n')
    assert cfg.wallets[0].networks == ("bsc",)
    assert any("disabled" in r.getMessage() for r in caplog.records)


def test_new_network_requires_core_keys_and_native_price_defaults_none():
    with pytest.raises(ConfigError):
        make_cfg('[networks.foo]\nchain_id = 5\n')
    cfg = make_cfg('[networks.foo]\nchain_id = 5\nrpc_url = "https://x.invalid"\nnative_symbol = "FOO"\n')
    assert cfg.networks["foo"].native_price_symbol is None


def test_empty_native_price_symbol_is_none():
    cfg = make_cfg('[networks.bsc]\nnative_price_symbol = ""\n')
    assert cfg.networks["bsc"].native_price_symbol is None


@pytest.mark.parametrize("text", [
    "foo = 1\n",                                         # unknown top-level
    "[general]\nmask_adresses = true\n",                # typo in section
    "[binance]\nwindow_days = {bogus = 1}\n",
    "[networks.bsc]\nbogus = 1\n",
    "[pricing]\nquote = \"USD\"\n",
    "[general]\ndashboard_filename = \"../x.html\"\n",
    "[binance]\nrecv_window_ms = 0\n",
    "[binance]\nhistory_lookback_days = 400\n",
    "[general]\nmask_addresses = 1\n",                  # bool must be bool
    '[[wallets]]\nlabel = "Bad Label"\naddress = "0x' + "1" * 40 + '"\n',
    '[[wallets]]\nlabel = "a"\naddress = "0x123"\n',   # bad address
    '[[wallets]]\nlabel = "a"\naddress = "0x' + "1" * 40 + '"\nnetworks = ["nope"]\n',
    '[[wallets]]\nlabel = "a"\naddress = "0x' + "1" * 40 + '"\n[[wallets]]\nlabel = "a"\naddress = "0x' + "2" * 40 + '"\n',
    '[[networks.bsc.tokens]]\naddress = "0xzz"\n',
    '[[networks.bsc.tokens]]\naddress = "0x' + "1" * 40 + '"\nkind = "weird"\n',
    '[[networks.bsc.lp_managers]]\nprotocol = "X"\nposition_manager = "0x' + "1" * 40 + '"\n',
    "this is not toml",
])
def test_invalid_config_raises(text):
    with pytest.raises(ConfigError):
        parse_config("schema_version = 1\n" + text)


def test_schema_version_required_and_must_be_one():
    with pytest.raises(ConfigError):
        parse_config("")
    with pytest.raises(ConfigError):
        parse_config("schema_version = 2\n")


def test_lp_factory_auto_is_none():
    cfg = make_cfg('[[networks.bsc.lp_managers]]\nprotocol = "x_v3"\n'
                   f'position_manager = "0x{"1" * 40}"\nfactory = "auto"\n')
    assert [l.factory for l in cfg.networks["bsc"].lp_managers if l.protocol == "x_v3"] == [None]


def test_load_config_missing_file(tmp_path):
    p = Paths(tmp_path, tmp_path / "config.toml", tmp_path / ".env", tmp_path / "raw",
              tmp_path / "n", tmp_path / "s", tmp_path / "r", tmp_path / "l")
    with pytest.raises(ConfigError):
        load_config(p)
    (tmp_path / "config.toml").write_text("schema_version = 1\n")
    assert load_config(p).schema_version == 1
