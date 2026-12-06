"""RPC raw records -> normalized rows (SPEC-002 sections 5.13.2-5.13.3). Pure."""
from __future__ import annotations

import json
from decimal import Decimal, localcontext
from typing import Any

from portfolio.normalize.common import Bad, Out, dec_str, labels, load_body, qty, scale_down
from portfolio.onchain import abi, lpmath
from portfolio.types import (
    AppConfig, BalanceRow, ContractCheck, LpPositionRow, NetworkConfig, RawRecord, TokenConfig,
)

Meta = dict[tuple[str, str, str], tuple["str | None", "int | None"]]

_KIND_LABEL = {"unknown": "UNKNOWN_TOKEN", "spam": "SPAM", "tokenized_stock": "TOKENIZED_STOCK"}


def _result(resp: Any) -> Any:
    """`result` of a JSON-RPC response object, or None if error/absent."""
    if isinstance(resp, dict) and resp.get("error") is None:
        return resp.get("result")
    return None


def _calls(body: Any) -> dict[str, Any]:
    c = body.get("calls") if isinstance(body, dict) else None
    if not isinstance(c, dict):
        raise Bad("composite body without calls")
    return c


def _words(resp: Any, minimum: int = 1) -> list[int] | None:
    r = _result(resp)
    if not isinstance(r, str):
        return None
    try:
        w = abi.decode_words(r)
    except ValueError:
        return None
    return w if len(w) >= minimum else None


def _short(addr: str) -> str:
    return addr[:6] + "…" + addr[-4:]


def decode_meta(calls: dict[str, Any], prefix: str = "") -> tuple[str | None, int | None]:
    sym = None
    r = _result(calls.get(f"{prefix}symbol"))
    if isinstance(r, str):
        sym = abi.decode_string(r)
    dw = _words(calls.get(f"{prefix}decimals"))
    decimals = dw[0] if dw and dw[0] <= abi.MAX_DECIMALS else None
    return sym, decimals


def build_meta(records: list[RawRecord]) -> Meta:
    """(run_id, network, token) -> (symbol, decimals) from ok rpc:erc20_meta records."""
    out: Meta = {}
    for r in records:
        if r.source == "rpc" and r.endpoint == "rpc:erc20_meta" and r.status == "ok":
            try:
                out[(r.run_id, str(r.params["network"]), str(r.params["token"]))] = \
                    decode_meta(_calls(load_body(r)))
            except (Bad, KeyError):
                continue
    return out


def _kind_labels(tok: TokenConfig | None) -> tuple[str, ...]:
    return labels(_KIND_LABEL.get(str(tok.kind), None)) if tok else ()


def _resolve(run: str, net: NetworkConfig, token: str, meta: Meta
             ) -> tuple[TokenConfig | None, str | None, int | None, bool]:
    tok = next((t for t in net.tokens if t.address == token), None)
    symbol, decimals = (tok.symbol, tok.decimals) if tok else (None, None)
    from_chain = False
    msym, mdec = meta.get((run, net.key, token), (None, None))
    if symbol is None and msym is not None:
        symbol, from_chain = msym, True
    if decimals is None and mdec is not None:
        decimals, from_chain = mdec, True
    return tok, symbol, decimals, from_chain


def normalize_rpc(rec: RawRecord, body: Any, cfg: AppConfig, meta: Meta, out: Out) -> int:
    """Rows for coverage. `body` is parsed JSON of an ok record."""
    ep = rec.endpoint
    p = rec.params
    net = cfg.networks.get(str(p.get("network")))
    if ep == "rpc:eth_blockNumber" or ep == "rpc:erc20_meta":
        return 1
    if ep == "rpc:eth_getLogs":
        r = _result(body)
        return len(r) if isinstance(r, list) else 0
    if net is None:
        out.issue(rec, "warn", f"network {str(p.get('network'))[:20]!r} not in config")
        return 1
    if ep == "rpc:eth_getBalance":
        _native(rec, body, net, out)
        return 1
    if ep == "rpc:erc20_balanceOf":
        _token_balance(rec, body, net, meta, out)
        return 1
    if ep == "rpc:lp_enumerate":
        return sum(1 for k, v in _calls(body).items()
                   if k.startswith("tokenOfOwnerByIndex:") and _words(v))
    if ep == "rpc:lp_position":
        _lp(rec, _calls(body), net, meta, out)
        return 1
    if ep == "rpc:eip1967_check":
        _proxy(rec, _calls(body), net, meta, out)
        return 1
    out.issue(rec, "warn", f"unknown rpc endpoint {ep[:40]}")
    return 1


