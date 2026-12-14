"""WP-E normalizer: A1, A11 and the SPEC-003 section 4 EVM rows."""
from __future__ import annotations

from decimal import Decimal

from evm_helpers import (
    FAKE, NFT, NOW, OTHER, ROUTER, SPAMTOK, USDC, WALLET, WETH, FakeEtherscan, MemorySink, h,
    internal, make_cfg, nft, normal, tok,
)

from portfolio.evm.collector import collect_evm
from portfolio.net.http import RecordEmitter
from portfolio.normalize import normalize_records

KEY = "k" * 30
SWAP, RECV, SEND, FAILED, APPROVE, CALL, INTERNAL, SPAM, NFTRX, SPAMSWAP = range(1, 11)


def run(data, cfg=None):
    cfg = cfg or make_cfg()
    sink = MemorySink()
    em = RecordEmitter(sink, "R1", "etherscan", lambda: NOW)
    collect_evm(cfg, em, KEY, transport=FakeEtherscan(data, key=KEY, head=100), sleep=lambda s: None)
    return normalize_records(sink.records, cfg), sink, cfg


def legs(batch, n):
    return [l for l in batch.ledger if l.tx_hash == h(n)]


def data():
    return {
        (1, "txlist"): [
            normal(SWAP, 10, to=ROUTER, gas_used=150000, gas_price=2 * 10**10,
                   input_="0x38ed1739aa", method="0x38ed1739",
                   fname="swapExactTokensForTokens(uint256 a)"),
            normal(RECV, 11, frm=OTHER, to=WALLET, value=10**18),
            normal(SEND, 12, value=5 * 10**17, gas_used=21000, gas_price=10**9),
            normal(FAILED, 13, value=10**18, err="1", gas_used=30000, gas_price=10**9),
            normal(APPROVE, 14, to=USDC, input_="0x095ea7b3aa", method="0x095ea7b3",
                   fname="approve(address,uint256)"),
            normal(CALL, 15, to=ROUTER, input_="0xdeadbeef", method="0xdeadbeef"),
            normal(SPAMSWAP, 19, to=ROUTER, value=10**18, input_="0x1234", method="0x1234",
                   fname="multicall(bytes[])"),
        ],
        (1, "tokentx"): [
            tok(SWAP, 10, contract=USDC, value=100_000_000, decimals=6),                 # out 100
            tok(SWAP, 10, contract=WETH, frm=ROUTER, to=WALLET, value=5 * 10**16, symbol="WETH",
                name="Wrapped Ether", decimals=18),                                      # in 0.05
            tok(SPAM, 17, contract=SPAMTOK, frm=OTHER, to=WALLET, value=1000 * 10**18,
                symbol="VISIT claim-rewards.xyz", name="Reward voucher", decimals=18),
            tok(SPAM, 17, contract=FAKE, frm=OTHER, to=WALLET, value=0, symbol="USDC",
                decimals=6, name="USD Coin"),                                            # poisoning
            tok(SPAMSWAP, 19, contract=SPAMTOK, frm=OTHER, to=WALLET, value=5 * 10**18,
                symbol="claim.io", decimals=18),
        ],
        (1, "txlistinternal"): [internal(INTERNAL, 16, value=2 * 10**17)],
        (1, "tokennfttx"): [nft(NFTRX, 18)],
        (1, "token1155tx"): [{**nft(NFTRX, 18, contract=FAKE, token_id="3"), "tokenValue": "4"}],
    }


def test_a11_swap_is_one_inferred_dex_swap_group_with_one_gas_leg():
    batch, _, _ = run(data())
    ls = legs(batch, SWAP)
    swap = [l for l in ls if l.event_subtype == "dex_swap"]
    assert len(swap) == 2 and {l.event_type for l in swap} == {"swap"}
    assert all("INFERRED" in l.labels for l in swap)
    assert {(l.asset, l.quantity_dec) for l in swap} == {("USDC", "-100"), ("WETH", "0.05")}
    gas = [l for l in ls if l.event_subtype == "gas"]
    assert len(gas) == 1
    assert gas[0].leg_role == "fee" and gas[0].asset == "ETH" and gas[0].event_type == "fee"
    assert Decimal(gas[0].quantity_dec) == -(Decimal(150000 * 2 * 10**10) / Decimal(10**18))
    assert gas[0].quantity_dec == "-0.003"
    assert len({l.event_group_id for l in ls}) == 1 and len(ls) == 3
    assert all(l.venue == "web3" and l.network == "ethereum" and l.account == "web3:ethereum:main"
               for l in ls)
    assert "UNKNOWN_TOKEN" not in swap[0].labels            # registry tokens


