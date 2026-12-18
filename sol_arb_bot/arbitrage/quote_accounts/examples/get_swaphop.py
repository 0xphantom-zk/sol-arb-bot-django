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

# If you want to use Helius RPC directly, replace this with your Helius endpoint
# BASE_URL = f"https://mainnet.helius-rpc.com/?api-key={os.getenv('HELIUS_API_KEY')}"
BASE_URL = os.getenv("DEX_SERVICE_URL", "http://127.0.0.1:3001")
REQUEST_TIMEOUT_SECONDS = float(os.getenv("DEX_SERVICE_REQUEST_TIMEOUT_SECONDS", "30"))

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
    max_retries=2,
) -> SwapHop:
    api_key = os.getenv("DJANGO_API_KEY")
    if not api_key:
        raise RuntimeError("DJANGO_API_KEY is not configured")

    for attempt in range(1, max_retries + 1):
        _respect_rate_limit()

        try:
            with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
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
                    min_amount_out=int(quote["min_amount_out"]),
                )

        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code

            # 1. Retry on rate limiting and transient server errors
            if status in (429, 502, 503, 504) and attempt < max_retries:
                retry_after = exc.response.headers.get("Retry-After")
                if retry_after:
                    try:
                        wait = min(float(retry_after), 2.0)
                    except ValueError:
                        wait = 1.0
                else:
                    wait = min(
                        0.5 * 2 ** (attempt - 1) + random.random() * 0.25,
                        2.0,
                    )
                print(
                    f"HTTP {status} from quote service; "
                    f"waiting {wait:.2f}s, attempt {attempt}/{max_retries}"
                )
                time.sleep(wait)
                continue

            # 2. Meteora: 422 with "insufficient/no executable liquidity" means
            #    the pool has no route for this swap direction — do not retry.
            if status == 422 and dex == "meteora":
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

            # 3. Everything else: hard failure, no retry
            raise RuntimeError(
                f"HTTP {status} from quote service for "
                f"{dex} pool {pool_address} "
                f"({mint_in} -> {mint_out}, amount={quoted_amount_in}): "
                f"{exc.response.text}"
            ) from exc
        except httpx.RequestError as exc:
            if attempt < max_retries:
                delay = random.uniform(1.5, 2.0)  # jittered within [0.75*2, 2]
                print(
                    f"Request failed ({exc}); retrying in {delay:.1f}s "
                    f"(attempt {attempt}/{max_retries})"
                )
                time.sleep(delay)
                continue
            raise RuntimeError(
                f"Request failed after {max_retries} attempts: {exc}"
            ) from exc

    raise RuntimeError(f"Max retries ({max_retries}) exceeded due to rate limiting")


# if __name__ == "__main__":
#     result = get_quote(
#         dex="meteora",
#         pool_address="HULPH39ikTov5n4AKVCbrPTG1rStXCcsdvu7Q1QpuayK",
#         quoted_amount_in=99851156,
#         mint_in="So11111111111111111111111111111111111111112",
#         mint_out="Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
#         slippage_bps=100,
#     )
#     print(result)

# SwapHop(
#     dex="meteora",
#     pool_address=Pubkey(
#         HULPH39ikTov5n4AKVCbrPTG1rStXCcsdvu7Q1QpuayK,
#     ),
#     mint_in=Pubkey(
#         So11111111111111111111111111111111111111112,
#     ),
#     mint_out=Pubkey(
#         Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB,
#     ),
#     quoted_amount_in=18,
#     quoted_amount_out=0,
#     pool_accounts={
#         "pool_state": "HULPH39ikTov5n4AKVCbrPTG1rStXCcsdvu7Q1QpuayK",
#         "bin_array_bitmap_ext": "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
#         "bin_array_bitmap_ext_writable": False,
#         "reserve_x": "Fh3iTohwFGKcq1dUczBgS29kR893P9zwUJq3ChZVc4Zo",
#         "reserve_y": "HJSr8J9UkPqs6ayx4232NiAv73uaaPgTXU3auvAf6FiV",
#         "oracle": "6yaX8jkDxiLA1c9smaATbCnbszs1DDP9ZkdE3wBnXKsa",
#         "bin_arrays": ["7dd1bMCLZvVxVcHCjM1yfyhwjdMzVVcXotNTjdejSTqJ"],
#         "token_x_mint": "So11111111111111111111111111111111111111112",
#         "token_y_mint": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
#         "token_x_program": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
#         "token_y_program": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
#         "event_authority": "D1ZN9Wj1fRSUQfCjhvnu1hqDMT7hzjzBBpi12nVniYD6",
#         "host_fee_in": "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo",
#     },
#     min_amount_out=0,
# )
