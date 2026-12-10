from abc import ABC, abstractmethod

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEX_REGISTRY = {}


def register_dex(name):
    def decorator(fetcher_class):
        DEX_REGISTRY[name.upper()] = fetcher_class()
        return fetcher_class

    return decorator


class BaseDexFetcher(ABC):
    dex_name = ""
    api_url = ""

    def __init__(self, timeout: int = 30):
        self.timeout = timeout
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            )
        }
        self.session = None
        self._create_session()

    def _create_session(self):
        retry = Retry(
            total=5,
            connect=5,
            read=5,
            status=5,
            backoff_factor=2,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET"],
            raise_on_status=False,
        )

        adapter = HTTPAdapter(
            max_retries=retry,
            pool_connections=10,
            pool_maxsize=10,
        )

        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def get_json(self, params=None):
        self._check_and_recreate_session()

        response = self.session.get(
            self.api_url,
            params=params,
            timeout=self.timeout,
        )
        response.raise_for_status()

        try:
            return response.json()
        except ValueError:
            preview = response.text[:200].replace("\n", " ")
            raise ValueError(
                f"Non-JSON response (HTTP {response.status_code}): {preview!r}"
            )

    def close(self):
        if self.session is not None:
            self.session.close()
            self.session = None

    def _check_and_recreate_session(self):
        if self.session is None:
            self._create_session()

    @abstractmethod
    def fetch_pools(self) -> list[dict]:
        pass
