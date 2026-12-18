import asyncio
import datetime
import json
import os
from typing import Any

import httpx
from asgiref.sync import sync_to_async
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from dotenv import load_dotenv
from solana.exceptions import SolanaRpcException
from solders.keypair import Keypair

from arbitrage.models import JitoBundleResult, WalletTradingLog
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

default_route_slippage_bps = int(os.getenv("DEFAULT_ROUTE_SLIPPAGE_BPS", "100"))
# Extra haircut when sizing hop N+1 from hop N's min_out. Needed because some DEX
# quotes (notably Raydium CPMM) can be ~1-2% optimistic vs on-chain simulation.
default_chain_haircut_bps = int(os.getenv("CHAIN_INPUT_HAIRCUT_BPS", "0"))

# #region agent log
_DEBUG_LOG_PATH = (
    "/media/aaa/172D7D64B2A25EB9/KoDaeUng Data/sol-arb-bot-django/"
    ".cursor/debug-690b53.log"
)


def _agent_debug_log(
    hypothesis_id: str,
    location: str,
    message: str,
    data: dict[str, Any],
    run_id: str = "pre-fix",
) -> None:
    try:
        payload = {
            "sessionId": "690b53",
            "runId": run_id,
            "hypothesisId": hypothesis_id,
            "location": location,
            "message": message,
            "data": data,
            "timestamp": int(datetime.datetime.now().timestamp() * 1000),
        }
        with open(_DEBUG_LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, default=str) + "\n")
    except Exception:
        pass


# #endregion


@sync_to_async
def _find_candidate_routes(limit: int) -> list[dict[str, Any]]:
    routes = find_two_hop_routes(limit=limit) + find_three_hop_routes(limit=limit)
    routes.sort(key=lambda route: route.get("difference", 0), reverse=True)
    return [route for route in routes if route.get("difference") > 0.0]


def _serialize_err(err: Any) -> str:
    if err is None:
        return ""
    if isinstance(err, str):
        return err
    try:
        return json.dumps(err)
    except TypeError:
        return str(err)


@sync_to_async
def _save_submitted_bundle(
    *,
    bundle_id: str,
    submitted_at: datetime.datetime,
    execution: dict[str, Any],
    hops: int | None,
) -> None:
    JitoBundleResult.objects.update_or_create(
        bundle_id=bundle_id,
        defaults={
            "submitted_at": submitted_at,
            "status": execution.get("status", "SUBMITTED"),
            "net_profit": execution.get("net_profit"),
            "gross_profit": execution.get("gross_profit"),
            "jito_tip": execution.get("jito_tip"),
            "transaction_fee": execution.get("transaction_fee"),
            "units_consumed": execution.get("units_consumed"),
            "hops": hops,
            "reason": execution.get("reason") or "",
        },
    )


@sync_to_async
def _update_bundle_confirmation(
    *,
    bundle_id: str,
    confirmation_status: str | None,
    err: Any,
    transactions: Any,
    slot: Any,
) -> None:
    JitoBundleResult.objects.filter(bundle_id=bundle_id).update(
        confirmation_status=confirmation_status or "",
        err=_serialize_err(err),
        transactions=transactions if isinstance(transactions, list) else [],
        slot=slot,
        checked_at=timezone.now(),
    )


@sync_to_async
def _load_pending_bundles() -> list[dict[str, Any]]:
    pending = JitoBundleResult.objects.filter(confirmation_status="").order_by(
        "submitted_at"
    )
    return [
        {
            "bundle_id": row.bundle_id,
            "submitted_at": row.submitted_at,
            "net_profit": row.net_profit,
        }
        for row in pending
    ]


def _route_summary(route: dict[str, Any]) -> str:
    hops = route.get("hops")
    if hops == 2:
        return f"WSOL → {route.get('middle_mint')} → WSOL"
    if hops == 3:
        return (
            f"WSOL → {route.get('middle_mint')} → {route.get('middle_2_mint')} → WSOL"
        )
    return f"{hops}-hop route"


def _route_detail(route: dict[str, Any], swap_hops: list[SwapHop]) -> dict[str, Any]:
    pools = []
    for pool in route.get("pools") or []:
        pools.append(
            {
                "dex": getattr(pool, "dex", ""),
                "dex_type": getattr(pool, "dex_type", ""),
                "pair_name": getattr(pool, "pair_name", ""),
                "pool_address": getattr(pool, "pool_address", ""),
            }
        )
    hop_details = [
        {
            "pool_address": str(hop.pool_address),
            "dex": hop.dex,
            "mint_in": str(hop.mint_in),
            "mint_out": str(hop.mint_out),
            "amount_in": hop.quoted_amount_in,
            "amount_out": hop.quoted_amount_out,
            "min_amount_out": hop.min_amount_out,
        }
        for hop in swap_hops
    ]
    return {
        "hops": route.get("hops"),
        "start_mint": str(route.get("start_mint") or ""),
        "middle_mint": str(route.get("middle_mint") or ""),
        "middle_2_mint": str(route.get("middle_2_mint") or ""),
        "end_mint": str(route.get("end_mint") or ""),
        "pools": pools,
        "swap_hops": hop_details,
    }


