import os
from collections.abc import Mapping
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[4] / ".env")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

BASE_URL = os.getenv("DEX_SERVICE_URL", "http://127.0.0.1:3001")
REQUEST_TIMEOUT_SECONDS = 3.0


def get_meteora_active_bin_price(pool_address):
    api_key = os.getenv("DJANGO_API_KEY")
    if not api_key:
        raise RuntimeError("DJANGO_API_KEY is not configured")

    if not pool_address:
        raise ValueError("pool_address is required")

    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = client.post(
                f"{BASE_URL}/api/v1/meteora/active-bin-price",
                headers={"x-api-key": api_key},
                json={"pool_info": {"pool_address": str(pool_address)}},
            )
            response.raise_for_status()
            return response.json()
    except httpx.TimeoutException as exc:
        raise TimeoutError(
            f"Meteora active-bin price request timed out after "
            f"{REQUEST_TIMEOUT_SECONDS:g} seconds"
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise RuntimeError(
            f"HTTP {exc.response.status_code}: {exc.response.text}"
        ) from exc
    except httpx.RequestError as exc:
        raise RuntimeError(f"Request failed: {exc}") from exc


# if __name__ == "__main__":
#     result = get_meteora_active_bin_price(
#         {"pool_address": "EtPcWELeHvrwaUwESUJTtvSAtmJS4DRbqtzMcY82s58J"}
#     )
#     print(result)
