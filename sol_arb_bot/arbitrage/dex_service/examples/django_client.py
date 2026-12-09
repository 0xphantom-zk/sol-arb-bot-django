import asyncio
import os


from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[4] / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

BASE_URL = os.getenv("DEX_SERVICE_URL", "http://127.0.0.1:3001")


async def get_quote(
    dex, pool_address, quoted_amount_in, mint_in, mint_out, slippage_bps=50
):
    api_key = os.getenv("DJANGO_API_KEY")
    if not api_key:
        raise RuntimeError("DJANGO_API_KEY is not configured")

    try:
        async with httpx.AsyncClient(timeout=None) as client:
            response = await client.post(
                f"{BASE_URL}/api/v1/quote",
                headers={"x-api-key": api_key},
                json={
                    "dex": dex,
                    "pool_address": pool_address,
                    "quoted_amount_in": quoted_amount_in,
                    "mint_in": mint_in,
                    "mint_out": mint_out,
                    "slippage_bps": slippage_bps,
                },
            )
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"HTTP {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.RequestError as exc:
        raise RuntimeError(f"Request failed: {exc}") from exc


if __name__ == "__main__":
    result = asyncio.run(
        get_quote(
            dex="raydium_amm_v4",
            pool_address="5EgCcjkuE42YyTZY4QG8qTioUwNh6agTvJuNRyEqcqV1",
            quoted_amount_in="1000000",
            mint_in="9Ttyez3xiruyj6cqaR495hbBkJU6SUWdV6AmQ9MvbyyS",
            mint_out="So11111111111111111111111111111111111111112",
            slippage_bps=50,
        )
    )
    print(result)
