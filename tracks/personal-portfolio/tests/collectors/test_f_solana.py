"""WP-F Solana: collector (paging, resume, budget, coverage), normalizer (A12), secrets (A4), A2.

Offline only: synthetic base58-like addresses/signatures, an in-memory transport (A16).
"""
import json
import logging
from dataclasses import replace

import pytest

from portfolio.collect import run_collect
from portfolio.config import parse_config
from portfolio.net.http import HttpResponse, RecordEmitter
from portfolio.normalize import normalize_records
from portfolio.solana import collector as sc
from portfolio.solana.collector import collect_solana, known_signatures
from portfolio.types import ConfigError, SolanaConfig, SolanaTokenConfig, SolanaWalletConfig

WALLET = "W" + "a1" * 20            # 41 chars, base58 alphabet only
OTHER = "O" + "b2" * 20
MINT_A = "M" + "c3" * 20            # unregistered token
MINT_USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BT = 1_700_000_000
CANARY = "CANARYSOLKEY0123456789abcdefXYZ"


# ------------------------------------------------------------------ builders
def tok(mint, amount, decimals, owner=WALLET, idx=3):
    return {"accountIndex": idx, "mint": mint, "owner": owner,
            "uiTokenAmount": {"amount": str(amount), "decimals": decimals}}


def tx(sig, *, payer=True, pre=10_000_000_000, post=None, fee=5000, err=None, pre_tok=(),
       post_tok=(), bt=BT):
    keys = [WALLET, OTHER] if payer else [OTHER, WALLET]
    i = keys.index(WALLET)
    pres, posts = [1, 1], [1, 1]
    pres[i], posts[i] = pre, (pre if post is None else post)
    return {"jsonrpc": "2.0", "id": 1, "result": {
        "blockTime": bt, "slot": 1,
        "meta": {"err": err, "fee": fee, "preBalances": pres, "postBalances": posts,
                 "preTokenBalances": list(pre_tok), "postTokenBalances": list(post_tok)},
        "transaction": {"signatures": [sig], "message": {"accountKeys": [
            {"pubkey": k, "signer": n == 0} for n, k in enumerate(keys)]}}}}


def sigentry(sig, bt=BT, err=None):
    return {"signature": sig, "slot": 1, "blockTime": bt, "err": err, "memo": None}


class SolTransport:
    """JSON-RPC fake. pages: list of signature pages (newest first); txs: {sig: response dict}."""

    def __init__(self, pages=(), txs=None, echo_url_error=False):
        self.pages, self.txs = list(pages), txs or {}
        self.calls, self.urls, self.echo = [], [], echo_url_error

    def __call__(self, method, url, headers, body, timeout):
        if body is None:      # e.g. the public ticker GET of run_collect: not our business
            return HttpResponse(404, {}, "{}", 1)
        p = json.loads(body)
        self.calls.append(p)
        self.urls.append(url)
        if self.echo:   # a hostile provider echoing the request URL (and so the key) back
            return HttpResponse(200, {}, json.dumps({"jsonrpc": "2.0", "id": 1, "error": {
                "code": -32000, "message": f"bad request {url}"}}), 1)
        if p["method"] == "getSignaturesForAddress":
            before = p["params"][1].get("before")
            idx = 0
            if before:
                idx = 1 + next(i for i, pg in enumerate(self.pages) if pg[-1]["signature"] == before)
            page = self.pages[idx] if idx < len(self.pages) else []
            return HttpResponse(200, {}, json.dumps({"jsonrpc": "2.0", "id": 1, "result": page}), 1)
        sig = p["params"][0]
        r = self.txs.get(sig, {"jsonrpc": "2.0", "id": 1, "result": None})
        return HttpResponse(200, {}, json.dumps(r), 1)


