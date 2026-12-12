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
"""Unit tests for Model Score Review schemas and service orchestration."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask, g
from marshmallow import ValidationError as MarshmallowValidationError

from superset.exceptions import SupersetSecurityException
from superset.model_score_review.exceptions import (
    FeatureDisabledError,
    PermissionDeniedError,
    RateLimitExceededError,
    ReviewValidationError,
)
from superset.model_score_review.schemas import (
    ChartConfigSchema,
    SubmitReviewRequestSchema,
)
from superset.model_score_review.service import (
    authorize_resource_read,
    enforce_rate_limit,
    get_authenticated_reviewer,
    resolve_effective_config,
    submit_reviews,
)

SAMPLE_LOOKUPS = {
    "statuses": [
        {
            "statusId": 0,
            "statusCode": "UNREVIEWED",
            "displayName": "Unreviewed",
            "terminalLabel": False,
            "isFraudLabel": None,
        },
        {
            "statusId": 1,
            "statusCode": "CONFIRMED_FRAUD",
            "displayName": "Confirmed Fraud",
            "terminalLabel": True,
            "isFraudLabel": True,
        },
        {
            "statusId": 2,
            "statusCode": "NOT_FRAUD",
            "displayName": "Not Fraud",
            "terminalLabel": True,
            "isFraudLabel": False,
        },
        {
            "statusId": 3,
            "statusCode": "INCONCLUSIVE",
            "displayName": "Inconclusive",
            "terminalLabel": False,
            "isFraudLabel": None,
        },
    ],
    "reason_categories": [
        {
            "categoryCode": "STOLEN_CARD",
            "displayName": "Stolen Card",
            "appliesToStatusCode": "CONFIRMED_FRAUD",
        },
        {
            "categoryCode": "VERIFIED_CUSTOMER",
            "displayName": "Verified Customer",
            "appliesToStatusCode": "NOT_FRAUD",
        },
        {
            "categoryCode": "OTHER",
            "displayName": "Other",
            "appliesToStatusCode": None,
        },
    ],
    "sources": [
        {"sourceCode": "RISK_REVIEW", "displayName": "Risk Team Review"},
        {
            "sourceCode": "CUSTOMER_VERIFICATION",
            "displayName": "Customer Verification",
        },
    ],
}


def _make_app(**overrides: Any) -> Flask:
    app = Flask(__name__)
    app.config.update(
        {
            "MODEL_SCORE_REVIEW_ENABLED": True,
            "MODEL_SCORE_REVIEW_DEFAULT_CODE_COLUMN": "ConfirmationCode",
            "MODEL_SCORE_REVIEW_ALLOWED_ROLES": [],
            "MODEL_SCORE_REVIEW_DEFAULT_SOURCE_CODE": "RISK_REVIEW",
            "MODEL_SCORE_REVIEW_ALLOW_SOURCE_SELECTION": True,
            "MODEL_SCORE_REVIEW_REQUIRE_REASON_CATEGORY": True,
            "MODEL_SCORE_REVIEW_REQUIRE_NOTES": False,
            "MODEL_SCORE_REVIEW_SHOW_CASE_REFERENCE": True,
            "MODEL_SCORE_REVIEW_ALLOW_INCONCLUSIVE": True,
            "MODEL_SCORE_REVIEW_ALLOW_UNREVIEWED": False,
            "MODEL_SCORE_REVIEW_MAX_BATCH_SIZE": 100,
            "MODEL_SCORE_REVIEW_RATE_LIMIT_MAX": 100,
            "MODEL_SCORE_REVIEW_RATE_LIMIT_WINDOW_SECONDS": 3600,
            "MODEL_SCORE_REVIEW_AUDIT_LOG_ENABLED": False,
            **overrides,
        }
    )
    return app


def _make_user(
    *,
    user_id: int = 7,
    email: str = "jane.doe@example.com",
    first_name: str = "Jane",
    last_name: str = "Doe",
    username: str = "jdoe",
    roles: list[str] | None = None,
    is_anonymous: bool = False,
) -> SimpleNamespace:
    role_objs = [SimpleNamespace(name=r) for r in (roles or ["RiskAnalyst"])]
    return SimpleNamespace(
        id=user_id,
        email=email,
        first_name=first_name,
        last_name=last_name,
        username=username,
        roles=role_objs,
        is_anonymous=is_anonymous,
    )


def test_submit_schema_rejects_spoofed_reviewer_fields() -> None:
    schema = SubmitReviewRequestSchema()
    with pytest.raises(MarshmallowValidationError) as exc_info:
        schema.load(
            {
                "chart_id": 10,
                "items": [{"confirmation_code": "CONF-001"}],
                "feedback_status": "CONFIRMED_FRAUD",
                "reviewedBy": "spoofed@example.com",
            }
        )
    assert "reviewedBy" in exc_info.value.messages


def test_submit_schema_enforces_field_lengths_and_control_chars() -> None:
    schema = SubmitReviewRequestSchema()
    with pytest.raises(MarshmallowValidationError):
        schema.load(
            {
                "chart_id": 10,
                "items": [{"confirmation_code": "CONF\x001"}],
                "feedback_status": "CONFIRMED_FRAUD",
            }
        )
    with pytest.raises(MarshmallowValidationError):
        schema.load(
            {
                "chart_id": 10,
                "items": [{"confirmation_code": "C" * 65}],
                "feedback_status": "CONFIRMED_FRAUD",
            }
        )
    with pytest.raises(MarshmallowValidationError):
        schema.load(
            {
                "chart_id": 10,
                "items": [{"confirmation_code": "CONF-1"}],
                "feedback_status": "CONFIRMED_FRAUD",
                "notes": "x" * 1001,
            }
        )


def test_chart_config_schema_rejects_unknown_keys() -> None:
    schema = ChartConfigSchema()
    with pytest.raises(MarshmallowValidationError):
        schema.load({"enabled": True, "arbitrary_sql": "SELECT 1"})


def test_chart_config_and_submit_schemas_accept_valid_payloads() -> None:
    cfg = ChartConfigSchema().load(
        {
            "enabled": True,
            "confirmation_code_column": " ConfirmationCode ",
            "allowed_roles": [" RiskAnalyst ", ""],
        }
    )
    assert cfg == {
        "enabled": True,
        "confirmation_code_column": "ConfirmationCode",
        "allowed_roles": ["RiskAnalyst"],
    }

    submitted = SubmitReviewRequestSchema().load(
        {
            "chart_id": 107,
            "items": [{"confirmation_code": " CONF-1 "}],
            "feedback_status": " CONFIRMED_FRAUD ",
            "reason_category_code": " STOLEN_CARD ",
            "source_code": " RISK_REVIEW ",
            "notes": " Verified ",
            "case_reference": " CASE-1 ",
        }
    )
    assert submitted["items"] == [
        {"confirmation_code": "CONF-1", "is_reclassification": False}
    ]
    assert submitted["feedback_status"] == "CONFIRMED_FRAUD"
    assert submitted["reason_category_code"] == "STOLEN_CARD"


def test_get_authenticated_reviewer_rejects_guest_and_missing_email() -> None:
    app = _make_app()
    with app.app_context():
        g.user = _make_user()
        with patch(
            "superset.model_score_review.service.security_manager"
        ) as mock_sm:
            mock_sm.is_guest_user.return_value = True
            with pytest.raises(PermissionDeniedError, match="guest"):
                get_authenticated_reviewer()

        g.user = _make_user(email="")
        with patch(
            "superset.model_score_review.service.security_manager"
        ) as mock_sm:
            mock_sm.is_guest_user.return_value = False
            with pytest.raises(ReviewValidationError, match="email"):
                get_authenticated_reviewer()


def test_resolve_effective_config_never_exposes_secrets() -> None:
    app = _make_app(
        MODEL_SCORE_REVIEW_API_BASE_URL="https://internal.example.com",
        MODEL_SCORE_REVIEW_API_USERNAME="svc@example.com",
        MODEL_SCORE_REVIEW_API_PASSWORD="top-secret-password",
    )
    chart = SimpleNamespace(
        id=42,
        params=json.dumps(
            {
                "model_score_review_config": {
                    "enabled": True,
                    "allowed_roles": ["RiskAnalyst"],
                }
            }
        ),
    )
    with app.app_context():
        cfg = resolve_effective_config(chart=chart)

    serialized = json.dumps(cfg)
    assert "top-secret-password" not in serialized
    assert "internal.example.com" not in serialized
    assert "svc@example.com" not in serialized
    assert cfg["enabled"] is True
    assert cfg["confirmation_code_column"] == "ConfirmationCode"
    assert cfg["max_batch_size"] == 100


def test_authorize_resource_read_checks_chart_dashboard_membership_and_access() -> None:
    app = _make_app()
    chart = SimpleNamespace(id=10)
    other_chart = SimpleNamespace(id=99)
    dashboard = SimpleNamespace(id=5, slices=[other_chart])

    with app.app_context():
        with (
            patch("superset.model_score_review.service.db") as mock_db,
            patch(
                "superset.model_score_review.service.security_manager"
            ) as mock_sm,
        ):
            mock_db.session.query.return_value.filter_by.return_value.one_or_none.side_effect = [
                chart,
                dashboard,
            ]
            with pytest.raises(PermissionDeniedError, match="does not belong"):
                authorize_resource_read(chart_id=10, dashboard_id=5)

            # Matching membership but raise_for_access denies.
            dashboard_with_chart = SimpleNamespace(id=5, slices=[chart])
            mock_db.session.query.return_value.filter_by.return_value.one_or_none.side_effect = [
                chart,
                dashboard_with_chart,
            ]
            mock_sm.raise_for_access.side_effect = SupersetSecurityException(
                MagicMock(message="Denied")
            )
            with pytest.raises(PermissionDeniedError, match="access"):
                authorize_resource_read(chart_id=10, dashboard_id=5)


def test_submit_reviews_single_derives_identity_and_enforces_reason_compatibility() -> None:
    app = _make_app()
    chart = SimpleNamespace(
        id=10,
        params=json.dumps(
            {
                "model_score_review_config": {
                    "enabled": True,
                    "allowed_roles": ["RiskAnalyst"],
                }
            }
        ),
    )
    mock_client = MagicMock()
    mock_client.get_lookups.return_value = SAMPLE_LOOKUPS
    mock_client.submit_single.return_value = (
        200,
        {
            "confirmationCode": "CONF-001",
            "feedbackStatus": "CONFIRMED_FRAUD",
            "evaluationOutcome": "TP",
            "rowVersion": 0,
        },
    )

    with app.app_context():
        g.user = _make_user(
            email="analyst@example.com",
            first_name="Alex",
            last_name="Ng",
            roles=["RiskAnalyst"],
        )
        with (
            patch(
                "superset.model_score_review.service.authorize_resource_read",
                return_value=(chart, None),
            ),
            patch(
                "superset.model_score_review.service.security_manager"
            ) as mock_sm,
            patch(
                "superset.model_score_review.service.enforce_rate_limit"
            ),
        ):
            mock_sm.is_guest_user.return_value = False

            # Incompatible reason category rejected before calling upstream.
            with pytest.raises(ReviewValidationError, match="only valid for"):
                submit_reviews(
                    {
                        "chart_id": 10,
                        "items": [
                            {
                                "confirmation_code": "CONF-001",
                                "is_reclassification": False,
                            }
                        ],
                        "feedback_status": "CONFIRMED_FRAUD",
                        "reason_category_code": "VERIFIED_CUSTOMER",
                        "source_code": "RISK_REVIEW",
                        "notes": "Mismatch test",
                    },
                    client=mock_client,
                )
            assert mock_client.submit_single.call_count == 0

            # Valid single submission derives reviewedBy from g.user.email.
            res = submit_reviews(
                {
                    "chart_id": 10,
                    "items": [
                        {
                            "confirmation_code": "CONF-001",
                            "is_reclassification": True,
                        }
                    ],
                    "feedback_status": "confirmed_fraud",
                    "reason_category_code": "STOLEN_CARD",
                    "source_code": None,
                    "notes": "Confirmed unauthorized card use.",
                    "case_reference": "CASE-42",
                },
                client=mock_client,
            )

    assert res["succeeded"] == 1
    assert res["failed"] == 0
    sent_payload = mock_client.submit_single.call_args.args[0]
    assert sent_payload["reviewedBy"] == "analyst@example.com"
    assert sent_payload["reviewerDisplayName"] == "Alex Ng"
    assert sent_payload["feedbackStatus"] == "CONFIRMED_FRAUD"
    assert sent_payload["sourceCode"] == "RISK_REVIEW"
    assert mock_client.submit_single.call_args.kwargs["is_reclassification"] is True


def test_submit_reviews_batch_surfaces_partial_failures() -> None:
    app = _make_app()
    chart = SimpleNamespace(
        id=10,
        params=json.dumps({"model_score_review_config": {"enabled": True}}),
    )
    mock_client = MagicMock()
    mock_client.get_lookups.return_value = SAMPLE_LOOKUPS
    mock_client.submit_batch.return_value = (
        200,
        {
            "totalItems": 2,
            "succeeded": 1,
            "failed": 1,
            "results": [
                {
                    "confirmationCode": "CONF-1",
                    "success": True,
                    "error": None,
                    "feedback": {
                        "confirmationCode": "CONF-1",
                        "feedbackStatus": "NOT_FRAUD",
                        "evaluationOutcome": "FP",
                    },
                },
                {
                    "confirmationCode": "CONF-MISSING",
                    "success": False,
                    "error": "Scored transaction not found",
                    "feedback": None,
                },
            ],
        },
    )

    with app.app_context():
        g.user = _make_user()
        with (
            patch(
                "superset.model_score_review.service.authorize_resource_read",
                return_value=(chart, None),
            ),
            patch(
                "superset.model_score_review.service.security_manager"
            ) as mock_sm,
            patch("superset.model_score_review.service.enforce_rate_limit"),
        ):
            mock_sm.is_guest_user.return_value = False
            res = submit_reviews(
                {
                    "chart_id": 10,
                    "items": [
                        {"confirmation_code": "CONF-1", "is_reclassification": False},
                        {
                            "confirmation_code": "CONF-MISSING",
                            "is_reclassification": False,
                        },
                        {"confirmation_code": "CONF-1", "is_reclassification": False},
                    ],
                    "feedback_status": "NOT_FRAUD",
                    "reason_category_code": "VERIFIED_CUSTOMER",
                    "source_code": "CUSTOMER_VERIFICATION",
                },
                client=mock_client,
            )

    assert res["total_items"] == 2
    assert res["succeeded"] == 1
    assert res["failed"] == 1
    assert res["results"][1]["success"] is False
    assert "not found" in (res["results"][1]["error"] or "")
    # Deduplicated 3 -> 2 items before calling batch API.
    assert len(mock_client.submit_batch.call_args.args[0]) == 2


def test_submit_reviews_fail_closed_when_disabled() -> None:
    app = _make_app(MODEL_SCORE_REVIEW_ENABLED=False)
    with app.app_context():
        g.user = _make_user()
        with pytest.raises(FeatureDisabledError):
            submit_reviews(
                {
                    "chart_id": 10,
                    "items": [{"confirmation_code": "CONF-1"}],
                    "feedback_status": "CONFIRMED_FRAUD",
                }
            )


def test_enforce_rate_limit_fallback_blocks_over_limit() -> None:
    app = _make_app(
        MODEL_SCORE_REVIEW_RATE_LIMIT_MAX=2,
        MODEL_SCORE_REVIEW_RATE_LIMIT_WINDOW_SECONDS=3600,
    )
    store: dict[str, Any] = {}

    class _FakeCache:
        cache = None

        def get(self, key: str) -> Any:
            return store.get(key)

        def set(self, key: str, value: Any, timeout: int = 0) -> None:
            store[key] = value

    with (
        app.app_context(),
        patch("superset.model_score_review.service.cache_manager") as mock_cm,
    ):
        mock_cm.cache = _FakeCache()
        enforce_rate_limit(1, weight=1)
        enforce_rate_limit(1, weight=1)
        with pytest.raises(RateLimitExceededError):
            enforce_rate_limit(1, weight=1)
