"""Integration rule: a wallet is read only on the networks it lists (SPEC-003 WP-E, merge decision)."""
from __future__ import annotations

import dataclasses

from evm_helpers import CANARY, FakeEtherscan, MemorySink, make_cfg

from portfolio.evm.collector import collect_evm
from portfolio.net.http import RecordEmitter

NOW = 1_700_000_000_000


def _chain_ids(networks):
    cfg = make_cfg(chains=("ethereum = 1", "bsc = 56"))
    wallets = tuple(dataclasses.replace(w, networks=networks) for w in cfg.wallets)
    cfg = dataclasses.replace(cfg, wallets=wallets)
    t = FakeEtherscan({})
    em = RecordEmitter(MemorySink(), "R1", "etherscan", lambda: NOW)
    collect_evm(cfg, em, CANARY, transport=t, sleep=lambda s: None)
    return {c["chainid"] for c in t.calls}


def test_wallet_with_network_list_is_read_only_on_those_chains():
    assert _chain_ids(("ethereum",)) == {"1"}
    assert _chain_ids(("bsc",)) == {"56"}


def test_wallet_listing_no_configured_chain_makes_no_requests():
    assert _chain_ids(("arbitrum",)) == set()


def test_wallet_without_network_list_is_read_on_every_configured_chain():
    assert _chain_ids(()) == {"1", "56"}
