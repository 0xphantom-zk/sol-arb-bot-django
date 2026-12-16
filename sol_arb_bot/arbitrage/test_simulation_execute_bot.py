from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT

from .management.commands.simulate_execute_bot import Command, _route_swap_hops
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
            min_amount_out=199_000_000,
        )
        second_hop = SwapHop(
            dex="raydium",
            pool_address=second_pool.pool_address,
            mint_in=middle_mint,
            mint_out=WRAPPED_SOL_MINT,
            quoted_amount_in=199_000_000,
            quoted_amount_out=110_000_000,
            pool_accounts={},
            min_amount_out=109_450_000,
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
        self.assertEqual(profit, 9_450_000)
        self.assertEqual(
            get_quote.call_args_list[0].args[2],
            trade_size_lamports,
        )
        self.assertEqual(
            get_quote.call_args_list[1].args[2],
            first_hop.min_amount_out,
        )
        self.assertEqual(
            [call.kwargs["slippage_bps"] for call in get_quote.call_args_list],
            [150, 150],
        )

    def test_chains_three_hops_using_previous_minimum_outputs(self):
        trade_size_lamports = 100_000_000
        middle_mint = Pubkey.new_unique()
        middle_2_mint = Pubkey.new_unique()
        pools = [
            SimpleNamespace(dex_type="meteora", pool_address=Pubkey.new_unique()),
            SimpleNamespace(dex_type="raydium_cpmm", pool_address=Pubkey.new_unique()),
            SimpleNamespace(dex_type="orca", pool_address=Pubkey.new_unique()),
        ]
        hops = [
            SwapHop(
                "meteora",
                pools[0].pool_address,
                WRAPPED_SOL_MINT,
                middle_mint,
                trade_size_lamports,
                200_000_000,
                {},
                198_000_000,
            ),
            SwapHop(
                "raydium_cpmm",
                pools[1].pool_address,
                middle_mint,
                middle_2_mint,
                198_000_000,
                190_000_000,
                {},
                188_000_000,
            ),
            SwapHop(
                "orca",
                pools[2].pool_address,
                middle_2_mint,
                WRAPPED_SOL_MINT,
                188_000_000,
                110_000_000,
                {},
                109_000_000,
            ),
        ]
        route = {
            "hops": 3,
            "pools": pools,
            "start_amount": 1.0,
            "start_mint": WRAPPED_SOL_MINT,
            "middle_mint": middle_mint,
            "middle_2_mint": middle_2_mint,
            "end_mint": WRAPPED_SOL_MINT,
        }

        with patch(
            "arbitrage.management.commands.simulate_execute_bot.get_quote",
            side_effect=hops,
        ) as get_quote:
            actual_hops, profit = _route_swap_hops(
                route,
                trade_size_lamports,
                slippage_bps=200,
            )

        self.assertEqual(actual_hops, hops)
        self.assertEqual(profit, 9_000_000)
        self.assertEqual(
            [call.args[2] for call in get_quote.call_args_list],
            [trade_size_lamports, hops[0].min_amount_out, hops[1].min_amount_out],
        )
        self.assertEqual(
            [call.kwargs["slippage_bps"] for call in get_quote.call_args_list],
            [200, 200, 200],
        )


class ShutdownCleanupTests(SimpleTestCase):
    def test_closes_atas_before_lookup_tables(self):
        command = Command()
        command.stdout = StringIO()
        order = []

        async def close_atas(**_kwargs):
            order.append("atas")
            return {"closed": 2, "rent_reclaimed_lamports": 100}

        async def close_alts(**_kwargs):
            order.append("alts")
            return {"closed": 1, "rent_reclaimed_lamports": 200}

        with (
            patch(
                "arbitrage.management.commands.simulate_execute_bot.close_empty_atas",
                new=close_atas,
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.close_lookup_tables",
                new=close_alts,
            ),
        ):
            async_to_sync(command._cleanup_after_interrupt)(
                rpc_url="https://rpc.invalid",
                private_key="not-used",
                alt_addresses=["some-table"],
            )

        self.assertEqual(order, ["atas", "alts"])
