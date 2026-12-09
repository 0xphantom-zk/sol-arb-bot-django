from django.shortcuts import render

from .models import LiquidityPool


def index(request):
    selected_dex = request.GET.get("dex", "ALL").upper()
    query = request.GET.get("q", "").strip()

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
        },
    )
