"""Normalize public GeckoTerminal pool discovery into scanner (DEX Screener-shaped) input.

Only fields GeckoTerminal actually returned are mapped; a pool with a missing or
malformed field is skipped, never filled in. ``pool_created_at`` is the pool's
creation time from the source; it is not a price observation time.
"""

from __future__ import annotations

from datetime import datetime

TRENDING_URL = "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools"
NEW_POOLS_URL = "https://api.geckoterminal.com/api/v2/networks/solana/new_pools"
MAX_POOLS = 100


def _mint(relationships: dict, key: str) -> str:
    value = relationships[key]["data"]["id"]
    if not isinstance(value, str) or not value.startswith("solana_"):
        raise ValueError("invalid_network")
    return value[len("solana_") :]


def normalize_pools(payload: object) -> list[dict]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("invalid_gecko_pool_payload")
    out = []
    for row in payload["data"][:MAX_POOLS]:
        try:
            a = row["attributes"]
            rel = row["relationships"]
            created = datetime.fromisoformat(a["pool_created_at"].replace("Z", "+00:00"))
            if created.tzinfo is None:
                continue
            tx = a["transactions"]["h24"]
            buys, sells = tx["buys"], tx["sells"]
            if any(type(n) is not int or n < 0 for n in (buys, sells)):
                continue
            address = a["address"]
            if not isinstance(address, str):
                continue
            out.append(
                {
                    "chainId": "solana",
                    "pairAddress": address,
                    "baseToken": {"address": _mint(rel, "base_token")},
                    "quoteToken": {"address": _mint(rel, "quote_token")},
                    "dexId": rel["dex"]["data"]["id"],
                    "priceUsd": a["base_token_price_usd"],
                    "liquidity": {"usd": a["reserve_in_usd"]},
                    "volume": {"h24": a["volume_usd"]["h24"]},
                    "txns": {"h24": {"buys": buys, "sells": sells}},
                    "pairCreatedAt": int(created.timestamp() * 1000),
                }
            )
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
            continue
    return out
