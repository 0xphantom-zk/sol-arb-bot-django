from django.test import SimpleTestCase, TestCase

from .fetchers.raydium import normalize_raydium_dex
from .models import LiquidityPool


class RaydiumDexTypeTests(SimpleTestCase):
    def test_unsupported_pool_type_returns_none(self):
        self.assertIsNone(normalize_raydium_dex(["Stable"]))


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
