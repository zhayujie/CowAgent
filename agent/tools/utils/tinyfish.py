"""Synchronous TinyFish transport shared by web_search and web_fetch.

Search: GET https://api.search.tinyfish.ai (https://docs.tinyfish.ai/tinysearch/api/search)
Fetch:  POST https://api.fetch.tinyfish.ai (https://docs.tinyfish.ai/tinyfetch/api/fetch)
Both take the key in the X-API-Key header, so it never appears in a URL.
Every request names CowAgent in X-TF-Client-Name so TinyFish can attribute the traffic.
"""

import json
import os

import requests
from urllib3.exceptions import ReadTimeoutError

from common.media_download import MediaTooLargeError, read_response
from agent import env_layers

SEARCH_URL = "https://api.search.tinyfish.ai"
FETCH_URL = "https://api.fetch.tinyfish.ai"
CLIENT_NAME = "cowagent"


class TinyFishError(Exception):
    """Safe to show to the caller; never includes the API key or a response body."""


def api_key(config: dict) -> str:
    tools = config.get("tools")
    search = tools.get("web_search") if isinstance(tools, dict) else None
    value = search.get("tinyfish_api_key") if isinstance(search, dict) else None
    key = value.strip() if isinstance(value, str) else ""
    return env_layers.override("TINYFISH_API_KEY") or key or os.environ.get("TINYFISH_API_KEY", "").strip()


def text(value, key: str) -> str:
    if not isinstance(value, str):
        return ""
    return value.replace(key, "[REDACTED]") if key else value


def _check_status(response, **kwargs):
    status = response.status_code
    if status == 200:
        return
    # Reject before Requests can read a redirect body to prepare Response.next.
    response.close()
    if status == 401:
        raise TinyFishError("Invalid TinyFish API key.")
    if status == 402:
        raise TinyFishError("TinyFish returned HTTP 402 (INSUFFICIENT_CREDITS).")
    if status == 429:
        raise TinyFishError("TinyFish returned HTTP 429 (RATE_LIMIT_EXCEEDED).")
    raise TinyFishError(f"TinyFish returned HTTP {status}.")


def request_json(method: str, url: str, key: str, *, params: dict = None, payload: dict = None,
                 connect_timeout: int, read_timeout: int, max_bytes: int, read_seconds: int) -> dict:
    if not key:
        raise TinyFishError("Set tools.web_search.tinyfish_api_key or TINYFISH_API_KEY.")
    try:
        response = requests.request(
            method, url, params=params, json=payload,
            headers={"X-API-Key": key, "X-TF-Client-Name": CLIENT_NAME,
                     "Accept": "application/json", "Accept-Encoding": "identity"},
            timeout=(connect_timeout, read_timeout), stream=True, allow_redirects=False,
            hooks={"response": _check_status},
        )
        try:
            body = read_response(response, max_bytes, max_seconds=read_seconds)
        except requests.Timeout:
            raise TinyFishError(f"Reading the TinyFish response timed out after {read_seconds}s.") from None
        except requests.ConnectionError as exc:
            # Requests wraps socket read timeouts in ConnectionError while iterating the body.
            if isinstance(exc.__context__, ReadTimeoutError):
                raise TinyFishError(f"TinyFish request timed out after {read_timeout}s.") from None
            raise
        data = json.loads(body)
    except requests.ConnectTimeout:
        raise TinyFishError(f"TinyFish connection timed out after {connect_timeout}s.") from None
    except requests.Timeout:
        raise TinyFishError(f"TinyFish request timed out after {read_timeout}s.") from None
    except OSError:
        # Includes RequestException and invalid CA bundle paths. Don't echo the request.
        raise TinyFishError("Failed to connect to or read from TinyFish.") from None
    except MediaTooLargeError:
        raise TinyFishError("TinyFish response exceeded the download limit.") from None
    except (ValueError, RecursionError):
        raise TinyFishError("Invalid TinyFish response.") from None
    if not isinstance(data, dict):
        raise TinyFishError("Invalid TinyFish response.")
    return data