def solcfg(kit, **kw):
    sol = SolanaConfig(enabled=True, wallets=(SolanaWalletConfig("sol_main", WALLET),),
                       tokens=(SolanaTokenConfig(MINT_USDC, "USDC"),
                               SolanaTokenConfig("S" + "d4" * 20, "JUNK", "spam")),
                       min_interval_ms=0, max_retries=0, **kw)
    return replace(kit.make_cfg(networks={}), solana=sol)


def collect(kit, cfg, transport, known=None, **kw):
    sink = kit.MemorySink()
    emit = RecordEmitter(sink, "20251201T000000Z", "rpc", lambda: 1_700_000_000_000)
    res = collect_solana(cfg, emit, transport=transport, sleep=lambda s: None, known=known, **kw)
    return sink, res


def ledger(kit, sig_to_resp, cfg=None):
    cfg = cfg or solcfg(kit)
    t = SolTransport([[sigentry(s) for s in sig_to_resp]], sig_to_resp)
    sink, _ = collect(kit, cfg, t)
    return sink, normalize_records(sink.records, cfg)


def legs(batch, sig=None):
    return sorted((l for l in batch.ledger if sig is None or l.tx_hash == sig),
                  key=lambda l: l.ledger_id)


# ------------------------------------------------------------------ A12: legs
def test_received_only_has_sol_leg_and_no_fee_leg(kit):
    resp = {"R1": tx("R1", payer=False, pre=1_000_000_000, post=2_500_000_000)}
    _, b = ledger(kit, resp)
    (leg,) = legs(b)
    assert (leg.asset, leg.quantity_dec, leg.event_type, leg.event_subtype) == \
        ("SOL", "1.5", "transfer", "sol")
    assert leg.venue == "web3" and leg.network == "solana" and leg.status == "success"
    assert leg.tx_hash == "R1" and leg.ts_event == BT * 1000 and leg.account == "web3:solana:sol_main"


def test_sent_sol_and_fee_legs_signed_correctly(kit):
    # wallet pays 2 SOL + 5000 lamports fee: post = pre - 2e9 - fee
    resp = {"S1": tx("S1", pre=10_000_000_000, post=10_000_000_000 - 2_000_000_000 - 5000)}
    _, b = ledger(kit, resp)
    by = {l.leg_role: l for l in legs(b)}
    assert by["principal"].quantity_dec == "-2" and by["principal"].event_subtype == "sol"
    assert by["fee"].quantity_dec == "-0.000005" and by["fee"].event_type == "fee"
    assert by["fee"].event_subtype == "fee"
    assert len({l.event_group_id for l in legs(b)}) == 1


def test_spl_legs_use_decimals_and_registry(kit):
    resp = {"T1": tx("T1", payer=False, pre_tok=[tok(MINT_USDC, 1_000_000, 6)],
                     post_tok=[tok(MINT_USDC, 3_500_000, 6), tok(MINT_A, 9, 0, owner=OTHER)])}
    _, b = ledger(kit, resp)
    (leg,) = legs(b)
    assert leg.asset == f"sol:{MINT_USDC}" and leg.symbol == "USDC"
    assert leg.quantity_dec == "2.5" and leg.event_subtype == "spl" and leg.labels == ()


def test_unknown_and_spam_tokens_are_labelled(kit):
    spam = "S" + "d4" * 20
    resp = {"U1": tx("U1", payer=False, post_tok=[tok(MINT_A, 7, 0), tok(spam, 1, 0, idx=4)])}
    _, b = ledger(kit, resp)
    lab = {l.asset: l.labels for l in legs(b)}
    assert lab[f"sol:{MINT_A}"] == ("UNKNOWN_TOKEN",)
    assert lab[f"sol:{spam}"] == ("SPAM",)


