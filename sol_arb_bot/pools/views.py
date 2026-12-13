from django.shortcuts import render

from .models import LiquidityPool


DEFAULT_PRICE_DECIMALS = 15
MAX_PRICE_DECIMALS = 20


def index(request):
    selected_dex = request.GET.get("dex", "ALL").upper()
    query = request.GET.get("q", "").strip()
    try:
        price_decimals = int(
            request.GET.get("price_decimals", DEFAULT_PRICE_DECIMALS)
        )
    except (TypeError, ValueError):
        price_decimals = DEFAULT_PRICE_DECIMALS
    price_decimals = max(0, min(price_decimals, MAX_PRICE_DECIMALS))

    pools = LiquidityPool.objects.all().order_by(
        "-volume_24h"
    )  # Order by TVL descending, then by 24h volume
    if selected_dex != "ALL":
        pools = pools.filter(dex=selected_dex)
    if query:
        pools = pools.filter(pair_name__icontains=query)

    available_dexs = (
        LiquidityPool.objects.values_list("dex", flat=True).distinct().order_by("dex")
    )

    return render(
        request,
        "pools/index.html",
        {
            "pools": pools,
            "available_dexs": available_dexs,
            "selected_dex": selected_dex,
            "query": query,
            "price_decimals": price_decimals,
        },
    )
