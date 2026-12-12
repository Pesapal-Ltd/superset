# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.
"""HTTP client for the external model score feedback API.

Handles connection pooling, Redis-cached Bearer JWT authentication with
proactive expiry refresh, single-flight 401 re-authentication, lookup caching,
and bounded retries strictly limited to transient network, 5xx, and 409 errors.
"""
from __future__ import annotations

import hashlib
import logging
import random
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from urllib.parse import quote, urlparse

import requests
from requests.adapters import HTTPAdapter

from superset.extensions import cache_manager
from superset.model_score_review.exceptions import (
    ConfigurationError,
    UpstreamAuthError,
    UpstreamConflictError,
    UpstreamNotFoundError,
    UpstreamServiceError,
    UpstreamValidationError,
)

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 5
_RETRYABLE_STATUS_CODES = frozenset({409, 500, 502, 503, 504})
_MAX_ERROR_MESSAGE_LEN = 300

_SESSION_LOCK = threading.Lock()
_SESSIONS: dict[bool, requests.Session] = {}


def _get_pooled_session(verify_ssl: bool) -> requests.Session:
    """Return a process-scoped pooled requests.Session for the given TLS setting."""
    with _SESSION_LOCK:
        session = _SESSIONS.get(verify_ssl)
        if session is None:
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            session.verify = verify_ssl
            _SESSIONS[verify_ssl] = session
        return session


def _extract_safe_error_message(response: requests.Response) -> str:
    """Extract a concise, sanitized error message from an upstream response."""
    try:
        payload = response.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        for key in ("message", "error", "detail", "title"):
            raw = payload.get(key)
            if isinstance(raw, str) and raw.strip():
                return raw.strip()[:_MAX_ERROR_MESSAGE_LEN]
        errors = payload.get("errors")
        if isinstance(errors, list) and errors:
            first = str(errors[0]).strip()
            if first:
                return first[:_MAX_ERROR_MESSAGE_LEN]
        if isinstance(errors, dict) and errors:
            first_key = next(iter(errors))
            return f"{first_key}: {errors[first_key]}"[:_MAX_ERROR_MESSAGE_LEN]

    return f"Feedback service request failed (HTTP {response.status_code})."