def _native(rec: RawRecord, body: Any, net: NetworkConfig, out: Out) -> None:
    r = _result(body)
    try:
        wei = int(r, 16)
    except (TypeError, ValueError):
        out.issue(rec, "warn", "undecodable eth_getBalance result")
        return
    q = scale_down(wei, 18)
    if q == 0:
        return
    f, s = qty(q)
    p = rec.params
    out.balances.append(BalanceRow(
        run_id=rec.run_id, ts_fetched=rec.fetched_ms, venue="web3",
        account=f"web3:{net.key}:{p['wallet_label']}", network=net.key,
        wallet_label=str(p["wallet_label"]), address=str(p["address"]), asset=net.native_symbol,
        asset_id=f"native:{net.chain_id}", asset_kind="native", price_symbol=net.native_price_symbol,
        quantity=f, quantity_dec=s, position_ref=None, labels=(), source_endpoint=rec.endpoint,
        raw_ref=rec.raw_ref))


def _token_balance(rec: RawRecord, body: Any, net: NetworkConfig, meta: Meta, out: Out) -> None:
    p = rec.params
    token = str(p["token"])
    w = _words(body)
    if not w:
        out.issue(rec, "warn", "undecodable balanceOf result")
        return
    tok, symbol, decimals, from_chain = _resolve(rec.run_id, net, token, meta)
    if decimals is None or decimals > abi.MAX_DECIMALS:
        out.issue(rec, "warn", f"unknown decimals for token {_short(token)}; balance skipped")
        return
    q = scale_down(w[0], decimals)
    if q == 0:
        return
    discovered = bool(p.get("discovered"))
    lab = list(_kind_labels(tok))
    price_symbol = tok.price_symbol if tok else None
    if tok is not None and str(tok.kind) in _KIND_LABEL:
        price_symbol = None
    if discovered:
        lab += ["DISCOVERED", "UNKNOWN_TOKEN"]
        price_symbol = None
    if from_chain:
        lab.append("ONCHAIN_METADATA")
    f, s = qty(q)
    out.balances.append(BalanceRow(
        run_id=rec.run_id, ts_fetched=rec.fetched_ms, venue="web3",
        account=f"web3:{net.key}:{p['wallet_label']}", network=net.key,
        wallet_label=str(p["wallet_label"]), address=str(p["address"]),
        asset=symbol or _short(token), asset_id=f"evm:{net.chain_id}:{token}", asset_kind="token",
        price_symbol=price_symbol, quantity=f, quantity_dec=s, position_ref=None,
        labels=labels(*lab), source_endpoint=rec.endpoint, raw_ref=rec.raw_ref))


def _proxy(rec: RawRecord, calls: dict[str, Any], net: NetworkConfig, meta: Meta, out: Out) -> None:
    token = str(rec.params["token"])
    _, symbol, _, _ = _resolve(rec.run_id, net, token, meta)
    impl: str | None = None
    failed = False
    for name in ("impl", "beacon"):
        w = _words(calls.get(name))
        if w is None:
            failed = True
        elif w[0] != 0 and impl is None:
            impl = abi.word_to_address(w[0])
    result = "eip1967_proxy" if impl else ("error" if failed else "not_detected")
    out.contract_checks.append(ContractCheck(rec.run_id, net.key, token, symbol, result, impl,
                                             rec.raw_ref))


