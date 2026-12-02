from abc import ABC, abstractmethod

import requests

DEX_REGISTRY = {}


def register_dex(name):
    def decorator(cls):
        DEX_REGISTRY[name.upper()] = cls()
        return cls

    return decorator


class BaseDexFetcher(ABC):
    dex_name = ""
    api_url = ""

    def get_json(self, params=None):
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        response = requests.get(
            self.api_url, params=params, headers=headers, timeout=30
        )
        response.raise_for_status()

        try:
            return response.json()
        except ValueError:
            preview = response.text[:200].replace("\n", " ")
            raise ValueError(
                f"Non-JSON response (HTTP {response.status_code}): {preview!r}"
            )

    @abstractmethod
    def fetch_pools(self) -> list[dict]:
        pass
