import logging
import os

from dotenv import load_dotenv

from .base import BaseDexFetcher, register_dex

logger = logging.getLogger(__name__)

load_dotenv()  # Load environment variables from .env file
min_tvl = float(os.getenv("MIN_TVL", 5000))  # Default
min_volume_24h = float(os.getenv("MIN_VOLUME_24H", 0))  # Default


@register_dex("RAYDIUM")
class RaydiumFetcher(BaseDexFetcher):
    dex_name = "RAYDIUM"
    api_url = "https://api-v3.raydium.io/pools/info/list"

    def fetch_pools(self):
        payload = self.get_json(
            {
                "poolType": "all",
                "poolSortField": "liquidity",
                "sortType": "desc",
                "pageSize": 1000,
                "page": 1,
            }
        )
        results = []
        if payload.get("success"):
            for item in payload.get("data", {}).get("data", []):
                mint_a = item.get("mintA", {})
                mint_b = item.get("mintB", {})
                tvl = float(item.get("tvl") or 0.0)
                volume_24h = float(item.get("day", {}).get("volume") or 0.0)
                pooltype = item.get("pooltype", [])
                dex_type = normalize_raydium_dex(pooltype)
                if dex_type is None:
                    continue
                fee_rate = _read_float(item, "feeRate")
                if fee_rate is None:
                    continue
                price = _read_float(item, "price")
                if price is None:
                    continue
                if (
                    tvl < min_tvl or volume_24h < min_volume_24h
                ):  # Filter out pools with TVL less than $5,000 and 24h volume less than $0
                    continue
                results.append(
                    {
                        "dex": self.dex_name,
                        "dex_type": dex_type,
                        "pool_address": item["id"],
                        "pair_name": f"{mint_a.get('symbol', '?')}/{mint_b.get('symbol', '?')}",
                        "token_a_mint": mint_a.get("address", ""),
                        "token_b_mint": mint_b.get("address", ""),
                        "price": price,
                        "tvl": tvl,
                        "volume_24h": volume_24h,
                        "fee_bps": fee_rate * 100,
                    }
                )
        return results


def _read_float(item, field):
    try:
        return float(item.get(field))
    except (TypeError, ValueError):
        logger.warning(
            "Skipping Raydium pool %s: %s is missing or invalid",
            item.get("id", "<unknown>"),
            field,
        )
        return None


def normalize_raydium_dex(pooltype: list[str]) -> str | None:
    """Maps Raydium API `pooltype` list to the internal SwapHop.dex identifier."""
    types = set(pooltype)
    if "Clmm" in types:
        return "raydium_clmm"
    if "Cpmm" in types:
        return "raydium_cpmm"
    if "Amm" in types and "OpenBookMarket" in types:
        return "raydium_amm_v4"
    return None
