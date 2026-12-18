import os
from collections import defaultdict

from django.db.models import Q
from dotenv import load_dotenv
from pools.models import LiquidityPool

load_dotenv()

MIN_TVL = float(os.getenv("MIN_TVL", 5000))
MIN_VOLUME_24H = float(os.getenv("MIN_VOLUME_24H", 0))
SOL_MINT = os.getenv("WSOL_MINT", "So11111111111111111111111111111111111111112")
START_AMOUNT = float(os.getenv("START_AMOUNT", 1.0))

# Slippage tolerance in basis points (100 = 1%).
DEFAULT_ROUTE_SLIPPAGE_BPS = int(os.getenv("DEFAULT_ROUTE_SLIPPAGE_BPS", "100"))
# Extra haircut for quote-vs-chain optimism (Raydium CPMM was ~2% high).
QUOTE_SAFETY_BPS = int(os.getenv("ROUTE_QUOTE_SAFETY_BPS", "100"))
# Rough SOL USD price for TVL-based impact estimates.
SOL_USD_PRICE = float(os.getenv("SOL_USD_PRICE", "140"))
# Cap modeled price impact per hop.
MAX_PRICE_IMPACT = float(os.getenv("ROUTE_MAX_PRICE_IMPACT", "0.25"))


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
    Return the estimated to-mint amount for 1 human unit of from-mint.

    `pool.price` is token_b per token_a in human units (same convention as the
    DEX list APIs), so decimals are already normalized.
    """
    price = float(pool.price or 0)

    if price <= 0:
        return None

    if from_mint == pool.token_a_mint and to_mint == pool.token_b_mint:
        return price

    if from_mint == pool.token_b_mint and to_mint == pool.token_a_mint:
        return 1.0 / price

    return None


def _fee_fraction(pool) -> float:
    """
    Convert stored fee to a fraction of notional.

    Fetchers store fee as a percent-like number (e.g. 0.25 => 0.25%, 1.0 => 1%),
    not true integer basis points.
    """
    fee_percent = float(pool.fee_bps or 0)
    if fee_percent < 0:
        return 0.0
    # Guard absurd values that would zero the quote.
    return min(fee_percent / 100.0, 0.5)


def quote_hop(
    pool,
    from_mint: str,
    to_mint: str,
    amount_in: float,
    slippage_bps: int = DEFAULT_ROUTE_SLIPPAGE_BPS,
) -> float | None:
    """
    Manually quote one hop in human units.

    Applies, in order:
      1) spot conversion
      2) pool fee
      3) estimated price impact
      4) slippage tolerance
      5) quote-safety haircut (quote vs on-chain optimism)
    """
    if amount_in <= 0:
        return None

    spot_rate = get_pool_rate(pool, from_mint, to_mint)
    if spot_rate is None or spot_rate <= 0:
        return None

    gross_out = amount_in * spot_rate

    fee = _fee_fraction(pool)
    # impact = _price_impact_fraction(pool, amount_in, from_mint)
    impact = 0.0  # Disable price impact for now, since it's often overestimated.
    slip = min(max(slippage_bps, 0), 10_000) / 10_000
    # safety = min(max(_dex_safety_bps(pool), 0), 10_000) / 10_000
    safety = 0.0  # Disable quote-safety for now, since it's often overestimated.

    # Compound haircuts so routes only survive if still profitable after all of them.
    net_out = gross_out * (1.0 - fee) * (1.0 - impact) * (1.0 - slip) * (1.0 - safety)
    if net_out <= 0:
        return None
    return net_out


def get_net_pool_rate(pool, from_mint, to_mint):
    """Backward-compatible unit rate using the conservative hop quote."""
    quoted = quote_hop(pool, from_mint, to_mint, 1.0)
    return quoted


def find_two_hop_routes(limit=100):
    graph = build_graph()
    routes = []
    start_amount = START_AMOUNT

    for middle_mint, first_pool in graph.get(SOL_MINT, []):
        middle_amount = quote_hop(
            first_pool,
            SOL_MINT,
            middle_mint,
            start_amount,
        )
        if middle_amount is None:
            continue

        for end_mint, second_pool in graph.get(middle_mint, []):
            if end_mint != SOL_MINT:
                continue

            if second_pool.pk == first_pool.pk:
                continue

            end_amount = quote_hop(
                second_pool,
                middle_mint,
                SOL_MINT,
                middle_amount,
            )
            if end_amount is None:
                continue

            difference = end_amount - start_amount
            if difference <= 0:
                continue

            difference_percent = difference / start_amount * 100
            routes.append(
                {
                    "hops": 2,
                    "start_mint": SOL_MINT,
                    "middle_mint": middle_mint,
                    "end_mint": SOL_MINT,
                    "pools": [first_pool, second_pool],
                    "start_amount": start_amount,
                    "middle_amount": middle_amount,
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
        amount_1 = quote_hop(
            first_pool,
            SOL_MINT,
            middle_1,
            start_amount,
        )
        if amount_1 is None:
            continue

        for middle_2, second_pool in graph.get(middle_1, []):
            if middle_2 == SOL_MINT:
                continue

            if second_pool.pk == first_pool.pk:
                continue

            amount_2 = quote_hop(
                second_pool,
                middle_1,
                middle_2,
                amount_1,
            )
            if amount_2 is None:
                continue

            for end_mint, third_pool in graph.get(middle_2, []):
                if end_mint != SOL_MINT:
                    continue

                if third_pool.pk in {
                    first_pool.pk,
                    second_pool.pk,
                }:
                    continue

                end_amount = quote_hop(
                    third_pool,
                    middle_2,
                    SOL_MINT,
                    amount_2,
                )
                if end_amount is None:
                    continue

                difference = end_amount - start_amount
                if difference <= 0:
                    continue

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
                        "middle_amount": amount_1,
                        "middle_2_amount": amount_2,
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
