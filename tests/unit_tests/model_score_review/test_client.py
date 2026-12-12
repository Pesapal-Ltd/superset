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
"""Unit tests for ModelScoreFeedbackClient."""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from superset.model_score_review.client import ModelScoreFeedbackClient
from superset.model_score_review.exceptions import (
    ConfigurationError,
    UpstreamAuthError,
    UpstreamConflictError,
    UpstreamNotFoundError,
    UpstreamServiceError,
    UpstreamValidationError,
)


class _DictCache:
    """Minimal in-memory cache stand-in for cache_manager.cache."""

    def __init__(self) -> None:
        self.store: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}
        self.cache = None

    def get(self, key: str) -> Any:
        return self.store.get(key)

    def set(self, key: str, value: Any, timeout: int = 0) -> None:
        self.store[key] = value
        self.ttls[key] = timeout

    def delete(self, key: str) -> None:
        self.store.pop(key, None)


def _mock_response(
    status_code: int, json_body: Any = None, *, ok: bool | None = None
) -> MagicMock:
    resp = MagicMock(spec=requests.Response)
    resp.status_code = status_code
    resp.ok = (200 <= status_code < 300) if ok is None else ok
    if isinstance(json_body, Exception):
        resp.json.side_effect = json_body
    else:
        resp.json.return_value = json_body
    return resp


def test_base_url_rejects_http_by_default() -> None:
    with pytest.raises(ConfigurationError, match="HTTPS"):
        ModelScoreFeedbackClient(
            base_url="http://feedback.internal:8085",
            username="service@example.com",
            password="secret",
            allow_http=False,
        )


def test_base_url_rejects_embedded_credentials() -> None:
    with pytest.raises(ConfigurationError, match="embed credentials"):
        ModelScoreFeedbackClient(
            base_url="https://user:pass@feedback.example.com",
            username="service@example.com",
            password="secret",
        )


def test_token_caching_and_expiry_buffer() -> None:
    fake_cache = _DictCache()
    session = MagicMock(spec=requests.Session)
    session.post.return_value = _mock_response(
        200,
        {
            "accessToken": "jwt-token-1",
            "tokenType": "Bearer",
            "expiresInSeconds": 3600,
        },
    )

    with patch(
        "superset.model_score_review.client.cache_manager"
    ) as mock_cm:
        mock_cm.cache = fake_cache
        client = ModelScoreFeedbackClient(
            base_url="https://feedback.example.com",
            username="analyst@example.com",
            password="secret",
            token_buffer_seconds=60,
            session=session,
        )
        t1 = client.get_token()
        t2 = client.get_token()

    assert t1 == "jwt-token-1"
    assert t2 == "jwt-token-1"
    assert session.post.call_count == 1
    assert session.post.call_args.kwargs["allow_redirects"] is False
    assert fake_cache.ttls[client._token_cache_key] == 3540


def test_401_triggers_single_reauthentication_and_retry() -> None:
    fake_cache = _DictCache()
    session = MagicMock(spec=requests.Session)
    session.post.side_effect = [
        _mock_response(200, {"accessToken": "stale-token", "expiresInSeconds": 3600}),
        _mock_response(200, {"accessToken": "fresh-token", "expiresInSeconds": 3600}),
    ]
    session.request.side_effect = [
        _mock_response(401, {"message": "Expired token"}),
        _mock_response(200, {"confirmationCode": "CONF-1", "evaluationOutcome": "TP"}),
    ]

    with patch(
        "superset.model_score_review.client.cache_manager"
    ) as mock_cm:
        mock_cm.cache = fake_cache
        client = ModelScoreFeedbackClient(
            base_url="https://feedback.example.com",
            username="analyst@example.com",
            password="secret",
            session=session,
        )
        status, data = client.submit_single(
            {
                "confirmationCode": "CONF-1",
                "feedbackStatus": "CONFIRMED_FRAUD",
                "reviewedBy": "reviewer@example.com",
            }
        )

    assert status == 200
    assert data["evaluationOutcome"] == "TP"
    assert session.post.call_count == 2
    assert session.request.call_count == 2
    assert session.request.call_args_list[1].kwargs["headers"]["Authorization"] == (
        "Bearer fresh-token"
    )


def test_reclassification_uses_put_and_url_encodes_confirmation_code() -> None:
    fake_cache = _DictCache()
    session = MagicMock(spec=requests.Session)
    session.post.return_value = _mock_response(
        200, {"accessToken": "tok", "expiresInSeconds": 3600}
    )
    session.request.return_value = _mock_response(
        200, {"confirmationCode": "CONF/1?x=1", "evaluationOutcome": "FP"}
    )

    with patch(
        "superset.model_score_review.client.cache_manager"
    ) as mock_cm:
        mock_cm.cache = fake_cache
        client = ModelScoreFeedbackClient(
            base_url="https://feedback.example.com",
            username="analyst@example.com",
            password="secret",
            session=session,
        )
        client.submit_single(
            {
                "confirmationCode": "CONF/1?x=1",
                "feedbackStatus": "NOT_FRAUD",
                "reviewedBy": "reviewer@example.com",
            },
            is_reclassification=True,
        )

    call_kwargs = session.request.call_args.kwargs
    assert call_kwargs["method"] == "PUT"
    assert call_kwargs["url"] == (
        "https://feedback.example.com/api/v1/feedback/CONF%2F1%3Fx%3D1"
    )
    assert "confirmationCode" not in call_kwargs["json"]
    assert call_kwargs["allow_redirects"] is False


