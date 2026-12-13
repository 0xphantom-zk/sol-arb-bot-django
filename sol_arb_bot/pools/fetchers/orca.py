import _osx_support
import os
from decimal import Decimal, localcontext

from dotenv import load_dotenv

from .base import BaseDexFetcher, register_dex

load_dotenv()  # Load environment variables from .env file
min_tvl = float(os.getenv("MIN_TVL", 5000))  # Default to $5,000 if not set
min_volume_24h = float(os.getenv("MIN_VOLUME_24H", 0))  # Default to $25,000 if not set


@register_dex("ORCA")
class OrcaFetcher(BaseDexFetcher):
    dex_name = "ORCA"
    api_url = "https://api.orca.so/v2/solana/pools"

    def fetch_pools(self):
        payload = self.get_json(
            {
                "size": 1000,  # Maximum pools per request
                "sortBy": "tvl",  # Sort by TVL
                "sortDirection": "desc",  # Descending order
                "stats": "24h",  # Hydrate only 24h stats to reduce response size
            }
        )
        results = []
        for item in payload.get("data", []):
            dex_type = "orca"  # Assuming all items are from Orca, adjust if needed
            pooltype = item.get("poolType", "").lower()
            if pooltype != "whirlpool":
                continue  # Skip non-whirlpool pools
            tok_a = item.get("tokenA", {})
            tok_b = item.get("tokenB", {})
            stats_24h = item.get("stats", {}).get("24h", {})
            tvl = float(item.get("tvlUsdc") or item.get("tvl") or 0.0)
            price = float(item.get("price") or 0.0)
            if price == 0.0:
                continue  # Skip pools with zero price to avoid division by zero
            volume_24h = float(stats_24h.get("volume") or 0.0)
            if (
                tvl < min_tvl or volume_24h < min_volume_24h
            ):  # Filter out pools with TVL less than $5,000 and 24h volume less than $25,000
                continue
            results.append(
                {
                    "dex": self.dex_name,
                    "dex_type": dex_type,
                    "pool_address": item.get("address", ""),
                    "pair_name": f"{tok_a.get('symbol', '?')}/{tok_b.get('symbol', '?')}",
                    "token_a_mint": tok_a.get("address", ""),
                    "token_b_mint": tok_b.get("address", ""),
                    "price": price,
                    "tvl": tvl,
                    "volume_24h": volume_24h,
                    "fee_bps": float(item.get("feeRate")) / 10000,
                }
            )
        return results
