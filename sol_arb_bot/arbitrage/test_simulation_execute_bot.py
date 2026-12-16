from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT

from .management.commands.simulate_execute_bot import _route_swap_hops
from .services.dex_builders import SwapHop


class RouteSwapHopInputTests(SimpleTestCase):
    def test_uses_configured_lamports_instead_of_route_start_amount(self):
        trade_size_lamports = 100_000_000
        middle_mint = Pubkey.new_unique()
        first_pool = SimpleNamespace(
            dex_type="meteora",
            pool_address=Pubkey.new_unique(),
        )
        second_pool = SimpleNamespace(
            dex_type="raydium",
            pool_address=Pubkey.new_unique(),
        )
        first_hop = SwapHop(
            dex="meteora",
            pool_address=first_pool.pool_address,
            mint_in=WRAPPED_SOL_MINT,
            mint_out=middle_mint,
            quoted_amount_in=trade_size_lamports,
            quoted_amount_out=200_000_000,
            pool_accounts={},
        )
        second_hop = SwapHop(
            dex="raydium",
            pool_address=second_pool.pool_address,
            mint_in=middle_mint,
            mint_out=WRAPPED_SOL_MINT,
            quoted_amount_in=200_000_000,
            quoted_amount_out=110_000_000,
            pool_accounts={},
        )
        route = {
            "hops": 2,
            "pools": [first_pool, second_pool],
            "start_amount": 1.0,
            "start_mint": WRAPPED_SOL_MINT,
            "middle_mint": middle_mint,
            "end_mint": WRAPPED_SOL_MINT,
        }

        with patch(
            "arbitrage.management.commands.simulate_execute_bot.get_quote",
            side_effect=[first_hop, second_hop],
        ) as get_quote:
            hops, profit = _route_swap_hops(route, trade_size_lamports)

        self.assertEqual(hops, [first_hop, second_hop])
        self.assertEqual(profit, 10_000_000)
        self.assertEqual(
            get_quote.call_args_list[0].args[2],
            trade_size_lamports,
        )