def test_retries_on_409_and_5xx_but_not_400_or_404() -> None:
    fake_cache = _DictCache()
    session = MagicMock(spec=requests.Session)
    session.post.return_value = _mock_response(
        200, {"accessToken": "tok", "expiresInSeconds": 3600}
    )

    with (
        patch("superset.model_score_review.client.cache_manager") as mock_cm,
        patch("superset.model_score_review.client.time.sleep"),
    ):
        mock_cm.cache = fake_cache
        client = ModelScoreFeedbackClient(
            base_url="https://feedback.example.com",
            username="analyst@example.com",
            password="secret",
            max_retries=2,
            session=session,
        )

        # 409 retries and succeeds on second attempt.
        session.request.side_effect = [
            _mock_response(409, {"message": "Conflict"}),
            _mock_response(200, {"confirmationCode": "C1", "evaluationOutcome": "TP"}),
        ]
        status, data = client.submit_single({"confirmationCode": "C1"})
        assert status == 200
        assert data["evaluationOutcome"] == "TP"
        assert session.request.call_count == 2

        # 409 exhausts retries -> UpstreamConflictError.
        session.request.reset_mock()
        session.request.side_effect = [
            _mock_response(409, {"message": "Conflict"}),
            _mock_response(409, {"message": "Conflict"}),
            _mock_response(409, {"message": "Conflict"}),
        ]
        with pytest.raises(UpstreamConflictError):
            client.submit_single({"confirmationCode": "C1"})
        assert session.request.call_count == 3

        # 400 fails immediately without retrying.
        session.request.reset_mock()
        session.request.side_effect = [
            _mock_response(400, {"message": "Incompatible reason category"})
        ]
        with pytest.raises(UpstreamValidationError, match="Incompatible reason"):
            client.submit_single({"confirmationCode": "C1"})
        assert session.request.call_count == 1

        # 404 fails immediately without retrying.
        session.request.reset_mock()
        session.request.side_effect = [
            _mock_response(404, {"message": "Transaction not found"})
        ]
        with pytest.raises(UpstreamNotFoundError, match="not found"):
            client.submit_single({"confirmationCode": "C-MISSING"})
        assert session.request.call_count == 1


def test_redirects_and_403_are_rejected() -> None:
    fake_cache = _DictCache()
    session = MagicMock(spec=requests.Session)
    session.post.return_value = _mock_response(
        200, {"accessToken": "tok", "expiresInSeconds": 3600}
    )

    with patch("superset.model_score_review.client.cache_manager") as mock_cm:
        mock_cm.cache = fake_cache
        client = ModelScoreFeedbackClient(
            base_url="https://feedback.example.com",
            username="analyst@example.com",
            password="secret",
            max_retries=0,
            session=session,
        )

        session.request.return_value = _mock_response(302, None)
        with pytest.raises(UpstreamServiceError, match="redirect"):
            client.submit_single({"confirmationCode": "C1"})

        session.request.return_value = _mock_response(403, {"message": "Forbidden"})
        with pytest.raises(UpstreamAuthError, match="lacks required role"):
            client.submit_single({"confirmationCode": "C1"})


def test_lookups_are_fetched_and_cached() -> None:
    fake_cache = _DictCache()
    session = MagicMock(spec=requests.Session)
    session.post.return_value = _mock_response(
        200, {"accessToken": "tok", "expiresInSeconds": 3600}
    )
    session.request.side_effect = [
        _mock_response(
            200, [{"statusCode": "CONFIRMED_FRAUD", "displayName": "Confirmed Fraud"}]
        ),
        _mock_response(
            200,
            [
                {
                    "categoryCode": "STOLEN_CARD",
                    "displayName": "Stolen Card",
                    "appliesToStatusCode": "CONFIRMED_FRAUD",
                    "active": True,
                },
                {
                    "categoryCode": "OLD_CODE",
                    "displayName": "Old",
                    "appliesToStatusCode": None,
                    "active": False,
                },
            ],
        ),
        _mock_response(
            200, [{"sourceCode": "RISK_REVIEW", "displayName": "Risk Team Review"}]
        ),
    ]

    with patch("superset.model_score_review.client.cache_manager") as mock_cm:
        mock_cm.cache = fake_cache
        client = ModelScoreFeedbackClient(
            base_url="https://feedback.example.com",
            username="analyst@example.com",
            password="secret",
            lookup_cache_ttl_seconds=300,
            session=session,
        )
        first = client.get_lookups()
        second = client.get_lookups()

    assert first == second
    assert len(first["statuses"]) == 1
    assert [r["categoryCode"] for r in first["reason_categories"]] == ["STOLEN_CARD"]
    assert session.request.call_count == 3
