"""HTTP helpers with retries, UTF-8 decoding, and polite delays."""
from __future__ import annotations

import sys
import time
from typing import Optional

import requests

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124 Safari/537.36"
)


class HttpClient:
    def __init__(self, user_agent: str = DEFAULT_UA, delay: float = 0.3, timeout: int = 60):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "*/*"})
        self.delay = delay
        self.timeout = timeout
        self.requests_made = 0

    def get(self, url: str, tries: int = 8) -> requests.Response:
        last: Optional[object] = None
        for i in range(tries):
            try:
                response = self.session.get(url, timeout=self.timeout)
                self.requests_made += 1
                if self.delay:
                    time.sleep(self.delay)
                if response.status_code in (429, 500, 502, 503, 504):
                    last = response
                    wait = min(60, 2 ** (i + 1))
                    retry_after = response.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit():
                        wait = max(wait, int(retry_after))
                    print(f"  HTTP {response.status_code} on {url}; retrying in {wait:.0f}s", file=sys.stderr)
                    time.sleep(wait)
                    continue
                response.encoding = "utf-8"
                return response
            except requests.RequestException as exc:
                last = exc
                time.sleep(min(60, 2 ** (i + 1)))
        if isinstance(last, requests.Response):
            last.encoding = "utf-8"
            return last
        raise RuntimeError(f"failed to fetch {url}: {last}")