def _normalize_lookup_list(payload: Any) -> list[dict[str, Any]]:
    """Normalize lookup endpoint payload into a list of dicts."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("items", "data", "result", "results"):
            nested = payload.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
    return []


def _validate_base_url(base_url: str, *, allow_http: bool) -> str:
    """Validate and normalize the configured external API base URL."""
    cleaned = base_url.strip().rstrip("/")
    if not cleaned:
        raise ConfigurationError(
            "Model score review API base URL is not configured."
        )
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ConfigurationError(
            "Model score review API base URL must be a valid HTTP(S) URL."
        )
    if parsed.scheme == "http" and not allow_http:
        raise ConfigurationError(
            "Model score review API base URL must use HTTPS unless "
            "MODEL_SCORE_REVIEW_ALLOW_HTTP is enabled."
        )
    if parsed.username or parsed.password:
        raise ConfigurationError(
            "Model score review API base URL must not embed credentials."
        )
    return cleaned


class ModelScoreFeedbackClient:
    """Resilient client for the external model score feedback REST API."""

    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        timeout_seconds: int = 15,
        verify_ssl: bool = True,
        allow_http: bool = False,
        token_buffer_seconds: int = 60,
        lookup_cache_ttl_seconds: int = 300,
        max_retries: int = 2,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = _validate_base_url(base_url, allow_http=allow_http)
        self.username = username.strip()
        self.password = password
        if not self.username or not self.password:
            raise ConfigurationError(
                "Model score review API credentials are not configured."
            )
        self.timeout_seconds = max(1, int(timeout_seconds))
        self.verify_ssl = verify_ssl
        self.token_buffer_seconds = max(0, int(token_buffer_seconds))
        self.lookup_cache_ttl_seconds = max(10, int(lookup_cache_ttl_seconds))
        self.max_retries = max(0, int(max_retries))
        self._session = session or _get_pooled_session(verify_ssl)

        # Scope cache keys to base URL + service account so config rotations take effect.
        digest = hashlib.sha256(
            f"{self.base_url}|{self.username}".encode()
        ).hexdigest()[:16]
        self._token_cache_key = f"model_score_review:jwt:{digest}"
        self._token_lock_key = f"model_score_review:jwt_lock:{digest}"
        self._lookup_cache_key = f"model_score_review:lookups:{digest}"

    @classmethod
    def from_app_config(
        cls,
        config: Mapping[str, Any],
        *,
        session: requests.Session | None = None,
    ) -> ModelScoreFeedbackClient:
        """Build a client instance from Flask app configuration."""
        return cls(
            base_url=str(config.get("MODEL_SCORE_REVIEW_API_BASE_URL", "")),
            username=str(config.get("MODEL_SCORE_REVIEW_API_USERNAME", "")),
            password=str(config.get("MODEL_SCORE_REVIEW_API_PASSWORD", "")),
            timeout_seconds=int(
                config.get("MODEL_SCORE_REVIEW_API_TIMEOUT_SECONDS", 15)
            ),
            verify_ssl=bool(
                config.get("MODEL_SCORE_REVIEW_API_VERIFY_SSL", True)
            ),
            allow_http=bool(config.get("MODEL_SCORE_REVIEW_ALLOW_HTTP", False)),
            token_buffer_seconds=int(
                config.get("MODEL_SCORE_REVIEW_TOKEN_BUFFER_SECONDS", 60)
            ),
            lookup_cache_ttl_seconds=int(
                config.get("MODEL_SCORE_REVIEW_LOOKUP_CACHE_TTL_SECONDS", 300)
            ),
            session=session,
        )

    @contextmanager
    def _token_refresh_lock(self) -> Iterator[None]:
        """Acquire a short distributed lock when Redis cache is active."""
        backend = getattr(cache_manager.cache, "cache", None)
        redis_client = getattr(backend, "_write_client", None) or getattr(
            backend, "_client", None
        )
        lock = None
        acquired = False
        if redis_client is not None and hasattr(redis_client, "lock"):
            try:
                lock = redis_client.lock(
                    self._token_lock_key, timeout=10, blocking_timeout=5
                )
                acquired = bool(lock.acquire(blocking=True))
            except Exception:  # pylint: disable=broad-except
                lock = None
                acquired = False
        try:
            yield
        finally:
            if lock is not None and acquired:
                try:
                    lock.release()
                except Exception:  # pylint: disable=broad-except
                    pass

    def _invalidate_token(self) -> None:
        try:
            cache_manager.cache.delete(self._token_cache_key)
        except Exception:  # pylint: disable=broad-except
            logger.debug("Could not delete cached model score review token.")

    def _fetch_token(self) -> str:
        """Authenticate via POST /api/v1/auth/login and cache the Bearer JWT."""
        url = f"{self.base_url}/api/v1/auth/login"
        try:
            resp = self._session.post(
                url,
                json={
                    "usernameOrEmail": self.username,
                    "password": self.password,
                },
                timeout=(_CONNECT_TIMEOUT_SECONDS, self.timeout_seconds),
                verify=self.verify_ssl,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            logger.warning(
                "Model score review login transport failure: %s",
                type(exc).__name__,
            )
            raise UpstreamServiceError(
                "Unable to reach the feedback service for authentication."
            ) from exc

        if resp.status_code in (401, 403):
            logger.error(
                "Model score review service account authentication rejected (HTTP %s).",
                resp.status_code,
            )
            raise UpstreamAuthError(
                "Feedback service authentication failed. Contact an administrator."
            )
        if resp.status_code != 200:
            logger.error(
                "Model score review login returned unexpected status %s.",
                resp.status_code,
            )
            raise UpstreamServiceError(
                "Feedback service authentication returned an unexpected error."
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise UpstreamAuthError(
                "Feedback service returned an invalid authentication response."
            ) from exc

        token = data.get("accessToken") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise UpstreamAuthError(
                "Feedback service authentication response did not contain a token."
            )

        expires_raw = data.get("expiresInSeconds", 3600)
        try:
            expires_in = int(expires_raw)
        except (TypeError, ValueError):
            expires_in = 3600

        ttl = max(60, expires_in - self.token_buffer_seconds)
        try:
            cache_manager.cache.set(self._token_cache_key, token, timeout=ttl)
        except Exception:  # pylint: disable=broad-except
            logger.debug("Unable to cache model score review token in Redis.")
        return token

    def get_token(self, *, force_refresh: bool = False) -> str:
        """Return a valid Bearer JWT from Redis cache or fetch a fresh one."""
        if not force_refresh:
            try:
                cached = cache_manager.cache.get(self._token_cache_key)
            except Exception:  # pylint: disable=broad-except
                cached = None
            if isinstance(cached, str) and cached:
                return cached

        with self._token_refresh_lock():
            if not force_refresh:
                try:
                    cached = cache_manager.cache.get(self._token_cache_key)
                except Exception:  # pylint: disable=broad-except
                    cached = None
                if isinstance(cached, str) and cached:
                    return cached
            return self._fetch_token()

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        read_timeout: int | None = None,
    ) -> tuple[int, Any]:
        """Execute an authenticated HTTP request with 401 refresh and bounded retries."""
        url = f"{self.base_url}{path}"
        timeout = (_CONNECT_TIMEOUT_SECONDS, read_timeout or self.timeout_seconds)
        reauthenticated = False

        for attempt in range(self.max_retries + 1):
            token = self.get_token(force_refresh=False)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if json_body is not None:
                headers["Content-Type"] = "application/json"

            try:
                resp = self._session.request(
                    method=method,
                    url=url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=timeout,
                    verify=self.verify_ssl,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                logger.warning(
                    "Model score review %s %s transport error (attempt %s/%s): %s",
                    method,
                    path,
                    attempt + 1,
                    self.max_retries + 1,
                    type(exc).__name__,
                )
                if attempt < self.max_retries:
                    self._backoff_sleep(attempt)
                    continue
                raise UpstreamServiceError(
                    "Feedback service is temporarily unreachable. Please retry."
                ) from exc

            # Re-authenticate once on 401 Unauthorized without consuming retry budget.
            if resp.status_code == 401 and not reauthenticated:
                reauthenticated = True
                logger.info(
                    "Model score review token rejected (401); refreshing token."
                )
                self._invalidate_token()
                token = self.get_token(force_refresh=True)
                headers["Authorization"] = f"Bearer {token}"
                try:
                    resp = self._session.request(
                        method=method,
                        url=url,
                        params=params,
                        json=json_body,
                        headers=headers,
                        timeout=timeout,
                        verify=self.verify_ssl,
                        allow_redirects=False,
                    )
                except requests.RequestException as exc:
                    raise UpstreamServiceError(
                        "Feedback service is temporarily unreachable after token refresh."
                    ) from exc

            # Block redirects so Bearer tokens are never forwarded to another host.
            if 300 <= resp.status_code < 400:
                logger.error(
                    "Model score review %s %s received unexpected redirect (%s).",
                    method,
                    path,
                    resp.status_code,
                )
                raise UpstreamServiceError(
                    "Feedback service returned an unexpected redirect."
                )

            if resp.status_code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                logger.warning(
                    "Model score review %s %s returned HTTP %s (attempt %s/%s); retrying.",
                    method,
                    path,
                    resp.status_code,
                    attempt + 1,
                    self.max_retries + 1,
                )
                self._backoff_sleep(attempt)
                continue

            if resp.status_code == 401:
                raise UpstreamAuthError(
                    "Feedback service authentication failed. Contact an administrator."
                )
            if resp.status_code == 403:
                raise UpstreamAuthError(
                    "Configured feedback service account lacks required role."
                )
            if resp.status_code == 404:
                raise UpstreamNotFoundError(_extract_safe_error_message(resp))
            if resp.status_code in (400, 422):
                raise UpstreamValidationError(_extract_safe_error_message(resp))
            if resp.status_code == 409:
                raise UpstreamConflictError(
                    "Concurrent edit detected while saving review. Please retry."
                )
            if resp.status_code >= 500:
                raise UpstreamServiceError(
                    "Feedback service encountered an internal error. Please retry."
                )
            if not resp.ok:
                raise UpstreamServiceError(_extract_safe_error_message(resp))

            try:
                return resp.status_code, resp.json()
            except ValueError as exc:
                raise UpstreamServiceError(
                    "Feedback service returned an unreadable response."
                ) from exc

        raise UpstreamServiceError(
            "Feedback service request failed after maximum retries."
        )

    @staticmethod
    def _backoff_sleep(attempt: int) -> None:
        delay = 0.25 * (2**attempt) + random.uniform(0.0, 0.15)  # noqa: S311
        time.sleep(delay)

    def get_lookups(self, *, force_refresh: bool = False) -> dict[str, list[dict[str, Any]]]:
        """Return active feedback statuses, reason categories, and sources."""
        if not force_refresh:
            try:
                cached = cache_manager.cache.get(self._lookup_cache_key)
            except Exception:  # pylint: disable=broad-except
                cached = None
            if (
                isinstance(cached, dict)
                and "statuses" in cached
                and "reason_categories" in cached
                and "sources" in cached
            ):
                return cached

        _, statuses_raw = self._request("GET", "/api/v1/feedback/lookups/statuses")
        _, reasons_raw = self._request(
            "GET",
            "/api/v1/feedback/lookups/reason-categories",
            params={"includeInactive": "false"},
        )
        _, sources_raw = self._request(
            "GET",
            "/api/v1/feedback/lookups/sources",
            params={"includeInactive": "false"},
        )

        lookups = {
            "statuses": _normalize_lookup_list(statuses_raw),
            "reason_categories": [
                item
                for item in _normalize_lookup_list(reasons_raw)
                if item.get("active", True) is not False
                and item.get("isActive", True) is not False
            ],
            "sources": [
                item
                for item in _normalize_lookup_list(sources_raw)
                if item.get("active", True) is not False
                and item.get("isActive", True) is not False
            ],
        }

        try:
            cache_manager.cache.set(
                self._lookup_cache_key,
                lookups,
                timeout=self.lookup_cache_ttl_seconds,
            )
        except Exception:  # pylint: disable=broad-except
            logger.debug("Unable to cache model score review lookups in Redis.")
        return lookups

    def submit_single(
        self,
        payload: dict[str, Any],
        *,
        is_reclassification: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        """Submit or reclassify feedback for a single confirmation code."""
        if is_reclassification:
            confirmation_code = str(payload["confirmationCode"])
            encoded_code = quote(confirmation_code, safe="")
            body = {
                k: v for k, v in payload.items() if k != "confirmationCode"
            }
            status_code, data = self._request(
                "PUT",
                f"/api/v1/feedback/{encoded_code}",
                json_body=body,
            )
        else:
            status_code, data = self._request(
                "POST",
                "/api/v1/feedback",
                json_body=payload,
            )

        if not isinstance(data, dict):
            raise UpstreamServiceError(
                "Feedback service returned an unexpected response structure."
            )
        return status_code, data

    def submit_batch(
        self, items: list[dict[str, Any]]
    ) -> tuple[int, dict[str, Any]]:
        """Submit 1..500 feedback items via POST /api/v1/feedback/batch."""
        status_code, data = self._request(
            "POST",
            "/api/v1/feedback/batch",
            json_body={"items": items},
            read_timeout=max(self.timeout_seconds, 30),
        )
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise UpstreamServiceError(
                "Feedback service returned an unexpected batch response structure."
            )
        return status_code, data
