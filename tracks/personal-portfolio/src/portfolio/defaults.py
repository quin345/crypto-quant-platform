"""Default networks, tokens and LP managers (SPEC-002 section 5.7.3).

All addresses and chain facts are from memory and marked VERIFY in the spec (AC14).
"""
from __future__ import annotations

from typing import Any


def _tok(symbol: str, address: str, decimals: int, price_symbol: str) -> dict[str, Any]:
    return {"symbol": symbol, "address": address, "decimals": decimals,
            "price_symbol": price_symbol, "kind": "token", "note": ""}


def _net(chain_id: int, rpc_url: str, native: str, native_price: str, *,
         logs_max_block_range: int = 5000, min_interval_ms: int = 200,
         tokens: list[dict[str, Any]] | None = None,
         lp_managers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "enabled": True,
        "chain_id": chain_id,
        "rpc_url": rpc_url,
        "native_symbol": native,
        "native_price_symbol": native_price,
        "min_interval_ms": min_interval_ms,
        "max_retries": 6,
        "timeout_s": 20.0,
        "logs_max_block_range": logs_max_block_range,
        "discovery_blocks": 0,
        "check_proxies": True,
        "tokens": tokens or [],
        "lp_managers": lp_managers or [],
    }


DEFAULT_NETWORKS: dict[str, dict[str, Any]] = {
    "ethereum": _net(1, "https://ethereum-rpc.publicnode.com", "ETH", "ETH", tokens=[
        _tok("USDC", "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", 6, "USDC"),
        _tok("USDT", "0xdac17f958d2ee523a2206206994597c13d831ec7", 6, "USDT"),
        _tok("WETH", "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2", 18, "ETH"),
    ]),
    "bsc": _net(56, "https://bsc-rpc.publicnode.com", "BNB", "BNB", tokens=[
        _tok("USDT", "0x55d398326f99059ff775485246999027b3197955", 18, "USDT"),
        _tok("USDC", "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d", 18, "USDC"),
        _tok("WBNB", "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c", 18, "BNB"),
        _tok("BTCB", "0x7130d2a12b9bcbfae4f2634d864a1ee1ce3ead9c", 18, "BTC"),
    ], lp_managers=[
        {"protocol": "pancakeswap_v3",
         "position_manager": "0x46a15b0b27311cedf172ab29e4f4766fbe7f4364",
         "factory": "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865", "max_positions": 50},
        {"protocol": "uniswap_v3",
         "position_manager": "0x7b8a01b39d58278b5de7e48c8449c9f4f5170613",
         "factory": "0xdb1d10011ad0ff90774d0c6bb92e5c5c8b4461f7", "max_positions": 50},
    ]),
    "base": _net(8453, "https://base-rpc.publicnode.com", "ETH", "ETH", tokens=[
        _tok("USDC", "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913", 6, "USDC"),
        _tok("WETH", "0x4200000000000000000000000000000000000006", 18, "ETH"),
    ]),
    "arbitrum": _net(42161, "https://arbitrum-one-rpc.publicnode.com", "ETH", "ETH", tokens=[
        _tok("USDC", "0xaf88d065e77c8cc2239327c5edb3a432268e5831", 6, "USDC"),
        _tok("USDT", "0xfd086bc7cd5c481dcc9c85ebe478a1c0b69fcbb9", 6, "USDT"),
        _tok("WETH", "0x82af49447d8a07e3bd95bd0d56f35241523fbab1", 18, "ETH"),
    ]),
    # Robinhood: known HTTP 429 rate limiting -> slower pacing; larger log range (VERIFY).
    "robinhood": _net(4663, "https://rpc.mainnet.chain.robinhood.com", "ETH", "ETH",
                      logs_max_block_range=30000, min_interval_ms=500, lp_managers=[
        {"protocol": "v3_compatible",
         "position_manager": "0x73991a25c818bf1f1128deaab1492d45638de0d3",
         "factory": None, "max_positions": 50},
    ]),
}

DEFAULT_WINDOW_DAYS: dict[str, int] = {
    "deposits": 90,
    "withdrawals": 90,
    "futures_income": 7,
    "earn_flexible_rewards": 30,
    "earn_locked_rewards": 30,
}
