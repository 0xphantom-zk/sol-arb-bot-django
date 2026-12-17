import asyncio
import datetime
import os
from typing import Any

import httpx
from asgiref.sync import sync_to_async
from django.core.management.base import BaseCommand, CommandError
from dotenv import load_dotenv
from solana.exceptions import SolanaRpcException

from arbitrage.quote_accounts.examples.get_swaphop import QuoteLiquidityError, get_quote
from arbitrage.routes import find_three_hop_routes, find_two_hop_routes
from arbitrage.services.dex_builders import SwapHop
from arbitrage.services.init_setup import (
    AtaCleanupScanError,
    InsufficientWsolBalanceError,
    close_empty_atas,
    get_wsol_balance,
    load_wallet_and_atas,
    prepare_simulation_params,
)
from arbitrage.services.jito_bundle import (
    check_bundle_status,
    evaluate_and_execute_route,
)
from arbitrage.services.lookup_tables import close_lookup_tables
from arbitrage.services.simulate_execute import simulate_arb_route

load_dotenv()

default_route_slippage_bps = int(os.getenv("DEFAULT_ROUTE_SLIPPAGE_BPS", "150"))


@sync_to_async
def _find_candidate_routes(limit: int) -> list[dict[str, Any]]:
    routes = find_two_hop_routes(limit=limit) + find_three_hop_routes(limit=limit)
    routes.sort(key=lambda route: route.get("difference", 0), reverse=True)
    return [route for route in routes if route.get("difference") > 0.03]


def _minimum_output(hop: SwapHop) -> int:
    if (
        hop.min_amount_out is None
        or not 0 < hop.min_amount_out <= hop.quoted_amount_out
    ):
        raise RuntimeError(f"Quote for {hop.pool_address} has no valid min_amount_out.")
    return hop.min_amount_out


def _route_swap_hops(
    route: dict[str, Any],
    trade_size_lamports: int,
    slippage_bps: int = default_route_slippage_bps,
) -> tuple[list[SwapHop], int]:

    swap_hops = []
    if route.get("hops") == 2:
        first_pool = route.get("pools")[0]
        second_pool = route.get("pools")[1]

        first_swap_hops = get_quote(
            first_pool.dex_type,
            first_pool.pool_address,
            trade_size_lamports,
            route.get("start_mint"),
            route.get("middle_mint"),
            slippage_bps=slippage_bps,
        )
        second_swap_hops = get_quote(
            second_pool.dex_type,
            second_pool.pool_address,
            _minimum_output(first_swap_hops),
            route.get("middle_mint"),
            route.get("end_mint"),
            slippage_bps=slippage_bps,
        )
        profit = _minimum_output(second_swap_hops) - first_swap_hops.quoted_amount_in
        if profit <= 0:
            return [], profit
        swap_hops = [first_swap_hops, second_swap_hops]
    elif route.get("hops") == 3:
        first_pool = route.get("pools")[0]
        second_pool = route.get("pools")[1]
        third_pool = route.get("pools")[2]

        first_swap_hops = get_quote(
            first_pool.dex_type,
            first_pool.pool_address,
            trade_size_lamports,
            route.get("start_mint"),
            route.get("middle_mint"),
            slippage_bps=slippage_bps,
        )
        second_swap_hops = get_quote(
            second_pool.dex_type,
            second_pool.pool_address,
            _minimum_output(first_swap_hops),
            route.get("middle_mint"),
            route.get("middle_2_mint"),
            slippage_bps=slippage_bps,
        )
        third_swap_hops = get_quote(
            third_pool.dex_type,
            third_pool.pool_address,
            _minimum_output(second_swap_hops),
            route.get("middle_2_mint"),
            route.get("end_mint"),
            slippage_bps=slippage_bps,
        )
        profit = _minimum_output(third_swap_hops) - first_swap_hops.quoted_amount_in
        if profit <= 0:
            return [], profit
        swap_hops = [first_swap_hops, second_swap_hops, third_swap_hops]

    if not all(isinstance(hop, SwapHop) for hop in swap_hops):
        raise CommandError(
            "Each route's 'swap_hops' value must contain dex_builders.SwapHop objects."
        )
    return swap_hops, profit