def test_token_account_created_in_tx_has_no_pre_entry(kit):
    # ATA created and funded in one tx: only a post entry; rent comes out of the SOL leg.
    resp = {"C1": tx("C1", pre=3_000_000_000, post=3_000_000_000 - 2_039_280 - 5000,
                     post_tok=[tok(MINT_USDC, 12_000_000, 6)])}
    _, b = ledger(kit, resp)
    q = {(l.asset, l.leg_role): l.quantity_dec for l in legs(b)}
    assert q[(f"sol:{MINT_USDC}", "principal")] == "12"
    assert q[("SOL", "counter")] == "-0.00203928"
    assert q[("SOL", "fee")] == "-0.000005"
    # opposite signs in different assets => swap group, inferred
    assert {l.event_subtype for l in legs(b) if l.leg_role != "fee"} == {"dex_swap"}


def test_failed_signed_tx_yields_only_fee_leg(kit):
    resp = {"F1": tx("F1", pre=1_000_000_000, post=1_000_000_000 - 5000,
                     err={"InstructionError": [0, "Custom"]},
                     pre_tok=[tok(MINT_USDC, 5, 6)], post_tok=[tok(MINT_USDC, 0, 6)])}
    _, b = ledger(kit, resp)
    (leg,) = legs(b)
    assert (leg.leg_role, leg.event_type, leg.status, leg.quantity_dec) == \
        ("fee", "fee", "failed", "-0.000005")


def test_failed_tx_not_signed_by_wallet_has_no_legs(kit):
    resp = {"F2": tx("F2", payer=False, err={"x": 1})}
    _, b = ledger(kit, resp)
    assert legs(b) == []


def test_swap_sol_out_spl_in_is_one_inferred_group(kit):
    resp = {"W1": tx("W1", pre=5_000_000_000, post=5_000_000_000 - 1_000_000_000 - 5000,
                     pre_tok=[tok(MINT_USDC, 0, 6)], post_tok=[tok(MINT_USDC, 150_000_000, 6)])}
    _, b = ledger(kit, resp)
    ls = legs(b)
    assert len(ls) == 3 and len({l.event_group_id for l in ls}) == 1
    sw = [l for l in ls if l.event_type == "swap"]
    assert {l.event_subtype for l in sw} == {"dex_swap"}
    assert all("INFERRED" in l.labels for l in sw)
    assert {(l.asset, l.quantity_dec, l.leg_role) for l in sw} == {
        ("SOL", "-1", "counter"), (f"sol:{MINT_USDC}", "150", "principal")}
    assert [l for l in ls if l.leg_role == "fee"][0].quantity_dec == "-0.000005"


def test_same_sign_multi_asset_is_not_a_swap(kit):
    resp = {"A1": tx("A1", payer=False, pre=1, post=1 + 1_000_000, post_tok=[tok(MINT_A, 5, 0)])}
    _, b = ledger(kit, resp)
    assert {l.event_type for l in legs(b)} == {"transfer"}


def test_signed_call_without_balance_change_is_fee_only_undecoded(kit):
    resp = {"N1": tx("N1", pre=1_000_000_000, post=1_000_000_000 - 5000)}
    _, b = ledger(kit, resp)
    (leg,) = legs(b)
    assert leg.leg_role == "fee" and leg.labels == ("UNDECODED",)


def test_v0_wallet_in_loaded_addresses(kit):
    r = tx("V1", payer=False, pre=1, post=1 + 10)
    # move the wallet out of the static keys into loadedAddresses (lookup table)
    r["result"]["transaction"]["message"]["accountKeys"] = [{"pubkey": OTHER, "signer": True}]
    r["result"]["meta"]["loadedAddresses"] = {"writable": [WALLET], "readonly": []}
    r["result"]["meta"]["preBalances"], r["result"]["meta"]["postBalances"] = [1, 1], [1, 11]
    _, b = ledger(kit, {"V1": r})
    assert [l.quantity_dec for l in legs(b)] == ["0.00000001"]