@sync_to_async
def _save_trading_log(**fields: Any) -> WalletTradingLog:
    return WalletTradingLog.objects.create(**fields)


def _route_swap_hops(
    route: dict[str, Any],
    trade_size_lamports: int,
    slippage_bps: int = default_route_slippage_bps,
    chain_haircut_bps: int = default_chain_haircut_bps,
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
            first_swap_hops.min_amount_out,
            route.get("middle_mint"),
            route.get("end_mint"),
            slippage_bps=slippage_bps,
        )
        profit = second_swap_hops.min_amount_out - first_swap_hops.quoted_amount_in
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
            first_swap_hops.min_amount_out,
            route.get("middle_mint"),
            route.get("middle_2_mint"),
            slippage_bps=slippage_bps,
        )
        third_swap_hops = get_quote(
            third_pool.dex_type,
            third_pool.pool_address,
            second_swap_hops.min_amount_out,
            route.get("middle_2_mint"),
            route.get("end_mint"),
            slippage_bps=slippage_bps,
        )
        profit = third_swap_hops.min_amount_out - first_swap_hops.quoted_amount_in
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

    async def _check_due_bundle_statuses(
        self, bundle_results: list[dict[str, Any]]
    ) -> None:
        now_time = timezone.now()
        for each_bundle in bundle_results.copy():
            submitted_at = each_bundle["submitted_at"]
            if timezone.is_naive(submitted_at):
                submitted_at = timezone.make_aware(
                    submitted_at, timezone.get_current_timezone()
                )
            age_seconds = (now_time - submitted_at).total_seconds()
            if age_seconds <= BUNDLE_STATUS_CHECK_AFTER_SECONDS:
                continue
            bundle_status = await sync_to_async(check_bundle_status)(
                each_bundle["bundle_id"]
            )
            if bundle_status is None:
                self.stdout.write(
                    f"Bundle {each_bundle['bundle_id']} is not visible yet; will check again."
                )
                continue
            await _update_bundle_confirmation(
                bundle_id=each_bundle["bundle_id"],
                confirmation_status=bundle_status.get("confirmation_status")
                or "unknown",
                err=bundle_status.get("err"),
                transactions=bundle_status.get("transactions"),
                slot=bundle_status.get("slot"),
            )
            self.stdout.write(
                f"Bundle {bundle_status['bundle_id']} "
                f"submitted_at={each_bundle['submitted_at']}: "
                f"net_profit={each_bundle['net_profit']} "
                f"confirmation_status={bundle_status['confirmation_status']} "
                f"err={bundle_status['err']} "
                f"transactions={bundle_status['transactions']}"
            )
            bundle_results.remove(each_bundle)

    async def exception_insufficient_WSOL_balance(
        self, *, bundle_results, rpc_url, private_key, alt_addresses, wsol_balance
    ) -> None:
        await self._check_due_bundle_statuses(bundle_results)
        try:
            await self._cleanup_after_interrupt(
                rpc_url=rpc_url,
                private_key=private_key,
                alt_addresses=alt_addresses,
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
        wallet_public_key = str(Keypair.from_base58_string(private_key).pubkey())
        bundle_results = await _load_pending_bundles()
        if bundle_results:
            self.stdout.write(
                f"Loaded {len(bundle_results)} pending Jito bundle(s) from the database."
            )
        try:
            while True:
                await self._check_due_bundle_statuses(bundle_results)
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
                        # #region agent log
                        hop_dump = []
                        for hop_i, hop in enumerate(swap_hops):
                            prev_min = (
                                swap_hops[hop_i - 1].min_amount_out
                                if hop_i > 0
                                else None
                            )
                            hop_dump.append(
                                {
                                    "idx": hop_i,
                                    "dex": hop.dex,
                                    "pool": str(hop.pool_address),
                                    "amount_in": hop.quoted_amount_in,
                                    "amount_out": hop.quoted_amount_out,
                                    "min_out": hop.min_amount_out,
                                    "prev_min_out": prev_min,
                                    "amount_in_equals_prev_min": (
                                        prev_min == hop.quoted_amount_in
                                        if prev_min is not None
                                        else None
                                    ),
                                    "slip_bps_effective": (
                                        round(
                                            (
                                                1
                                                - (
                                                    hop.min_amount_out
                                                    / hop.quoted_amount_out
                                                )
                                            )
                                            * 10000,
                                            2,
                                        )
                                        if hop.min_amount_out and hop.quoted_amount_out
                                        else None
                                    ),
                                }
                            )
                        _agent_debug_log(
                            "B",
                            "simulate_execute_bot.py:after_quote",
                            "Quoted hop chain before simulation",
                            {
                                "slippage_bps": slippage_bps,
                                "chain_haircut_bps": default_chain_haircut_bps,
                                "profit": profit,
                                "hops": hop_dump,
                            },
                            run_id="post-fix",
                        )
                        # #endregion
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
                            sim_error = result.get("error") or ""
                            sim_profitable = bool(result.get("profitable"))
                            # #region agent log
                            if sim_error:
                                left_right = None
                                for log_line in result.get("logs") or []:
                                    text = str(log_line)
                                    if text.startswith("Program log: Left:"):
                                        try:
                                            left_right = {
                                                "left": int(
                                                    text.split("Left:")[1].strip()
                                                )
                                            }
                                        except Exception:
                                            pass
                                    if text.startswith("Program log: Right:"):
                                        try:
                                            if left_right is None:
                                                left_right = {}
                                            left_right["right"] = int(
                                                text.split("Right:")[1].strip()
                                            )
                                        except Exception:
                                            pass
                                _agent_debug_log(
                                    "B",
                                    "simulate_execute_bot.py:sim_error",
                                    "Simulation failed with program logs",
                                    {
                                        "error": sim_error,
                                        "left_right": left_right,
                                        "log_tail": [
                                            str(x)
                                            for x in (result.get("logs") or [])[-8:]
                                        ],
                                    },
                                    run_id="post-fix",
                                )
                            else:
                                _agent_debug_log(
                                    "B",
                                    "simulate_execute_bot.py:sim_ok",
                                    "Simulation completed without program error",
                                    {
                                        "profitable": sim_profitable,
                                        "gross_profit_lamports": result.get(
                                            "gross_profit_lamports"
                                        ),
                                        "units_consumed": result.get("units_consumed"),
                                    },
                                    run_id="post-fix",
                                )
                            # #endregion
                            # Persist meaningful trade attempts: errors, profits, or live runs.
                            if sim_error or sim_profitable or live_enabled:
                                await _save_trading_log(
                                    event_type=WalletTradingLog.EventType.SIMULATION,
                                    status="ERROR" if sim_error else "SIMULATED",
                                    wallet_public_key=wallet_public_key,
                                    wsol_balance_before=wsol_balance,
                                    trade_size_lamports=trade_lamports,
                                    hops=len(swap_hops),
                                    route_summary=_route_summary(route),
                                    route_detail=_route_detail(route, swap_hops),
                                    quoted_profit_lamports=profit,
                                    gross_profit_lamports=result.get(
                                        "gross_profit_lamports"
                                    ),
                                    units_consumed=result.get("units_consumed"),
                                    profitable=sim_profitable,
                                    live_enabled=live_enabled,
                                    error=str(sim_error),
                                    reason=(
                                        "Simulation failed."
                                        if sim_error
                                        else (
                                            "Profitable simulation."
                                            if sim_profitable
                                            else "Unprofitable simulation."
                                        )
                                    ),
                                )
                            if sim_error:
                                self.stderr.write(
                                    f"Simulation error: {result['error']}"
                                )
                                for log in result.get("logs", []):
                                    self.stderr.write(str(log))
                                continue

                            if not live_enabled or not sim_profitable:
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
                            await _save_trading_log(
                                event_type=WalletTradingLog.EventType.EXECUTION,
                                status=execution.get("status") or "",
                                wallet_public_key=wallet_public_key,
                                wsol_balance_before=wsol_balance,
                                trade_size_lamports=trade_lamports,
                                hops=len(swap_hops),
                                route_summary=_route_summary(route),
                                route_detail=_route_detail(route, swap_hops),
                                quoted_profit_lamports=profit,
                                gross_profit_lamports=execution.get("gross_profit"),
                                net_profit_lamports=execution.get("net_profit"),
                                transaction_fee_lamports=execution.get(
                                    "transaction_fee"
                                ),
                                jito_tip_lamports=execution.get("jito_tip"),
                                units_consumed=execution.get("units_consumed"),
                                profitable=sim_profitable,
                                live_enabled=True,
                                bundle_id=execution.get("bundle_id") or "",
                                reason=execution.get("reason") or "",
                                error=(
                                    ""
                                    if execution.get("status") == "SUBMITTED"
                                    else (execution.get("reason") or "")
                                ),
                            )
                            if execution["status"] == "SUBMITTED":
                                submitted_at = datetime.datetime.fromisoformat(
                                    execution["submitted_at"]
                                )
                                if timezone.is_naive(submitted_at):
                                    submitted_at = timezone.make_aware(
                                        submitted_at,
                                        timezone.get_current_timezone(),
                                    )
                                bundle_results.append(
                                    {
                                        "bundle_id": execution["bundle_id"],
                                        "submitted_at": submitted_at,
                                        "net_profit": execution.get("net_profit"),
                                    }
                                )
                                await _save_submitted_bundle(
                                    bundle_id=execution["bundle_id"],
                                    submitted_at=submitted_at,
                                    execution=execution,
                                    hops=len(swap_hops),
                                )
                                self.stdout.write(
                                    self.style.SUCCESS(
                                        f"Saved Jito bundle {execution['bundle_id']} to the database."
                                    )
                                )
                                await self._check_due_bundle_statuses(bundle_results)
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
