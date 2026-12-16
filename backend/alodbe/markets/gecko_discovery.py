"""Normalize public GeckoTerminal pool discovery into scanner input."""
from datetime import datetime, timezone

TRENDING_URL = "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools"
NEW_POOLS_URL = "https://api.geckoterminal.com/api/v2/networks/solana/new_pools"


def normalize_pools(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("invalid_gecko_pool_payload")
    out = []
    for row in payload["data"][:100]:
        try:
            a = row["attributes"]
            rel = row["relationships"]
            def mint(key):
                value = rel[key]["data"]["id"]
                if not isinstance(value, str) or not value.startswith("solana_"):
                    raise ValueError("invalid_network")
                return value[len("solana_"):]
            created = datetime.fromisoformat(a["pool_created_at"].replace("Z", "+00:00"))
            if created.tzinfo is None:
                continue
            tx = a["transactions"]["h24"]
            buys, sells = tx["buys"], tx["sells"]
            if any(type(n) is not int or n < 0 for n in (buys, sells)):
                continue
            out.append({
                "chainId": "solana",
                "pairAddress": a["address"],
                "baseToken": {"address": mint("base_token")},
                "quoteToken": {"address": mint("quote_token")},
                "dexId": rel["dex"]["data"]["id"],
                "priceUsd": a["base_token_price_usd"],
                "liquidity": {"usd": a["reserve_in_usd"]},
                "volume": {"h24": a["volume_usd"]["h24"]},
                "txns": {"h24": {"buys": buys, "sells": sells}},
                "pairCreatedAt": int(created.timestamp() * 1000),
            })
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
            continue
    return out