# ------------------------------------------------------------------ A1: idempotent ids, coverage
def test_normalisation_is_idempotent_and_one_coverage_row_per_record(kit):
    resp = {"W1": tx("W1", pre=5_000_000_000, post=4_000_000_000 - 5000,
                     post_tok=[tok(MINT_USDC, 1, 6)]),
            "R1": tx("R1", payer=False, pre=1, post=11)}
    sink, b1 = ledger(kit, resp)
    b2 = normalize_records(reversed(sink.records), solcfg(kit))
    assert [l.ledger_id for l in b1.ledger] == [l.ledger_id for l in b2.ledger]
    assert len({l.ledger_id for l in b1.ledger}) == len(b1.ledger) == 4
    assert len(b1.coverage) == len(sink.records)


# ------------------------------------------------------------------ paging / resume / budget
def test_two_pages_of_signatures_then_resume_skips_known(kit, monkeypatch):
    monkeypatch.setattr(sc, "SIGNATURE_PAGE", 2)
    sigs = ["G1", "G2", "G3"]
    txs = {s: tx(s, payer=False, pre=1, post=2) for s in sigs}
    pages = [[sigentry("G1"), sigentry("G2")], [sigentry("G3")]]
    t = SolTransport(pages, txs)
    sink, _ = collect(kit, solcfg(kit), t)
    sig_calls = [c for c in t.calls if c["method"] == "getSignaturesForAddress"]
    assert [c["params"][1].get("before") for c in sig_calls] == [None, "G2"]
    assert all(c["params"][1]["limit"] == 2 for c in sig_calls)
    tx_calls = [c for c in t.calls if c["method"] == "getTransaction"]
    assert [c["params"][0] for c in tx_calls] == sigs
    assert tx_calls[0]["params"][1] == {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0,
                                        "commitment": "finalized"}
    assert known_signatures(sink.records) == set(sigs)
    # one raw record per transaction; summaries cover wallet x phase
    assert len([r for r in sink.records if r.endpoint == sc.EP_TX]) == 3
    summ = {r.endpoint: r for r in sink.records if r.endpoint != sc.EP_TX}
    assert set(summ) == {sc.EP_SIGNATURES, sc.EP_TX_SUMMARY}
    assert json.loads(summ[sc.EP_SIGNATURES].body_text)["pages"] == 2

    # re-run: a new transaction G0 appeared; only it is fetched
    pages2 = [[sigentry("G0"), sigentry("G1")], [sigentry("G2"), sigentry("G3")]]
    t2 = SolTransport(pages2, {**txs, "G0": tx("G0", payer=False, pre=1, post=3)})
    sink2, _ = collect(kit, solcfg(kit), t2, known=known_signatures(sink.records))
    assert [c["params"][0] for c in t2.calls if c["method"] == "getTransaction"] == ["G0"]
    cov = normalize_records(sink2.records, solcfg(kit)).coverage
    assert {c.endpoint: c.status for c in cov if c.endpoint != sc.EP_TX} == {
        sc.EP_SIGNATURES: "ok", sc.EP_TX_SUMMARY: "ok"}
    assert [c.rows for c in cov if c.endpoint == sc.EP_TX_SUMMARY] == [4]


def test_run_collect_resumes_from_raw_store_reader(kit, monkeypatch):
    class Store(kit.MemorySink):
        def iter_records(self, *, run_id=None, source=None):
            return iter([r for r in self.records if source in (None, r.source)])
    sink = Store()
    cfg = solcfg(kit)
    txs = {"H1": tx("H1", payer=False, pre=1, post=2)}
    for rid in ("20251201T000000Z", "20251202T000000Z"):
        t = SolTransport([[sigentry("H1")]], txs)
        run_collect(cfg, sink, rid, None, exchange=False, now_ms=kit.NOW, transport=t,
                    sleep=lambda s: None)
        fetched = [c for c in t.calls if c["method"] == "getTransaction"]
        assert len(fetched) == (1 if rid.startswith("20251201") else 0)


def test_empty_wallet_is_empty_coverage(kit):
    sink, _ = collect(kit, solcfg(kit), SolTransport([[]]))
    cov = normalize_records(sink.records, solcfg(kit)).coverage
    assert {c.endpoint: c.status for c in cov} == {sc.EP_SIGNATURES: "empty",
                                                   sc.EP_TX_SUMMARY: "empty"}


