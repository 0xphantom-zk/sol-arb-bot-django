import asyncio
import os
import random
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from solders.pubkey import Pubkey

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from services.dex_builders import SwapHop

load_dotenv(Path(__file__).resolve().parents[4] / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# If you want to use Helius RPC directly, replace this with your Helius endpoint
# BASE_URL = f"https://mainnet.helius-rpc.com/?api-key={os.getenv('HELIUS_API_KEY')}"
BASE_URL = os.getenv("DEX_SERVICE_URL", "http://127.0.0.1:3001")

# Helius Free: 10 req/s → leave some headroom, set minimum interval to 0.12s (≈8.3 req/s)
MIN_INTERVAL = 0.12
_last_call_time = 0.0


async def _respect_rate_limit():
    """Ensure calls do not exceed Helius Free's 10 req/s."""
    global _last_call_time
    now = time.monotonic()
    elapsed = now - _last_call_time
    if elapsed < MIN_INTERVAL:
        await asyncio.sleep(MIN_INTERVAL - elapsed)
    _last_call_time = time.monotonic()


async def get_quote(
    dex,
    pool_address,
    quoted_amount_in,
    mint_in,
    mint_out,
    slippage_bps=50,
    max_retries=3,
) -> SwapHop:
    api_key = os.getenv("DJANGO_API_KEY")
    if not api_key:
        raise RuntimeError("DJANGO_API_KEY is not configured")

    for attempt in range(1, max_retries + 1):
        await _respect_rate_limit()

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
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

                # Handle Helius Free rate limiting
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        wait = float(retry_after)
                    else:
                        # Exponential backoff + jitter
                        wait = (2 ** (attempt - 1)) * (0.75 + random.random() * 0.5)
                    print(
                        f"Rate limited (429), waiting {wait:.2f}s, attempt {attempt}/{max_retries}"
                    )
                    await asyncio.sleep(wait)
                    continue

                response.raise_for_status()
                quote = response.json()
                return SwapHop(
                    dex=quote["dex"],
                    pool_address=Pubkey.from_string(quote["pool_address"]),
                    mint_in=Pubkey.from_string(quote["mint_in"]),
                    mint_out=Pubkey.from_string(quote["mint_out"]),
                    quoted_amount_in=int(quote["quoted_amount_in"]),
                    quoted_amount_out=int(quote["quoted_amount_out"]),
                    pool_accounts=quote["pool_accounts"],
                )

        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429 and attempt < max_retries:
                wait = (2 ** (attempt - 1)) * (0.75 + random.random() * 0.5)
                await asyncio.sleep(wait)
                continue
            raise RuntimeError(
                f"HTTP {exc.response.status_code}: {exc.response.text}"
            ) from exc
        except httpx.RequestError as exc:
            raise RuntimeError(f"Request failed: {exc}") from exc

    raise RuntimeError(f"Max retries ({max_retries}) exceeded due to rate limiting")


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
