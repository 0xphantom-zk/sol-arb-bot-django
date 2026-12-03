from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import render
from pools.models import LiquidityPool

from .services import find_three_hop_routes, find_two_hop_routes


def index(request):
    routes_two = find_two_hop_routes(limit=100)
    routes_three = find_three_hop_routes(limit=100)
    pools = LiquidityPool.objects.all().order_by("-tvl")

    pools_version = LiquidityPool.objects.aggregate(latest=Max("updated_at"))["latest"]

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
        },
    )


def pools_version(request):
    latest = LiquidityPool.objects.aggregate(latest=Max("updated_at"))["latest"]

    if latest is None:
        return JsonResponse({"version": "0"})

    return JsonResponse({"version": str(int(latest.timestamp()))})