def test_budget_exhaustion_skips_remainder(kit):
    sigs = [f"B{i}" for i in range(5)]
    txs = {s: tx(s, payer=False, pre=1, post=2) for s in sigs}
    t = SolTransport([[sigentry(s) for s in sigs]], txs)
    sink, _ = collect(kit, solcfg(kit, max_requests=3), t)   # 1 signature call + 2 transactions
    cov = {c.endpoint: c for c in normalize_records(sink.records, solcfg(kit)).coverage
           if c.endpoint != sc.EP_TX}
    assert cov[sc.EP_TX_SUMMARY].status == "skipped"
    assert "3 transaction(s) not fetched" in cov[sc.EP_TX_SUMMARY].error
    assert len(t.calls) == 3


def test_signature_page_cap_is_truncated(kit, monkeypatch):
    monkeypatch.setattr(sc, "SIGNATURE_PAGE", 1)
    pages = [[sigentry("P1")], [sigentry("P2")], [sigentry("P3")]]
    t = SolTransport(pages, {})
    sink, _ = collect(kit, solcfg(kit, max_signature_pages=2), t)
    cov = {c.endpoint: c.status for c in normalize_records(sink.records, solcfg(kit)).coverage}
    assert cov[sc.EP_SIGNATURES] == "truncated"


def test_start_date_stops_paging_and_filters(kit):
    old = BT - 10 * 86400
    t = SolTransport([[sigentry("N1", BT), sigentry("N2", old)]],
                     {"N1": tx("N1", payer=False, pre=1, post=2)})
    sink, _ = collect(kit, solcfg(kit, start_date="2023-11-10"), t)   # BT is 2023-11-14, N2 is 2023-11-04
    assert [c["params"][0] for c in t.calls if c["method"] == "getTransaction"] == ["N1"]


def test_failed_fetch_is_error_and_retried_next_run(kit):
    t = SolTransport([[sigentry("E1")]], {})        # getTransaction -> null result
    sink, _ = collect(kit, solcfg(kit), t)
    cov = {c.endpoint: c.status for c in normalize_records(sink.records, solcfg(kit)).coverage}
    assert cov[sc.EP_TX] == "error" and cov[sc.EP_TX_SUMMARY] == "error"
    assert known_signatures(sink.records) == set()


def test_ban_aborts_and_skips_remainder(kit):
    def banned(method, url, headers, body, timeout):
        return HttpResponse(418, {}, "", 1)
    sink, _ = collect(kit, solcfg(kit), banned)
    cov = {c.endpoint: c.status for c in normalize_records(sink.records, solcfg(kit)).coverage}
    assert cov[sc.EP_SIGNATURES] == "error" and cov[sc.EP_TX_SUMMARY] == "skipped"


# ------------------------------------------------------------------ A2: no config / no key
def test_a2_disabled_solana_emits_nothing(kit):
    cfg = replace(kit.make_cfg(networks={}), solana=SolanaConfig())
    sink = kit.MemorySink()
    t = SolTransport()
    s = run_collect(cfg, sink, "20251201T000000Z", None, exchange=False, now_ms=kit.NOW,
                    transport=t, sleep=lambda s: None)
    assert not [r for r in sink.records if "solana" in r.endpoint] and s.run_id
    assert t.calls == []


def test_a2_missing_provider_key_is_skipped_and_run_completes(kit):
    cfg = solcfg(kit)
    cfg = replace(cfg, solana=replace(cfg.solana, api_key_env="SOLANA_PROVIDER_KEY"))
    sink = kit.MemorySink()
    t = SolTransport()
    s = run_collect(cfg, sink, "20251201T000000Z", None, exchange=False, now_ms=kit.NOW,
                    transport=t, sleep=lambda s: None)
    sol = [r for r in sink.records if "solana" in r.endpoint]
    assert {r.status for r in sol} == {"skipped"} and len(sol) == 2   # wallet x 2 phases
    assert "SOLANA_PROVIDER_KEY" in sol[0].error and t.calls == []
    assert s.records_written == len(sink.records)
    assert {c.status for c in normalize_records(sink.records, cfg).coverage
            if "solana" in c.endpoint} == {"skipped"}


