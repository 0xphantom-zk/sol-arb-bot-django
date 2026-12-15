import os
import random
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from solders.pubkey import Pubkey

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from arbitrage.services.dex_builders import SwapHop

load_dotenv(Path(__file__).resolve().parents[4] / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# If you want to use Helius RPC directly, replace this with your Helius endpoint
# BASE_URL = f"https://mainnet.helius-rpc.com/?api-key={os.getenv('HELIUS_API_KEY')}"
BASE_URL = os.getenv("DEX_SERVICE_URL", "http://127.0.0.1:3001")

# Helius Free: 10 req/s → leave some headroom, set minimum interval to 0.12s (≈8.3 req/s)
MIN_INTERVAL = 0.12
_last_call_time = 0.0


class QuoteLiquidityError(RuntimeError):
    def __init__(self, dex: str, pool_address: str, reason: str):
        self.dex = dex
        self.pool_address = pool_address
        self.reason = reason
        super().__init__(
            f"{dex} pool {pool_address} has no liquidity for this swap direction: "
            f"{reason}"
        )


def _respect_rate_limit():
    """Ensure calls do not exceed Helius Free's 10 req/s."""
    global _last_call_time
    now = time.monotonic()
    elapsed = now - _last_call_time
    if elapsed < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - elapsed)
    _last_call_time = time.monotonic()


def get_quote(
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
        _respect_rate_limit()

        try:
            with httpx.Client(timeout=6.0) as client:
                response = client.post(
                    f"{BASE_URL}/api/v1/quote",
                    headers={"x-api-key": api_key},
                    json={
                        "dex": dex,
                        "pool_address": pool_address,
                        "quoted_amount_in": str(round(quoted_amount_in)),
                        "mint_in": mint_in,
                        "mint_out": mint_out,
                        "slippage_bps": slippage_bps,
                    },
                )

                # Handle Helius Free rate limiting
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        wait = min(float(retry_after), 1.0)
                    else:
                        wait = min(
                            0.5 * 2 ** (attempt - 1) + random.random() * 0.25,
                            1.0,
                        )
                    print(
                        f"Rate limited (429), waiting {wait:.2f}s, attempt {attempt}/{max_retries}"
                    )
                    time.sleep(wait)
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
                wait = min(
                    0.5 * 2 ** (attempt - 1) + random.random() * 0.25,
                    1.0,
                )
                time.sleep(wait)
                continue
            if exc.response.status_code == 422 and dex == "meteora":
                try:
                    error_body = exc.response.json()
                except ValueError:
                    error_body = {}
                reason = (
                    error_body.get("error") if isinstance(error_body, dict) else None
                )
                if isinstance(reason, str) and (
                    "insufficient liquidity" in reason.lower()
                    or "no executable liquidity" in reason.lower()
                ):
                    raise QuoteLiquidityError(
                        dex,
                        str(pool_address),
                        reason,
                    ) from exc
            raise RuntimeError(
                f"HTTP {exc.response.status_code} from quote service for "
                f"{dex} pool {pool_address} "
                f"({mint_in} -> {mint_out}, amount={quoted_amount_in}): "
                f"{exc.response.text}"
            ) from exc
        except httpx.RequestError as exc:
            if attempt < max_retries:
                backoff_ceiling = min(2.0 * (2 ** (attempt - 1)), 16.0)
                delay = random.uniform(backoff_ceiling * 0.75, backoff_ceiling)
                print(f"Request failed; retrying in {delay:.1f}s")
                time.sleep(delay)
                continue
            raise RuntimeError(
                f"Request failed after {max_retries} attempts: {exc}"
            ) from exc

    raise RuntimeError(f"Max retries ({max_retries}) exceeded due to rate limiting")


# if __name__ == "__main__":
#     result = get_quote(
#         dex="orca",
#         pool_address="83v8iPyZihDEjDdY8RdZddyZNyUtXngz69Lgo9Kt5d6d",
#         quoted_amount_in=100000,
#         mint_in="So11111111111111111111111111111111111111112",
#         mint_out="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
#         slippage_bps=50,
#     )
#     print(result)
