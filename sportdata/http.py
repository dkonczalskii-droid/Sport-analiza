import time
import requests
from .config import USER_AGENT

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT
_last_call = {}


def get_json(url, params=None, headers=None, rate_key=None, min_interval=0.0, retries=4):
    """GET z ponawianiem i limitem tempa: min. `min_interval` s między wywołaniami w grupie `rate_key`."""
    for attempt in range(retries):
        if rate_key:
            wait = _last_call.get(rate_key, 0) + min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        r = session.get(url, params=params, headers=headers, timeout=30)
        if rate_key:
            _last_call[rate_key] = time.monotonic()
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(min(60, int(r.headers.get("Retry-After", 0) or 15 * (attempt + 1))))
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()
    return None
