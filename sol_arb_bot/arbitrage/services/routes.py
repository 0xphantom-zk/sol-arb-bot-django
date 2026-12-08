import os
from collections import defaultdict
from typing import Any

import httpx
from django.db.models import Q
from dotenv import load_dotenv
from solders.pubkey import Pubkey

from .dex_builders import SwapHop, normalize_raydium_dex
from pools.models import LiquidityPool

load_dotenv()

MIN_TVL = float(os.getenv("MIN_TVL", 5000))
MIN_VOLUME_24H = float(os.getenv("MIN_VOLUME_24H", 0))
SOL_MINT = os.getenv("WSOL_MINT", "So11111111111111111111111111111111111111112")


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

    return gross_rate * (1.0 - fee_fraction)


def _dex_for_pool(pool: LiquidityPool) -> str:
    dex = pool.dex.lower()
    if dex == "meteora":
        return "meteora"
    if dex == "orca":
        return "orca"
    if dex == "raydium":
        pool_types = pool.raw_json.get("pooltype", [])
        if isinstance(pool_types, str):
            pool_types = [pool_types]
        if not isinstance(pool_types, list) or not all(
            isinstance(pool_type, str) for pool_type in pool_types
        ):
            raise ValueError(f"Invalid Raydium pooltype for {pool.pool_address}.")
        return normalize_raydium_dex(pool_types)
    raise ValueError(f"Unsupported DEX {pool.dex!r} for {pool.pool_address}.")


def _parse_pool_accounts(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _parse_pool_accounts(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_parse_pool_accounts(item) for item in value]
    if isinstance(value, str):
        return Pubkey.from_string(value)
    return value


async def quote_route(
    route: dict[str, Any],
    *,
    http_client: httpx.AsyncClient,
    quote_service_url: str,
    trade_size_lamports: int,
) -> dict[str, Any]:
    if trade_size_lamports <= 0:
        raise ValueError("trade_size_lamports must be positive.")

    amount_in = trade_size_lamports
    mint_in = Pubkey.from_string(route["start_mint"])
    swap_hops = []

    for pool in route["pools"]:
        mint_a = Pubkey.from_string(pool.token_a_mint)
        mint_b = Pubkey.from_string(pool.token_b_mint)
        if mint_in == mint_a:
            mint_out = mint_b
        elif mint_in == mint_b:
            mint_out = mint_a
        else:
            raise ValueError(
                f"Pool {pool.pool_address} does not contain route mint {mint_in}."
            )

        payload = {
            "dex": _dex_for_pool(pool),
            "pool_address": pool.pool_address,
            "mint_in": str(mint_in),
            "mint_out": str(mint_out),
            "amount_in": str(amount_in),
            "raw_json": pool.raw_json,
        }
        response = await http_client.post(
            f"{quote_service_url.rstrip('/')}/quote",
            json=payload,
        )
        if response.is_error:
            try:
                error_message = response.json().get("error", response.text)
            except ValueError:
                error_message = response.text
            raise ValueError(
                f"Quote failed for {pool.pool_address}: {error_message}"
            )
        quote = response.json()
        if not isinstance(quote, dict):
            raise ValueError("Quote service returned a non-object response.")
        try:
            amount_out_value = quote["amount_out"]
            account_values = quote["pool_accounts"]
            if (
                not isinstance(amount_out_value, str)
                or not amount_out_value.isdecimal()
                or not isinstance(account_values, dict)
            ):
                raise ValueError
            amount_out = int(amount_out_value)
            pool_accounts = _parse_pool_accounts(account_values)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Quote service returned an invalid quote.") from exc
        if amount_out <= 0:
            raise ValueError(f"Pool {pool.pool_address} returned a zero quote.")

        swap_hops.append(
            SwapHop(
                dex=payload["dex"],
                pool_address=Pubkey.from_string(pool.pool_address),
                mint_in=mint_in,
                mint_out=mint_out,
                quoted_amount_in=amount_in,
                quoted_amount_out=amount_out,
                pool_accounts=pool_accounts,
            )
        )
        amount_in = amount_out
        mint_in = mint_out

    if mint_in != Pubkey.from_string(route["end_mint"]):
        raise ValueError("Quoted route does not end at its declared end mint.")

    route = dict(route)
    route["swap_hops"] = swap_hops
    route["start_amount"] = trade_size_lamports
    route["end_amount"] = amount_in
    route["difference"] = amount_in - trade_size_lamports
    route["difference_percent"] = (
        route["difference"] / trade_size_lamports * 100
    )
    return route


def find_two_hop_routes(limit=100):
    graph = build_graph()
    routes = []
    start_amount = 1.0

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
    start_amount = 1.0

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