class Command(BaseCommand):
    help = "Continuously simulate routes; optionally submit profitable routes to Jito."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once", action="store_true", help="Process one route scan."
        )
        parser.add_argument(
            "--live",
            action="store_true",
            help="Allow Jito submission (also requires BOT_ENABLE_LIVE_EXECUTION=true).",
        )
        parser.add_argument("--interval", type=float, default=10)
        parser.add_argument("--limit", type=int, default=10)
        parser.add_argument(
            "--trade-size-lamports",
            type=int,
            default=int(os.getenv("TRADE_SIZE_LAMPORTS", "1000000000")),
            help="Input size per route in lamports (default: 0.1 SOL).",
        )
        parser.add_argument(
            "--slippage-bps",
            type=int,
            default=default_route_slippage_bps,
            help="Per-hop slippage tolerance in basis points (default: 150 = 1.5%).",
        )
        parser.add_argument(
            "--min-net-profit-lamports",
            type=int,
            default=int(os.getenv("MIN_NET_PROFIT_LAMPORTS", "10000")),
        )
        parser.add_argument(
            "--tip-share-bps",
            type=int,
            default=int(os.getenv("JITO_TIP_SHARE_BPS", "4000")),
        )
        parser.add_argument(
            "--max-tip-lamports",
            type=int,
            default=int(os.getenv("JITO_MAX_TIP_LAMPORTS", "5000000")),
        )

    def handle(self, *args, **options):
        load_dotenv()
        rpc_url = os.getenv("SOLANA_RPC_URL", "").strip()
        private_key = os.getenv("BOT_PRIVATE_KEY_BASE58", "").strip()
        if not rpc_url:
            raise CommandError("SOLANA_RPC_URL must be set.")
        if not private_key:
            raise CommandError("BOT_PRIVATE_KEY_BASE58 must be set.")
        if options["interval"] <= 0 or options["limit"] <= 0:
            raise CommandError("--interval and --limit must be positive.")
        if options["trade_size_lamports"] <= 0:
            raise CommandError("--trade-size-lamports must be positive.")
        if not 0 <= options["slippage_bps"] <= 10_000:
            raise CommandError("--slippage-bps must be between 0 and 10000.")
        if options["min_net_profit_lamports"] < 0:
            raise CommandError("--min-net-profit-lamports cannot be negative.")
        if not 0 <= options["tip_share_bps"] <= 10_000:
            raise CommandError("--tip-share-bps must be between 0 and 10000.")
        if options["max_tip_lamports"] < 1_000:
            raise CommandError("--max-tip-lamports must be at least 1000.")

        live_enabled = options["live"]
        if live_enabled and os.getenv(
            "BOT_ENABLE_LIVE_EXECUTION", ""
        ).strip().lower() not in {"1", "true", "yes"}:
            raise CommandError(
                "Live execution requires BOT_ENABLE_LIVE_EXECUTION=true as well as --live."
            )

        alt_addresses = [
            address.strip()
            for address in os.getenv("BOT_ALT_ADDRESS", "").split(",")
            if address.strip()
        ]
        try:
            asyncio.run(
                self._run(
                    rpc_url=rpc_url,
                    private_key=private_key,
                    alt_addresses=alt_addresses,
                    once=options["once"],
                    interval=options["interval"],
                    limit=options["limit"],
                    trade_size_lamports=options["trade_size_lamports"],
                    slippage_bps=options["slippage_bps"],
                    quote_service_url=(
                        os.getenv("QUOTE_SERVICE_URL", "").strip()
                        or "http://127.0.0.1:8090"
                    ).rstrip("/"),
                    live_enabled=live_enabled,
                    min_net_profit_lamports=options["min_net_profit_lamports"],
                    tip_share_bps=options["tip_share_bps"],
                    max_tip_lamports=options["max_tip_lamports"],
                )
            )
        except KeyboardInterrupt:
            self.stdout.write(
                self.style.WARNING(
                    "Ctrl+C received. Cleaning up empty token accounts and lookup tables."
                )
            )
            try:
                asyncio.run(
                    self._cleanup_after_interrupt(
                        rpc_url=rpc_url,
                        private_key=private_key,
                        alt_addresses=alt_addresses,
                    )
                )
            except Exception as exc:
                self.stderr.write(
                    self.style.ERROR(f"Shutdown cleanup did not complete: {exc}")
                )
                raise CommandError("Shutdown cleanup did not complete.") from exc
            self.stdout.write("Simulation bot stopped after cleanup.")

    async def _cleanup_after_interrupt(
        self,
        *,
        rpc_url: str,
        private_key: str,
        alt_addresses: list[str],
    ) -> None:
        ata_cleanup = await close_empty_atas(
            rpc_url=rpc_url,
            private_key_base58=private_key,
        )
        self.stdout.write(self.style.SUCCESS(f"ATA cleanup: {ata_cleanup}"))

        if alt_addresses:
            self.stdout.write(
                "Closing configured lookup tables. Active tables may require "
                "a cooldown of several minutes before rent can be reclaimed."
            )
        alt_cleanup = await close_lookup_tables(
            rpc_url=rpc_url,
            private_key_base58=private_key,
            alt_addresses=alt_addresses,
        )
        self.stdout.write(self.style.SUCCESS(f"ALT cleanup: {alt_cleanup}"))

    async def _cleanup_periodic_atas(
        self,
        *,
        rpc_url: str,
        private_key: str,
    ) -> None:
        try:
            cleanup = await close_empty_atas(
                rpc_url=rpc_url,
                private_key_base58=private_key,
            )
        except AtaCleanupScanError as exc:
            self.stderr.write(
                self.style.WARNING(f"ATA cleanup skipped; will retry next cycle: {exc}")
            )
            return
        self.stdout.write(self.style.SUCCESS(f"ATA cleanup: {cleanup}"))

    async def exception_insufficient_WSOL_balance(
        self, *, bundle_results, rpc_url, private_key, alt_addresses, wsol_balance
    ) -> None:
        for each_bundle in bundle_results.copy():
            bundle_status = check_bundle_status(each_bundle["bundle_id"])
            if bundle_status is None:
                self.stdout.write(
                    f"Bundle {each_bundle['bundle_id']} is not visible yet; will check again."
                )
                continue
            self.stdout.write(
                f"Bundle {bundle_status['bundle_id']} submitted_at={each_bundle['submitted_at']}: "
                f"net_profit={each_bundle['net_profit']} "
                f"confirmation_status={bundle_status['confirmation_status']}"
                f" err={bundle_status['err']}"
                f"transactions={bundle_status['transactions']}"
            )
        try:
            asyncio.run(
                self._cleanup_after_interrupt(
                    rpc_url=rpc_url,
                    private_key=private_key,
                    alt_addresses=alt_addresses,
                )
            )
        except Exception as exc:
            self.stderr.write(
                self.style.ERROR(f"Shutdown cleanup did not complete: {exc}")
            )
        self.stderr.write(
            self.style.ERROR(f"Insufficient WSOL balance: {wsol_balance} lamports")
        )

    async def _run(
        self,
        *,
        rpc_url: str,
        private_key: str,
        alt_addresses: list[str],
        once: bool,
        interval: float,
        limit: int,
        trade_size_lamports: int,
        slippage_bps: int,
        quote_service_url: str,
        live_enabled: bool,
        min_net_profit_lamports: int,
        tip_share_bps: int,
        max_tip_lamports: int,
    ) -> None:
        quote_http_client = httpx.AsyncClient(timeout=4.0)
        execution_http_client = httpx.AsyncClient(timeout=8.0) if live_enabled else None
        bundle_results = []
        try:
            while True:
                routes = await _find_candidate_routes(limit * 10)
                # create all mint atas for all routes
                if routes:
                    try:
                        wsol_balance = await get_wsol_balance(rpc_url, private_key)
                        if wsol_balance < 0.0001 * 10**9:
                            await self.exception_insufficient_WSOL_balance(
                                bundle_results=bundle_results,
                                rpc_url=rpc_url,
                                private_key=private_key,
                                alt_addresses=alt_addresses,
                                wsol_balance=wsol_balance,
                            )
                            break
                        _, mint_to_ata = await load_wallet_and_atas(
                            rpc_url=rpc_url,
                            private_key_base58=private_key,
                            routes=routes,
                        )
                    except Exception as exc:
                        self.stderr.write(self.style.ERROR(f"ATA setup failed: {exc}"))
                        raise
                    else:
                        self.stdout.write(
                            self.style.SUCCESS(
                                f"ATA setup succeeded: {len(mint_to_ata)} accounts ready "
                                f"for {len(routes)} routes."
                            )
                        )

                if not routes:
                    self.stdout.write("No candidate routes found.")
                    await asyncio.sleep(1)
                    continue
                else:
                    for index, route in enumerate(routes, start=1):
                        try:
                            # get the current wsol balance for the payer account
                            wsol_balance = await get_wsol_balance(rpc_url, private_key)
                            if wsol_balance < 0.0001 * 10**9:
                                await self.exception_insufficient_WSOL_balance(
                                    bundle_results=bundle_results,
                                    rpc_url=rpc_url,
                                    private_key=private_key,
                                    alt_addresses=alt_addresses,
                                    wsol_balance=wsol_balance,
                                )
                                break
                            trade_lamports = min(trade_size_lamports, wsol_balance)
                            swap_hops, profit = await sync_to_async(_route_swap_hops)(
                                route,
                                trade_lamports,
                                slippage_bps,
                            )
                        except QuoteLiquidityError as exc:
                            self.stderr.write(
                                f"Skipping route {index}/{len(routes)}: {exc}"
                            )
                            continue
                        except RuntimeError as exc:
                            self.stderr.write(
                                f"Skipping route {index}/{len(routes)} after quote failure: {exc}"
                            )
                            continue
                        if swap_hops == []:
                            self.stdout.write(
                                f"Route {index}/{len(routes)}: "
                                f"profit={profit} lamports, loss profit,so update skipping."
                            )
                            continue
                        else:
                            self.stdout.write(
                                f"Route {index}/{len(routes)}: "
                                f"profit={profit} lamports, hops={len(swap_hops)}"
                            )
                        try:
                            params = await prepare_simulation_params(
                                rpc_url=rpc_url,
                                private_key_base58=private_key,
                                alt_addresses=alt_addresses,
                                swap_hops=swap_hops,
                                min_final_wsol_out=1,
                            )
                        except InsufficientWsolBalanceError as exc:
                            self.stderr.write(
                                f"Skipping route {index}/{len(routes)}: {exc}"
                            )
                            continue
                        except SolanaRpcException as exc:
                            self.stderr.write(
                                f"Skipping route {index}/{len(routes)}: "
                                f"RPC setup request failed: {exc}"
                            )
                            continue
                        try:
                            try:
                                result = await simulate_arb_route(
                                    client=params["client"],
                                    payer=params["payer"],
                                    wsol_ata=params["wsol_ata"],
                                    instructions=params["instructions"],
                                    lookup_tables=params["lookup_tables"],
                                    initial_wsol_lamports=params[
                                        "initial_wsol_lamports"
                                    ],
                                    mint_to_ata=params["mint_to_ata"],
                                )
                            except SolanaRpcException as exc:
                                self.stderr.write(
                                    f"Skipping route {index}/{len(routes)}: "
                                    f"RPC simulation request failed: {exc}"
                                )
                                continue
                            self.stdout.write(
                                f"Route {index}/{len(routes)}: "
                                f"gross_profit={result.get('gross_profit_lamports', 0)} "
                                f"lamports, units={result.get('units_consumed', 0)}"
                            )
                            if result.get("error"):
                                self.stderr.write(
                                    f"Simulation error: {result['error']}"
                                )
                                for log in result.get("logs", []):
                                    self.stderr.write(str(log))
                                continue

                            if not live_enabled or not result.get("profitable"):
                                continue

                            if execution_http_client is None:
                                raise RuntimeError(
                                    "HTTP client is unavailable for live execution."
                                )
                            execution = await evaluate_and_execute_route(
                                rpc_client=params["client"],
                                http_client=execution_http_client,
                                payer=params["payer"],
                                hops=swap_hops,
                                wsol_ata=params["wsol_ata"],
                                mint_to_ata=params["mint_to_ata"],
                                pre_trade_wsol_lamports=params["initial_wsol_lamports"],
                                lookup_tables=params["lookup_tables"],
                                min_net_profit_lamports=min_net_profit_lamports,
                                tip_share_bps=tip_share_bps,
                                max_tip_lamports=max_tip_lamports,
                                live_execution_enabled=True,
                            )
                            self.stdout.write(
                                f"Jito status={execution['status']}: "
                                f"{execution.get('bundle_id')}"
                            )
                            if execution["status"] == "SUBMITTED":
                                bundle_results.append(
                                    {
                                        "bundle_id": execution["bundle_id"],
                                        "submitted_at": datetime.datetime.fromisoformat(
                                            execution["submitted_at"]
                                        ),
                                        "net_profit": execution.get("net_profit"),
                                    }
                                )
                                now_time = datetime.datetime.now().astimezone()
                                for each_bundle in bundle_results.copy():
                                    if (
                                        now_time - each_bundle["submitted_at"]
                                    ).total_seconds() > 300:
                                        bundle_status = check_bundle_status(
                                            each_bundle["bundle_id"]
                                        )
                                        if bundle_status is None:
                                            self.stdout.write(
                                                f"Bundle {each_bundle['bundle_id']} "
                                                "is not visible yet; will check again."
                                            )
                                            continue
                                        self.stdout.write(
                                            f"Bundle {bundle_status['bundle_id']} "
                                            f"submitted_at={each_bundle['submitted_at']}: "
                                            f"net_profit={each_bundle['net_profit']} "
                                            f"confirmation_status={bundle_status['confirmation_status']}"
                                            f" err={bundle_status['err']}"
                                            f"transactions={bundle_status['transactions']}"
                                        )
                                        bundle_results.remove(each_bundle)
                        finally:
                            await params["client"].close()

                if once:
                    return
                await asyncio.sleep(interval)

                await self._cleanup_periodic_atas(
                    rpc_url=rpc_url,
                    private_key=private_key,
                )
        finally:
            await quote_http_client.aclose()
            if execution_http_client is not None:
                await execution_http_client.aclose()
