from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from .fetchers.orca import OrcaFetcher
from .fetchers.raydium import RaydiumFetcher, normalize_raydium_dex
from .models import LiquidityPool


class OrcaFetcherTests(SimpleTestCase):
    def test_numeric_string_fields_are_converted_before_division(self):
        fetcher = OrcaFetcher()
        item = {
            "poolType": "whirlpool",
            "sqrtPrice": str(2**64),
            "tokenA": {"decimals": 6},
            "tokenB": {"decimals": 9},
            "tvlUsdc": "10000",
            "stats": {"24h": {"volume": "100"}},
            "feeRate": "3000",
        }

        with (
            patch.object(fetcher, "get_json", return_value={"data": [item]}),
            patch("pools.fetchers.orca.min_tvl", 0),
            patch("pools.fetchers.orca.min_volume_24h", 0),
        ):
            pools = fetcher.fetch_pools()

        self.assertAlmostEqual(pools[0]["price"], 0.001)
        self.assertEqual(pools[0]["fee_bps"], 0.3)


class RaydiumDexTypeTests(SimpleTestCase):
    def test_unsupported_pool_type_returns_none(self):
        self.assertIsNone(normalize_raydium_dex(["Stable"]))

    def test_skips_pool_with_null_price_field_and_keeps_valid_pools(self):
        fetcher = RaydiumFetcher()
        base_item = {
            "pooltype": ["Clmm"],
            "mintA": {"decimals": 6},
            "mintB": {"decimals": 6},
            "tvl": "10000",
            "day": {"volume": "100"},
            "sqrtPrice": str(2**64),
            "feeRate": "0.0025",
        }
        items = [
            {**base_item, "id": "missing-price", "sqrtPrice": None},
            {**base_item, "id": "missing-fee", "feeRate": None},
            {**base_item, "id": "valid-pool"},
        ]

        with (
            patch.object(
                fetcher,
                "get_json",
                return_value={"success": True, "data": {"data": items}},
            ),
            patch("pools.fetchers.raydium.min_tvl", 0),
            patch("pools.fetchers.raydium.min_volume_24h", 0),
            self.assertLogs("pools.fetchers.raydium", level="WARNING") as logs,
        ):
            pools = fetcher.fetch_pools()

        self.assertEqual([pool["pool_address"] for pool in pools], ["valid-pool"])
        self.assertEqual(len(logs.output), 2)


class PoolIndexDexTypeTests(TestCase):
    def test_displays_pool_dex_type(self):
        LiquidityPool.objects.create(
            dex="RAYDIUM",
            dex_type="raydium_clmm",
            pool_address="pool-1",
            pair_name="SOL/USDC",
            token_a_mint="mint-a",
            token_b_mint="mint-b",
        )

        response = self.client.get("/pools/")

        self.assertContains(response, "DEX Type")
        self.assertContains(response, "raydium_clmm")