def _lp(rec: RawRecord, calls: dict[str, Any], net: NetworkConfig, meta: Meta, out: Out) -> None:
    p = rec.params
    pw = _words(calls.get("positions"), 12)
    if pw is None:
        out.issue(rec, "warn", "undecodable positions() result")
        return
    token0, token1 = abi.word_to_address(pw[2]), abi.word_to_address(pw[3])
    fee = pw[4]
    tl, tu = abi.to_signed(pw[5]), abi.to_signed(pw[6])
    liquidity, owed0, owed1 = pw[7], pw[10], pw[11]
    lab: set[str] = set()
    sides = []
    for i, t in enumerate((token0, token1)):
        tok, sym, dcm, from_chain = _resolve(rec.run_id, net, t, meta)
        csym, cdec = decode_meta(calls, f"token{i}_")
        if sym is None and csym is not None:
            sym, from_chain = csym, True
        if dcm is None and cdec is not None:
            dcm, from_chain = cdec, True
        sides.append((t, tok, sym, dcm, from_chain))
    (_, tok0, sym0, dec0, fc0), (_, tok1, sym1, dec1, fc1) = sides
    if fc0 or fc1:
        lab.add("ONCHAIN_METADATA")

    pool = None
    gp = _words(calls.get("getPool"))
    if gp and abi.word_to_address(gp[0]) != abi.ZERO_ADDRESS:
        pool = abi.word_to_address(gp[0])
    sw = _words(calls.get("slot0"), 2)
    sqrt_x96 = sw[0] if sw else None
    tick = abi.to_signed(sw[1]) if sw else None

    # Fees: static collect() simulation if it worked, else tokensOwed (lower bound), else none.
    fees_method, fraw = "none", None
    cw = _words(calls.get("collect"), 2)
    if cw is not None:
        fees_method, fraw = "collect_static", (cw[0], cw[1])
    elif owed0 or owed1 or "collect" in calls:
        fees_method, fraw = "tokens_owed", (owed0, owed1)
        lab.add("FEES_LOWER_BOUND")
    known_dec = dec0 is not None and dec1 is not None and dec0 <= abi.MAX_DECIMALS \
        and dec1 <= abi.MAX_DECIMALS
    fees0 = fees1 = None
    fd0 = fd1 = None
    if fraw is not None and known_dec:
        fd0, fd1 = scale_down(fraw[0], dec0), scale_down(fraw[1], dec1)
        fees0, fees1 = float(fd0), float(fd1)
    elif fraw is not None:
        fees_method = "none"
        lab.discard("FEES_LOWER_BOUND")

    amt0 = amt1 = None
    h0 = h1 = None
    in_rng = None
    price_cur = price_lo = price_hi = None
    closed = liquidity == 0 and not (fraw and (fraw[0] or fraw[1]))
    undecoded = False
    if closed:
        lab.add("LP_CLOSED")
        if known_dec:
            amt0 = amt1 = 0.0
    elif pool is None or sqrt_x96 is None or tick is None or not known_dec:
        undecoded = True
        lab.add("UNDECODED")
        why = "pool" if pool is None else ("slot0" if sqrt_x96 is None else "decimals")
        out.issue(rec, "warn", f"LP position undecoded: missing {why}")
    else:
        r0, r1 = lpmath.amounts_for_liquidity(liquidity, sqrt_x96, tl, tu)
        with localcontext() as ctx:
            ctx.prec = lpmath.PRECISION
            h0, h1 = r0.scaleb(-dec0), r1.scaleb(-dec1)
        amt0, amt1 = float(h0), float(h1)
        in_rng = lpmath.in_range(tick, tl, tu)
        if not in_rng:
            lab.add("OUT_OF_RANGE")
    if known_dec:
        price_lo = float(lpmath.price_at_tick(tl, dec0, dec1))
        price_hi = float(lpmath.price_at_tick(tu, dec0, dec1))
        if sqrt_x96 is not None:
            price_cur = float(lpmath.price_from_sqrt_x96(sqrt_x96, dec0, dec1))
    if tick is not None and in_rng is None and not closed:
        in_rng = lpmath.in_range(tick, tl, tu)

    s0 = sym0 or _short(token0)
    s1 = sym1 or _short(token1)
    wallet = str(p["wallet_label"])
    ref = f"{p['protocol']}:{p['token_id']}"
    out.lp_positions.append(LpPositionRow(
        run_id=rec.run_id, ts_fetched=rec.fetched_ms, block_number=int(p.get("block") or 0),
        network=net.key, wallet_label=wallet, address=str(p["address"]), protocol=str(p["protocol"]),
        position_manager=str(p["position_manager"]), token_id=str(p["token_id"]), pool=pool,
        token0=token0, token1=token1, symbol0=s0, symbol1=s1,
        # SPEC-002 ambiguity: decimals are non-null ints; 0 is a placeholder when unavailable
        # (the row is then labeled UNDECODED and amounts are None).
        decimals0=dec0 if dec0 is not None else 0, decimals1=dec1 if dec1 is not None else 0,
        fee=fee, tick_lower=tl, tick_upper=tu, tick_current=tick, liquidity=str(liquidity),
        sqrt_price_x96=str(sqrt_x96) if sqrt_x96 is not None else None, amount0=amt0, amount1=amt1,
        fees0=fees0, fees1=fees1, fees_method=fees_method, in_range=in_rng, price_lower=price_lo,
        price_upper=price_hi, price_current=price_cur, labels=labels(*lab), raw_ref=rec.raw_ref))
    if closed and fd0 is None:
        return
    if undecoded:
        return
    for (token, tok, sym, _d, fc), qa, qf in ((sides[0], h0, fd0), (sides[1], h1, fd1)):
        for kind, q in (("lp_underlying", qa), ("lp_fees", qf)):
            if q is None or q <= 0:
                continue
            bl = ["LP_SIDE"] + list(_kind_labels(tok))
            if "OUT_OF_RANGE" in lab:
                bl.append("OUT_OF_RANGE")
            if fc:
                bl.append("ONCHAIN_METADATA")
            if kind == "lp_fees" and "FEES_LOWER_BOUND" in lab:
                bl.append("FEES_LOWER_BOUND")
            ps = tok.price_symbol if tok else None
            if tok is not None and str(tok.kind) in _KIND_LABEL:
                ps = None
            f, s = qty(q)
            out.balances.append(BalanceRow(
                run_id=rec.run_id, ts_fetched=rec.fetched_ms, venue="web3",
                account=f"web3:{net.key}:{wallet}:lp", network=net.key, wallet_label=wallet,
                address=str(p["address"]), asset=sym or _short(token),
                asset_id=f"evm:{net.chain_id}:{token}", asset_kind=kind, price_symbol=ps,
                quantity=f, quantity_dec=s, position_ref=ref, labels=labels(*bl),
                source_endpoint=rec.endpoint, raw_ref=rec.raw_ref))