def test_a11_received_only_transaction_has_no_gas_leg():
    batch, _, _ = run(data())
    ls = legs(batch, RECV)
    assert [(l.event_subtype, l.quantity_dec) for l in ls] == [("native", "1")]
    assert ls[0].counterparty == OTHER and ls[0].event_type == "transfer"


def test_sent_native_transfer_has_value_and_one_gas_leg():
    batch, _, _ = run(data())
    ls = {l.event_subtype: l for l in legs(batch, SEND)}
    assert set(ls) == {"native", "gas"}
    assert ls["native"].quantity_dec == "-0.5" and ls["native"].counterparty == OTHER
    assert ls["gas"].quantity_dec == "-0.000021"


def test_failed_transaction_is_gas_leg_only():
    batch, _, _ = run(data())
    ls = legs(batch, FAILED)
    assert len(ls) == 1 and ls[0].event_subtype == "gas" and ls[0].status == "failed"
    assert ls[0].quantity_dec == "-0.00003"


def test_approval_and_undecoded_contract_call_are_gas_leg_only():
    batch, _, _ = run(data())
    ap, cc = legs(batch, APPROVE), legs(batch, CALL)
    assert len(ap) == 1 and ap[0].event_subtype == "approval" and ap[0].leg_role == "fee"
    assert "UNDECODED" not in ap[0].labels
    assert len(cc) == 1 and cc[0].event_subtype == "contract_call" and "UNDECODED" in cc[0].labels


def test_internal_call_leg_has_no_gas():
    batch, _, _ = run(data())
    ls = legs(batch, INTERNAL)
    assert [(l.event_subtype, l.quantity_dec, l.event_type) for l in ls] == \
        [("internal_call", "0.2", "transfer")]


def test_spam_tokens_are_flagged_and_never_form_a_swap():
    batch, _, _ = run(data())
    sp = legs(batch, SPAM)
    assert len(sp) == 2 and all("SPAM" in l.labels and l.event_subtype == "token" for l in sp)
    mixed = legs(batch, SPAMSWAP)
    assert {l.event_subtype for l in mixed if l.asset == "claim.io"} == {"token"}
    assert "SPAM" in [l for l in mixed if l.asset == "claim.io"][0].labels
    assert not [l for l in mixed if l.event_subtype == "dex_swap"]      # native out + spam in


def test_nft_legs():
    batch, _, _ = run(data())
    ls = {l.asset: l for l in legs(batch, NFTRX)}
    assert ls["PUNK#7"].quantity_dec == "1" and ls["PUNK#7"].event_subtype == "nft"
    assert ls[next(a for a in ls if a.endswith("#3"))].quantity_dec == "4"


def test_unregistered_token_is_unknown_and_decimals_come_from_the_response():
    d = {(1, "tokentx"): [tok(1, 5, contract=FAKE, frm=OTHER, to=WALLET, value=123456789,
                              symbol="FOO", name="Foo", decimals=8)]}
    batch, _, _ = run(d)
    (l,) = batch.ledger
    assert l.quantity_dec == "1.23456789" and "UNKNOWN_TOKEN" in l.labels and "SPAM" not in l.labels
    assert l.symbol == FAKE


def test_identical_transfers_in_one_tx_are_both_kept_and_runs_are_idempotent():
    d = {(1, "tokentx"): [tok(1, 5, frm=OTHER, to=WALLET, value=10**6)] * 2}
    batch, sink, cfg = run(d)
    assert len(batch.ledger) == 2
    again = normalize_records(sink.records, cfg)
    assert [l.ledger_id for l in again.ledger] == [l.ledger_id for l in batch.ledger]
    assert len({l.ledger_id for l in batch.ledger}) == 2


def test_chain_native_symbol_for_gas():
    cfg = make_cfg(chains=("bsc = 56",))
    batch, _, _ = run({(56, "txlist"): [normal(1, 5, value=10**18)]}, cfg)
    assert {l.asset for l in batch.ledger} == {"BNB"} and {l.network for l in batch.ledger} == {"bsc"}


def test_malformed_row_is_an_issue_not_a_crash():
    bad = normal(1, 5, value=1)
    bad["value"] = "not-a-number"
    batch, _, _ = run({(1, "txlist"): [bad, normal(2, 6, value=1)]})
    assert batch.issues and len([l for l in batch.ledger if l.event_subtype == "native"]) == 1