def test_a2_no_wallets_is_skipped(kit):
    cfg = solcfg(kit)
    cfg = replace(cfg, solana=replace(cfg.solana, wallets=()))
    sink, _ = collect(kit, cfg, SolTransport())
    assert [r.status for r in sink.records] == ["skipped"]


# ------------------------------------------------------------------ A4: canary secret
@pytest.mark.parametrize("url", [
    "https://prov.example.invalid/v1/{api_key}",
    "https://prov.example.invalid/rpc",
    "https://prov.example.invalid/v2/" + CANARY,       # key embedded in the configured URL
])
def test_a4_provider_key_never_stored_or_logged(kit, caplog, url):
    caplog.set_level(logging.DEBUG)
    cfg = solcfg(kit)
    key_env = "" if CANARY in url else "SOL_KEY"
    cfg = replace(cfg, solana=replace(cfg.solana, rpc_url=url, api_key_env=key_env))
    env = {"SOL_KEY": CANARY}
    for echo in (True, False):
        t = SolTransport([[sigentry("K1")]], {"K1": tx("K1", payer=False, pre=1, post=2)},
                         echo_url_error=echo)
        sink = kit.MemorySink()
        emit = RecordEmitter(sink, "20251201T000000Z", "rpc", lambda: 1)
        res = collect_solana(cfg, emit, transport=t, sleep=lambda s: None, env=env)
        if not CANARY in url:
            assert any(CANARY in u for u in t.urls)    # the key really went out on the wire
        blob = json.dumps([r.__dict__ for r in sink.records]) + json.dumps(res.errors) \
            + json.dumps(emit.errors)
        batch = normalize_records(sink.records, cfg)
        blob += repr(batch)
        assert CANARY not in blob
    assert CANARY not in caplog.text


def test_a4_transport_error_message_is_scrubbed(kit):
    def boom(method, url, headers, body, timeout):
        raise OSError(f"connection to {url} failed")
    cfg = solcfg(kit)
    cfg = replace(cfg, solana=replace(cfg.solana, rpc_url="https://p.example.invalid/{api_key}",
                                      api_key_env="SOL_KEY"))
    sink = kit.MemorySink()
    emit = RecordEmitter(sink, "20251201T000000Z", "rpc", lambda: 1)
    collect_solana(cfg, emit, transport=boom, sleep=lambda s: None, env={"SOL_KEY": CANARY})
    assert CANARY not in json.dumps([r.__dict__ for r in sink.records])


# ------------------------------------------------------------------ config
def test_config_solana_section_parses_and_validates():
    base = 'schema_version = 1\n[solana]\nenabled = true\n'
    cfg = parse_config(base + f'[[solana.wallets]]\nlabel = "a"\naddress = "{WALLET}"\n'
                       f'[[solana.tokens]]\nmint = "{MINT_A}"\nsymbol = "ZZ"\n')
    s = cfg.solana
    assert s.enabled and s.wallets[0].address == WALLET and s.min_interval_ms == 1000
    assert s.rpc_url == "https://api.mainnet-beta.solana.com"
    assert {t.mint for t in s.tokens} >= {MINT_A, MINT_USDC}
    assert not parse_config("schema_version = 1\n").solana.enabled
    for bad in ('api_key_env = "my-secret-value"', 'start_date = "2024-13-01"',
                'rpc_url = "ftp://x"', 'bogus = 1'):
        with pytest.raises(ConfigError):
            parse_config(base + bad + "\n")
    with pytest.raises(ConfigError):
        parse_config(base + '[[solana.wallets]]\nlabel = "a"\naddress = "0xabc"\n')
