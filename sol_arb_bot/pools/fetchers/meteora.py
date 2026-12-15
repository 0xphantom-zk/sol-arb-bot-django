import os
import time
from decimal import Decimal

from dotenv import load_dotenv

from .base import BaseDexFetcher, register_dex

load_dotenv()  # Load environment variables from .env file

from arbitrage.quote_accounts.examples.get_meteora_active_bin_price import (
    get_meteora_active_bin_price,
)
from dotenv import load_dotenv

load_dotenv()

min_tvl = float(os.getenv("MIN_TVL", 5000))
min_volume_24h = float(os.getenv("MIN_VOLUME_24H", 5000))  # was 0
max_price_deviation = float(os.getenv("METEORA_MAX_PRICE_DEVIATION", 0.05))  # 5%
min_active_liq_usd = float(os.getenv("METEORA_MIN_ACTIVE_LIQ_USD", 1000))


@register_dex("METEORA")
class MeteoraFetcher(BaseDexFetcher):
    dex_name = "METEORA"
    api_url = "https://dlmm.datapi.meteora.ag/pools"

    def _is_usable(self, item: dict) -> bool:
        # 1. blacklist
        if item.get("is_blacklisted"):
            return False

        # 2. pool active amounts (raw)
        amount_x = Decimal(str(item.get("token_x_amount", "0")))
        amount_y = Decimal(str(item.get("token_y_amount", "0")))
        if amount_x <= 0 or amount_y <= 0:
            return False

        # 3. price deviation vs token oracle/market prices
        current_price = item.get("current_price")
        token_x = item.get("token_x", {})
        token_y = item.get("token_y", {})
        px = token_x.get("price")
        py = token_y.get("price")
        if not current_price or not px or not py or py == 0:
            return False

        market_price = float(px) / float(py)
        deviation = abs(float(current_price) - market_price) / market_price
        if deviation > max_price_deviation:
            return False

        # 4. active liquidity in USD (approx)
        liq_x_usd = float(amount_x) * float(px)
        liq_y_usd = float(amount_y) * float(py)
        if liq_x_usd < min_active_liq_usd and liq_y_usd < min_active_liq_usd:
            return False

        return True

    def fetch_pools(self):
        payload = self.get_json(
            {
                "page": 1,
                "page_size": 1000,
                "sort_by": "tvl:desc",
            }
        )
        items = payload.get("data", []) if isinstance(payload, dict) else payload
        results = []

        for item in items:
            dex_type = "meteora"
            vol = item.get("volume", {})
            vol_24h = (
                vol.get("24h", 0.0)
                if isinstance(vol, dict)
                else item.get("trade_volume_24h", 0.0)
            )
            tvl = float(item.get("tvl") or item.get("liquidity") or 0.0)

            # Fast filters BEFORE making any HTTP request
            if tvl < min_tvl or vol_24h < min_volume_24h:
                continue
            if not self._is_usable(item):
                continue

            token_a = item.get("token_x", {})
            token_b = item.get("token_y", {})
            poolconfig = item.get("pool_config", {})
            fee_bps = poolconfig.get("base_fee_pct", 0) + poolconfig.get(
                "dynamic_fee_pct", 0
            )

            started_at = time.perf_counter()
            try:
                total_price = get_meteora_active_bin_price(item.get("address"))
            except TimeoutError:
                elapsed = time.perf_counter() - started_at
                print(
                    f"Meteora active bin price lookup for {item.get('address')} "
                    f"timed out after {elapsed:.3f} seconds; skipping pool"
                )
                continue
            elapsed = time.perf_counter() - started_at
            print(
                f"Meteora active bin price lookup for {item.get('address')} "
                f"took {elapsed:.3f} seconds"
            )
            price = str(float(total_price["active_bin_price"]))

            results.append(
                {
                    "dex": self.dex_name,
                    "dex_type": dex_type,
                    "pool_address": item.get("address", ""),
                    "pair_name": f"{token_a.get('symbol', '?')}/{token_b.get('symbol', '?')}",
                    "token_a_mint": token_a.get("address", ""),
                    "token_b_mint": token_b.get("address", ""),
                    "price": price,
                    "tvl": tvl,
                    "volume_24h": float(vol_24h or 0.0),
                    "fee_bps": (float(fee_bps)) if fee_bps is not None else 0,
                }
            )
        return results
