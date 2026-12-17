import datetime
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase
from solders.pubkey import Pubkey
from spl.token.constants import WRAPPED_SOL_MINT

from .management.commands.simulate_execute_bot import Command, _route_swap_hops
from .services.dex_builders import SwapHop
from .services.init_setup import AtaCleanupScanError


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


    def test_invalid_minimum_output_is_a_skippable_quote_failure(self):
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
            quoted_amount_in=100_000_000,
            quoted_amount_out=200_000_000,
            pool_accounts={},
            min_amount_out=0,
        )
        route = {
            "hops": 2,
            "pools": [first_pool, second_pool],
            "start_mint": WRAPPED_SOL_MINT,
            "middle_mint": middle_mint,
            "end_mint": WRAPPED_SOL_MINT,
        }

        with patch(
            "arbitrage.management.commands.simulate_execute_bot.get_quote",
            return_value=first_hop,
        ):
            with self.assertRaisesRegex(RuntimeError, "no valid min_amount_out"):
                _route_swap_hops(route, 100_000_000)

    def test_bot_skips_invalid_minimum_output_and_continues_to_next_route(self):
        stdout, stderr = StringIO(), StringIO()
        command = Command(stdout=stdout, stderr=stderr)
        middle_mint = Pubkey.new_unique()
        pools = [
            SimpleNamespace(dex_type="meteora", pool_address=Pubkey.new_unique()),
            SimpleNamespace(dex_type="raydium", pool_address=Pubkey.new_unique()),
        ]
        route = {
            "hops": 2,
            "pools": pools,
            "start_mint": WRAPPED_SOL_MINT,
            "middle_mint": middle_mint,
            "end_mint": WRAPPED_SOL_MINT,
        }
        quotes = [
            SwapHop(
                "meteora", pools[0].pool_address, WRAPPED_SOL_MINT, middle_mint,
                100_000_000, 200_000_000, {}, 0,
            ),
            SwapHop(
                "meteora", pools[0].pool_address, WRAPPED_SOL_MINT, middle_mint,
                100_000_000, 200_000_000, {}, 199_000_000,
            ),
            SwapHop(
                "raydium", pools[1].pool_address, middle_mint, WRAPPED_SOL_MINT,
                199_000_000, 99_000_000, {}, 98_000_000,
            ),
        ]

        with (
            patch(
                "arbitrage.management.commands.simulate_execute_bot._find_candidate_routes",
                new=AsyncMock(return_value=[route, route]),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.load_wallet_and_atas",
                new=AsyncMock(return_value=(None, {})),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.get_wsol_balance",
                new=AsyncMock(return_value=100_000_000),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.get_quote",
                side_effect=quotes,
            ) as get_quote,
        ):
            async_to_sync(command._run)(
                rpc_url="https://rpc.example",
                private_key="not-used",
                alt_addresses=[],
                once=True,
                interval=1,
                limit=2,
                trade_size_lamports=100_000_000,
                slippage_bps=150,
                quote_service_url="http://localhost",
                live_enabled=False,
                min_net_profit_lamports=0,
                tip_share_bps=0,
                max_tip_lamports=1_000,
            )

        self.assertIn("Skipping route 1/2 after quote failure", stderr.getvalue())
        self.assertIn("Route 2/2:", stdout.getvalue())
        self.assertEqual(get_quote.call_count, 3)


class BundleStatusTrackingTests(SimpleTestCase):
    def test_checks_old_submitted_bundle_using_parsed_timestamp(self):
        stdout, stderr = StringIO(), StringIO()
        command = Command(stdout=stdout, stderr=stderr)
        params = {
            "client": SimpleNamespace(close=AsyncMock()),
            "payer": None,
            "wsol_ata": None,
            "instructions": [],
            "lookup_tables": [],
            "initial_wsol_lamports": 100_000_000,
            "mint_to_ata": {},
        }
        bundle_status = {
            "bundle_id": "bundle-1",
            "confirmation_status": "confirmed",
            "err": None,
            "transactions": [],
        }

        with (
            patch(
                "arbitrage.management.commands.simulate_execute_bot._find_candidate_routes",
                new=AsyncMock(return_value=[{"route": "test"}]),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.load_wallet_and_atas",
                new=AsyncMock(return_value=(None, {})),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.get_wsol_balance",
                new=AsyncMock(return_value=100_000_000),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot._route_swap_hops",
                return_value=([object()], 1_000),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.prepare_simulation_params",
                new=AsyncMock(return_value=params),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.simulate_arb_route",
                new=AsyncMock(
                    return_value={
                        "profitable": True,
                        "gross_profit_lamports": 1_000,
                        "units_consumed": 100_000,
                    }
                ),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.evaluate_and_execute_route",
                new=AsyncMock(
                    return_value={
                        "status": "SUBMITTED",
                        "reason": "accepted",
                        "bundle_id": "bundle-1",
                        "submitted_at": "2020-01-01T00:00:00+00:00",
                        "net_profit": 1_000,
                    }
                ),
            ),
            patch(
                "arbitrage.management.commands.simulate_execute_bot.check_bundle_status",
                return_value=bundle_status,
            ) as check_status,
        ):
            async_to_sync(command._run)(
                rpc_url="https://rpc.example",
                private_key="not-used",
                alt_addresses=[],
                once=True,
                interval=1,
                limit=1,
                trade_size_lamports=100_000_000,
                slippage_bps=150,
                quote_service_url="http://localhost",
                live_enabled=True,
                min_net_profit_lamports=0,
                tip_share_bps=0,
                max_tip_lamports=1_000,
            )

        check_status.assert_called_once_with("bundle-1")
        self.assertIn("confirmation_status=confirmed", stdout.getvalue())
        params["client"].close.assert_awaited_once()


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


class PeriodicAtaCleanupTests(SimpleTestCase):
    def test_scan_failure_is_logged_and_does_not_escape_cleanup(self):
        command = Command(stdout=StringIO(), stderr=StringIO())
        cleanup_error = AtaCleanupScanError(
            "Token-account scan failed after 3 RPC attempts."
        )

        with patch(
            "arbitrage.management.commands.simulate_execute_bot.close_empty_atas",
            new=AsyncMock(side_effect=cleanup_error),
        ) as close_empty_atas:
            async_to_sync(command._cleanup_periodic_atas)(
                rpc_url="https://rpc.example",
                private_key="not-used",
            )

        close_empty_atas.assert_awaited_once()
        self.assertIn("will retry next cycle", command.stderr.getvalue())
        self.assertEqual(command.stdout.getvalue(), "")
