from collections import OrderedDict
from datetime import date

from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from pools.models import LiquidityPool

from .models import JitoBundleResult, WalletTradingLog
from .routes import find_three_hop_routes, find_two_hop_routes
from .services.wallet_status import get_bot_wallet_status


def _group_by_local_date(rows, timestamp_attr: str) -> list[dict]:
    grouped: OrderedDict[date, list] = OrderedDict()
    for row in rows:
        stamped = getattr(row, timestamp_attr)
        if timezone.is_aware(stamped):
            stamped = timezone.localtime(stamped)
        day = stamped.date()
        grouped.setdefault(day, []).append(row)
    return [
        {"date": day, "items": day_items, "count": len(day_items)}
        for day, day_items in grouped.items()
    ]


def _serialize_pool(pool) -> dict:
    return {
        "dex": pool.dex,
        "pair_name": pool.pair_name,
        "pool_address": pool.pool_address,
    }


def _serialize_route(route: dict) -> dict:
    return {
        "hops": route.get("hops"),
        "middle_mint": str(route.get("middle_mint") or ""),
        "middle_2_mint": str(route.get("middle_2_mint") or ""),
        "start_amount": route.get("start_amount"),
        "end_amount": route.get("end_amount"),
        "difference": route.get("difference"),
        "difference_percent": route.get("difference_percent"),
        "pools": [_serialize_pool(pool) for pool in route.get("pools") or []],
    }


def _jito_bundles_by_date() -> list[dict]:
    bundles = JitoBundleResult.objects.all().order_by("-submitted_at")
    grouped = _group_by_local_date(bundles, "submitted_at")
    return [
        {"date": group["date"], "bundles": group["items"], "count": group["count"]}
        for group in grouped
    ]


def _trading_logs_by_date() -> list[dict]:
    logs = WalletTradingLog.objects.all().order_by("-logged_at")[:500]
    grouped = _group_by_local_date(logs, "logged_at")
    return [
        {"date": group["date"], "logs": group["items"], "count": group["count"]}
        for group in grouped
    ]


def _serialize_jito_groups() -> list[dict]:
    groups = []
    for group in _jito_bundles_by_date():
        groups.append(
            {
                "date": group["date"].isoformat(),
                "count": group["count"],
                "bundles": [
                    {
                        "submitted_at": timezone.localtime(bundle.submitted_at).strftime(
                            "%H:%M:%S"
                        ),
                        "bundle_id": bundle.bundle_id,
                        "hops": bundle.hops,
                        "net_profit": bundle.net_profit,
                        "gross_profit": bundle.gross_profit,
                        "jito_tip": bundle.jito_tip,
                        "transaction_fee": bundle.transaction_fee,
                        "confirmation_status": bundle.confirmation_status,
                        "slot": bundle.slot,
                        "err": bundle.err,
                        "transactions": bundle.transactions or [],
                        "checked_at": (
                            timezone.localtime(bundle.checked_at).strftime("%H:%M:%S")
                            if bundle.checked_at
                            else ""
                        ),
                    }
                    for bundle in group["bundles"]
                ],
            }
        )
    return groups


def _serialize_trading_log_groups() -> list[dict]:
    groups = []
    for group in _trading_logs_by_date():
        groups.append(
            {
                "date": group["date"].isoformat(),
                "count": group["count"],
                "logs": [
                    {
                        "logged_at": timezone.localtime(log.logged_at).strftime(
                            "%H:%M:%S"
                        ),
                        "event_type": log.event_type,
                        "status": log.status,
                        "route_summary": log.route_summary,
                        "hops": log.hops,
                        "trade_size_lamports": log.trade_size_lamports,
                        "gross_profit_lamports": log.gross_profit_lamports,
                        "net_profit_lamports": log.net_profit_lamports,
                        "transaction_fee_lamports": log.transaction_fee_lamports,
                        "jito_tip_lamports": log.jito_tip_lamports,
                        "wsol_balance_before": log.wsol_balance_before,
                        "bundle_id": log.bundle_id,
                        "error": log.error,
                        "reason": log.reason,
                    }
                    for log in group["logs"]
                ],
            }
        )
    return groups


def index(request):
    routes_two = find_two_hop_routes(limit=100)
    routes_three = find_three_hop_routes(limit=100)
    pools = LiquidityPool.objects.all().order_by("-tvl")

    pools_version = LiquidityPool.objects.aggregate(latest=Max("updated_at"))["latest"]
    jito_groups = _jito_bundles_by_date()
    jito_total = sum(group["count"] for group in jito_groups)
    trading_log_groups = _trading_logs_by_date()
    trading_log_total = WalletTradingLog.objects.count()

    return render(
        request,
        "arbitrage/index.html",
        {
            "pools": pools,
            "routes_two": routes_two,
            "routes_three": routes_three,
            "two_hop_count": len(routes_two),
            "three_hop_count": len(routes_three),
            "pools_version": pools_version,
            "jito_groups": jito_groups,
            "jito_total": jito_total,
            "trading_log_groups": trading_log_groups,
            "trading_log_total": trading_log_total,
        },
    )


def live_data(request):
    routes_two = find_two_hop_routes(limit=100)
    routes_three = find_three_hop_routes(limit=100)
    jito_groups = _serialize_jito_groups()
    trading_log_groups = _serialize_trading_log_groups()
    return JsonResponse(
        {
            "routes_two": [_serialize_route(route) for route in routes_two],
            "routes_three": [_serialize_route(route) for route in routes_three],
            "jito_groups": jito_groups,
            "jito_total": sum(group["count"] for group in jito_groups),
            "trading_log_groups": trading_log_groups,
            "trading_log_total": WalletTradingLog.objects.count(),
        }
    )


def pools_version(request):
    latest = LiquidityPool.objects.aggregate(latest=Max("updated_at"))["latest"]

    if latest is None:
        return JsonResponse({"version": "0"})

    return JsonResponse({"version": str(int(latest.timestamp()))})


def wallet_status(request):
    return JsonResponse(get_bot_wallet_status())
