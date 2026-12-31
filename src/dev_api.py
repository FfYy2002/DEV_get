"""Forem/DEV API client with retry and throttling behavior."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin

import requests

LOGGER = logging.getLogger(__name__)


class ForemAPIError(RuntimeError):
    """Raised when the Forem API cannot return a usable response."""


@dataclass(frozen=True)
class RetryConfig:
    timeout_seconds: float = 30.0
    max_attempts: int = 6
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 120.0
    rate_limit_delay_seconds: float = 60.0
    request_interval_seconds: float = 0.35


@dataclass
class APIRequestRecord:
    requested_at: str
    method: str
    url: str
    path: str
    params: dict[str, Any] | None
    status_code: int | None
    attempt: int
    elapsed_ms: int
    result_type: str
    item_count: int | None
    retryable: bool
    error: str

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["params"] = "" if self.params is None else "&".join(
            f"{key}={value}" for key, value in sorted(self.params.items())
        )
        return row


class ForemClient:
    """Small Forem API v1 client for the DEV Community endpoints used here."""

    RETRY_STATUSES = {429, 500, 502, 503, 504}

    def __init__(
        self,
        base_url: str = "https://dev.to",
        api_key: str | None = None,
        retry: RetryConfig | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retry = retry or RetryConfig()
        self.session = session or requests.Session()
        self._last_request_at = 0.0
        self.request_log: list[APIRequestRecord] = []

        headers = {"Accept": "application/vnd.forem.api-v1+json"}
        key = api_key if api_key is not None else os.getenv("DEV_API_KEY")
        if key:
            headers["api-key"] = key
        self.session.headers.update(headers)

    def list_articles_by_tag(self, tag: str, page: int, per_page: int) -> list[dict[str, Any]]:
        data = self._get_json("/api/articles", {"tag": tag, "page": page, "per_page": per_page})
        if not isinstance(data, list):
            raise ForemAPIError(f"Expected article list for tag={tag!r}, got {type(data).__name__}")
        return data

    def search_articles(self, query: str, page: int, per_page: int) -> list[dict[str, Any]]:
        data = self._get_json(
            "/api/articles/search",
            {"q": query, "page": page, "per_page": per_page},
        )
        if not isinstance(data, list):
            raise ForemAPIError(f"Expected search list for query={query!r}, got {type(data).__name__}")
        return data

    def get_article(self, article_id: int | str) -> dict[str, Any]:
        data = self._get_json(f"/api/articles/{article_id}", None)
        if not isinstance(data, dict):
            raise ForemAPIError(f"Expected article object for id={article_id!r}, got {type(data).__name__}")
        return data

    def get_article_by_path(self, username: str, slug: str) -> dict[str, Any]:
        data = self._get_json(f"/api/articles/{username}/{slug}", None)
        if not isinstance(data, dict):
            raise ForemAPIError(
                f"Expected article object for path={username}/{slug!r}, got {type(data).__name__}"
            )
        return data

    def _get_json(self, path: str, params: dict[str, Any] | None) -> Any:
        url = urljoin(f"{self.base_url}/", path.lstrip("/"))
        last_error: Exception | None = None

        for attempt in range(1, self.retry.max_attempts + 1):
            self._wait_for_interval()
            requested_at = datetime.now(timezone.utc).isoformat()
            started = time.monotonic()
            try:
                response = self.session.get(
                    url,
                    params=params,
                    timeout=self.retry.timeout_seconds,
                )
                response.encoding = response.encoding or "utf-8"
                elapsed_ms = int((time.monotonic() - started) * 1000)

                if response.status_code in self.RETRY_STATUSES:
                    self._record_request(
                        requested_at,
                        url,
                        path,
                        params,
                        response.status_code,
                        attempt,
                        elapsed_ms,
                        None,
                        True,
                        "",
                    )
                    delay = self._retry_delay(attempt, response)
                    LOGGER.warning(
                        "Retryable DEV API status %s for %s params=%s attempt=%s/%s; sleeping %.1fs",
                        response.status_code,
                        path,
                        params,
                        attempt,
                        self.retry.max_attempts,
                        delay,
                    )
                    if attempt == self.retry.max_attempts:
                        raise ForemAPIError(
                            f"DEV API failed after {attempt} attempts: "
                            f"{response.status_code} {response.text[:500]}"
                        )
                    time.sleep(delay)
                    continue

                response.raise_for_status()
                data = response.json()
                self._record_request(
                    requested_at,
                    url,
                    path,
                    params,
                    response.status_code,
                    attempt,
                    elapsed_ms,
                    data,
                    False,
                    "",
                )
                return data

            except (requests.RequestException, ValueError, ForemAPIError) as exc:
                last_error = exc
                elapsed_ms = int((time.monotonic() - started) * 1000)
                status_code = None
                if isinstance(exc, requests.HTTPError) and exc.response is not None:
                    status_code = exc.response.status_code
                self._record_request(
                    requested_at,
                    url,
                    path,
                    params,
                    status_code,
                    attempt,
                    elapsed_ms,
                    None,
                    False,
                    str(exc),
                )
                LOGGER.error(
                    "DEV API request failed for %s params=%s attempt=%s/%s: %s",
                    path,
                    params,
                    attempt,
                    self.retry.max_attempts,
                    exc,
                )
                if attempt == self.retry.max_attempts:
                    break
                time.sleep(self._retry_delay(attempt, None))

        raise ForemAPIError(f"DEV API request failed for {path} params={params}: {last_error}")

    def _wait_for_interval(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        wait = self.retry.request_interval_seconds - elapsed
        if wait > 0:
            time.sleep(wait)
        self._last_request_at = time.monotonic()

    def _retry_delay(self, attempt: int, response: requests.Response | None) -> float:
        retry_after = self._parse_retry_after(response)
        if response is not None and response.status_code == 429:
            delay = max(retry_after or 0.0, self.retry.rate_limit_delay_seconds)
            return min(delay, self.retry.max_delay_seconds)
        if retry_after is not None:
            return min(retry_after, self.retry.max_delay_seconds)
        return min(
            self.retry.base_delay_seconds * (2 ** (attempt - 1)),
            self.retry.max_delay_seconds,
        )

    @staticmethod
    def _parse_retry_after(response: requests.Response | None) -> float | None:
        if response is None:
            return None
        value = response.headers.get("Retry-After")
        if not value:
            return None
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                retry_time = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                return None
            return max(0.0, retry_time.timestamp() - time.time())

    def _record_request(
        self,
        requested_at: str,
        url: str,
        path: str,
        params: dict[str, Any] | None,
        status_code: int | None,
        attempt: int,
        elapsed_ms: int,
        data: Any,
        retryable: bool,
        error: str,
    ) -> None:
        if isinstance(data, list):
            result_type = "list"
            item_count = len(data)
        elif isinstance(data, dict):
            result_type = "object"
            item_count = 1
        else:
            result_type = ""
            item_count = None
        self.request_log.append(
            APIRequestRecord(
                requested_at=requested_at,
                method="GET",
                url=url,
                path=path,
                params=dict(params) if params else None,
                status_code=status_code,
                attempt=attempt,
                elapsed_ms=elapsed_ms,
                result_type=result_type,
                item_count=item_count,
                retryable=retryable,
                error=error,
            )
        )
