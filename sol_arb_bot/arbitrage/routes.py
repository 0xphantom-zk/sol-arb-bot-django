import os
from collections import defaultdict

# from typing import Any
# import httpx
from django.db.models import Q
from dotenv import load_dotenv

# from solders.pubkey import Pubkey
# from .dex_builders import SwapHop, normalize_raydium_dex
from pools.models import LiquidityPool

load_dotenv()

MIN_TVL = float(os.getenv("MIN_TVL", 5000))
MIN_VOLUME_24H = float(os.getenv("MIN_VOLUME_24H", 0))
SOL_MINT = os.getenv("WSOL_MINT", "So11111111111111111111111111111111111111112")
START_AMOUNT = float(os.getenv("START_AMOUNT", 1.0))
DEFAULT_ROUTE_SLIPPAGE_BPS = float(os.getenv("DEFAULT_ROUTE_SLIPPAGE_BPS", 150)) / 10000


def build_graph():
    graph = defaultdict(list)

    pools = LiquidityPool.objects.filter(
        Q(tvl__gte=MIN_TVL) & Q(volume_24h__gte=MIN_VOLUME_24H)
    )
    for pool in pools:
        a = pool.token_a_mint
        b = pool.token_b_mint

        if not a or not b or a == b:
            continue

        graph[a].append((b, pool))
        graph[b].append((a, pool))

    return graph


def get_pool_rate(pool, from_mint, to_mint):
    """
    Return the estimated to-mint amount for 1 unit of from-mint.
    """
    price = float(pool.price or 0)

    if price <= 0:
        return None

    if from_mint == pool.token_a_mint and to_mint == pool.token_b_mint:
        return price

    if from_mint == pool.token_b_mint and to_mint == pool.token_a_mint:
        return 1.0 / price

    return None


def get_net_pool_rate(pool, from_mint, to_mint):
    gross_rate = get_pool_rate(pool, from_mint, to_mint)

    if gross_rate is None:
        return None

    fee_bps = float(pool.fee_bps or 0)
    fee_fraction = fee_bps / 100

    return gross_rate * (1.0 - fee_fraction - DEFAULT_ROUTE_SLIPPAGE_BPS)


def find_two_hop_routes(limit=100):
    graph = build_graph()
    routes = []
    start_amount = START_AMOUNT

    for middle_mint, first_pool in graph.get(SOL_MINT, []):
        first_rate = get_net_pool_rate(
            first_pool,
            SOL_MINT,
            middle_mint,
        )
        if first_rate is None:
            continue

        for end_mint, second_pool in graph.get(middle_mint, []):
            if end_mint != SOL_MINT:
                continue

            if second_pool.pk == first_pool.pk:
                continue

            second_rate = get_net_pool_rate(
                second_pool,
                middle_mint,
                SOL_MINT,
            )
            if second_rate is None:
                continue

            middle_amount = start_amount * first_rate
            end_amount = middle_amount * second_rate
            difference = end_amount - start_amount
            difference_percent = difference / start_amount * 100

            routes.append(
                {
                    "hops": 2,
                    "start_mint": SOL_MINT,
                    "middle_mint": middle_mint,
                    "end_mint": SOL_MINT,
                    "pools": [first_pool, second_pool],
                    "start_amount": start_amount,
                    "end_amount": end_amount,
                    "difference": difference,
                    "difference_percent": difference_percent,
                }
            )

    routes.sort(
        key=lambda route: route["difference"],
        reverse=True,
    )
    return routes[:limit]


def find_three_hop_routes(limit=100):
    graph = build_graph()
    routes = []
    start_amount = START_AMOUNT

    for middle_1, first_pool in graph.get(SOL_MINT, []):
        first_rate = get_net_pool_rate(
            first_pool,
            SOL_MINT,
            middle_1,
        )
        if first_rate is None:
            continue

        for middle_2, second_pool in graph.get(middle_1, []):
            if middle_2 == SOL_MINT:
                continue

            if second_pool.pk == first_pool.pk:
                continue

            second_rate = get_net_pool_rate(
                second_pool,
                middle_1,
                middle_2,
            )
            if second_rate is None:
                continue

            amount_after_two_hops = start_amount * first_rate * second_rate

            for end_mint, third_pool in graph.get(middle_2, []):
                if end_mint != SOL_MINT:
                    continue

                if third_pool.pk in {
                    first_pool.pk,
                    second_pool.pk,
                }:
                    continue

                third_rate = get_net_pool_rate(
                    third_pool,
                    middle_2,
                    SOL_MINT,
                )
                if third_rate is None:
                    continue

                end_amount = amount_after_two_hops * third_rate
                difference = end_amount - start_amount
                difference_percent = difference / start_amount * 100

                routes.append(
                    {
                        "hops": 3,
                        "start_mint": SOL_MINT,
                        "middle_mint": middle_1,
                        "middle_2_mint": middle_2,
                        "end_mint": SOL_MINT,
                        "pools": [
                            first_pool,
                            second_pool,
                            third_pool,
                        ],
                        "start_amount": start_amount,
                        "end_amount": end_amount,
                        "difference": difference,
                        "difference_percent": difference_percent,
                    }
                )

    routes.sort(
        key=lambda route: route["difference"],
        reverse=True,
    )
    return routes[:limit]


# def find_routes(limit=100):
#     """
#     Combine 2-hop and 3-hop routes and return the highest 100 differences.
#     """
#     routes = (
#         find_two_hop_routes(limit=limit)
#         + find_three_hop_routes(limit=limit)
#     )

#     routes.sort(
#         key=lambda route: route["difference"],
#         reverse=True,
#     )
#     return routes[:limit]
