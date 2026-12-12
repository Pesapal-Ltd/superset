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
"""Business logic and authorization orchestration for Model Score Review."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from typing import Any

from flask import current_app, g
from flask_appbuilder.security.sqla.models import User

from superset.exceptions import SupersetSecurityException
from superset.extensions import cache_manager, db, security_manager
from superset.model_score_review.client import ModelScoreFeedbackClient
from superset.model_score_review.exceptions import (
    FeatureDisabledError,
    ModelScoreReviewError,
    PermissionDeniedError,
    RateLimitExceededError,
    ResourceNotFoundError,
    ReviewValidationError,
)
from superset.model_score_review.models import ModelScoreReviewLog
from superset.model_score_review.schemas import MAX_UPSTREAM_BATCH_SIZE
from superset.models.dashboard import Dashboard
from superset.models.slice import Slice
from superset.utils import json

logger = logging.getLogger(__name__)

_EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_EMAIL_LEN = 256
_MAX_DISPLAY_NAME_LEN = 128

DEFAULT_ROW_CONTEXT_COLUMNS: dict[str, list[str]] = {
    "is_flagged": ["isFlagged", "is_flagged", "IsFlagged", "flagged"],
    "risk_tier": ["riskTier", "risk_tier", "RiskTier"],
    "decision": ["decision", "Decision"],
    "fraud_probability": [
        "fraudProbability",
        "fraud_probability",
        "FraudProbability",
    ],
    "anomaly_score": ["anomalyScore", "anomaly_score", "AnomalyScore"],
    "primary_reason_code": [
        "primaryReasonCode",
        "primary_reason_code",
        "PrimaryReasonCode",
    ],
    "model_version": ["modelVersion", "model_version", "ModelVersion"],
    "feedback_status": [
        "feedbackStatus",
        "feedback_status",
        "FeedbackStatus",
        "feedbackStatusDisplayName",
    ],
}

_LOG_ORDER_COLUMNS = {
    "submitted_at": ModelScoreReviewLog.submitted_at,
    "confirmation_code": ModelScoreReviewLog.confirmation_code,
    "feedback_status": ModelScoreReviewLog.feedback_status,
    "evaluation_outcome": ModelScoreReviewLog.evaluation_outcome,
    "api_status": ModelScoreReviewLog.api_status,
}


def ensure_feature_enabled() -> None:
    """Fail closed unless MODEL_SCORE_REVIEW_ENABLED is explicitly True."""
    if current_app.config.get("MODEL_SCORE_REVIEW_ENABLED", False) is not True:
        raise FeatureDisabledError("Model score review feature is disabled.")


def get_authenticated_reviewer() -> tuple[int, str, str]:
    """Resolve authenticated non-guest Superset user identity for attribution.

    Returns ``(user_id, email, display_name)``. Raises ``PermissionDeniedError``
    for anonymous or embedded guest principals, and ``ReviewValidationError``
    when the user's account lacks a valid email address.
    """
    user = getattr(g, "user", None)
    if user is None or getattr(user, "is_anonymous", True):
        raise PermissionDeniedError("Authentication is required.")

    if security_manager.is_guest_user(user):
        raise PermissionDeniedError(
            "Embedded guest users are not permitted to review model scores."
        )

    raw_email = (getattr(user, "email", None) or "").strip()
    if (
        not raw_email
        or len(raw_email) > _MAX_EMAIL_LEN
        or not _EMAIL_REGEX.match(raw_email)
    ):
        raise ReviewValidationError(
            "Your Superset account must have a valid email address to submit reviews."
        )

    first = (getattr(user, "first_name", None) or "").strip()
    last = (getattr(user, "last_name", None) or "").strip()
    username = (getattr(user, "username", None) or "").strip()
    display_name = f"{first} {last}".strip() or username or raw_email
    display_name = display_name[:_MAX_DISPLAY_NAME_LEN]

    user_id = int(getattr(user, "id", 0) or 0)
    return user_id, raw_email, display_name


def _user_role_names() -> list[str]:
    user = getattr(g, "user", None)
    if user is None or getattr(user, "is_anonymous", True):
        return []
    return [role.name for role in getattr(user, "roles", []) or []]


def authorize_resource_read(
    *,
    chart_id: int | None = None,
    dashboard_id: int | None = None,
) -> tuple[Slice | None, Dashboard | None]:
    """Load and verify object-level read access to chart and/or dashboard."""
    if chart_id is None and dashboard_id is None:
        raise ReviewValidationError(
            "Either chart_id or dashboard_id is required."
        )

    chart: Slice | None = None
    dashboard: Dashboard | None = None

    if chart_id is not None:
        chart = db.session.query(Slice).filter_by(id=chart_id).one_or_none()
        if chart is None:
            raise ResourceNotFoundError("Chart not found.")

    if dashboard_id is not None:
        dashboard = (
            db.session.query(Dashboard).filter_by(id=dashboard_id).one_or_none()
        )
        if dashboard is None:
            raise ResourceNotFoundError("Dashboard not found.")

    if chart is not None and dashboard is not None:
        dashboard_slice_ids = {s.id for s in (dashboard.slices or [])}
        if chart.id not in dashboard_slice_ids:
            raise PermissionDeniedError(
                "The specified chart does not belong to the specified dashboard."
            )

    try:
        if dashboard is not None:
            security_manager.raise_for_access(dashboard=dashboard)
        if chart is not None:
            security_manager.raise_for_access(chart=chart)
    except SupersetSecurityException as exc:
        raise PermissionDeniedError(
            "You do not have access to the requested resource."
        ) from exc

    return chart, dashboard


def authorize_chart_edit(chart_id: int) -> Slice:
    """Load chart and verify object-level editorship before saving config."""
    user = getattr(g, "user", None)
    if (
        user is None
        or getattr(user, "is_anonymous", True)
        or security_manager.is_guest_user(user)
    ):
        raise PermissionDeniedError(
            "You are not permitted to configure model score review."
        )

    chart = db.session.query(Slice).filter_by(id=chart_id).one_or_none()
    if chart is None:
        raise ResourceNotFoundError("Chart not found.")

    try:
        security_manager.raise_for_editorship(chart)
    except SupersetSecurityException as exc:
        raise PermissionDeniedError(
            "You do not have permission to edit this chart."
        ) from exc

    return chart


def _read_stored_chart_config(
    chart: Slice | None = None,
    dashboard: Dashboard | None = None,
) -> dict[str, Any]:
    """Read model_score_review_config from chart params or dashboard metadata."""
    if chart is not None:
        try:
            params = json.loads(chart.params or "{}")
        except Exception:  # pylint: disable=broad-except
            params = {}
        cfg = params.get("model_score_review_config")
        if isinstance(cfg, dict):
            return cfg

    if dashboard is not None:
        try:
            metadata = json.loads(dashboard.json_metadata or "{}")
        except Exception:  # pylint: disable=broad-except
            metadata = {}
        cfg = metadata.get("model_score_review_config")
        if isinstance(cfg, dict):
            return cfg

    return {}


def resolve_effective_config(
    chart: Slice | None = None,
    dashboard: Dashboard | None = None,
) -> dict[str, Any]:
    """Merge chart-level settings with sanitized server-wide defaults."""
    app_cfg = current_app.config
    stored = _read_stored_chart_config(chart=chart, dashboard=dashboard)

    default_code_col = (
        str(
            app_cfg.get(
                "MODEL_SCORE_REVIEW_DEFAULT_CODE_COLUMN", "ConfirmationCode"
            )
        ).strip()
        or "ConfirmationCode"
    )
    chart_code_col = stored.get("confirmation_code_column")
    code_col = (
        chart_code_col.strip()
        if isinstance(chart_code_col, str) and chart_code_col.strip()
        else default_code_col
    )

    chart_allowed_roles = [
        r.strip()
        for r in (stored.get("allowed_roles") or [])
        if isinstance(r, str) and r.strip()
    ]
    global_allowed_roles = [
        r.strip()
        for r in (app_cfg.get("MODEL_SCORE_REVIEW_ALLOWED_ROLES") or [])
        if isinstance(r, str) and r.strip()
    ]

    raw_max_batch = int(app_cfg.get("MODEL_SCORE_REVIEW_MAX_BATCH_SIZE", 100))
    max_batch_size = max(1, min(raw_max_batch, MAX_UPSTREAM_BATCH_SIZE))

    row_context_columns = app_cfg.get("MODEL_SCORE_REVIEW_ROW_CONTEXT_COLUMNS")
    if not isinstance(row_context_columns, dict):
        row_context_columns = DEFAULT_ROW_CONTEXT_COLUMNS

    return {
        "enabled": bool(stored.get("enabled", False)),
        "confirmation_code_column": code_col,
        "allowed_roles": chart_allowed_roles,
        "global_allowed_roles": global_allowed_roles,
        "default_source_code": str(
            app_cfg.get("MODEL_SCORE_REVIEW_DEFAULT_SOURCE_CODE", "RISK_REVIEW")
        ).strip(),
        "allow_source_selection": bool(
            app_cfg.get("MODEL_SCORE_REVIEW_ALLOW_SOURCE_SELECTION", True)
        ),
        "require_reason_category": bool(
            app_cfg.get("MODEL_SCORE_REVIEW_REQUIRE_REASON_CATEGORY", True)
        ),
        "require_notes": bool(
            app_cfg.get("MODEL_SCORE_REVIEW_REQUIRE_NOTES", False)
        ),
        "show_case_reference": bool(
            app_cfg.get("MODEL_SCORE_REVIEW_SHOW_CASE_REFERENCE", True)
        ),
        "allow_inconclusive": bool(
            app_cfg.get("MODEL_SCORE_REVIEW_ALLOW_INCONCLUSIVE", True)
        ),
        "allow_unreviewed": bool(
            app_cfg.get("MODEL_SCORE_REVIEW_ALLOW_UNREVIEWED", False)
        ),
        "max_batch_size": max_batch_size,
        "row_context_columns": row_context_columns,
    }


def save_chart_config(chart: Slice, validated_config: dict[str, Any]) -> dict[str, Any]:
    """Persist validated model_score_review_config on a Slice."""
    try:
        params: dict[str, Any] = json.loads(chart.params or "{}")
    except Exception:  # pylint: disable=broad-except
        params = {}

    stored_payload: dict[str, Any] = {
        "enabled": bool(validated_config["enabled"]),
        "allowed_roles": list(validated_config.get("allowed_roles") or []),
    }
    if validated_config.get("confirmation_code_column"):
        stored_payload["confirmation_code_column"] = validated_config[
            "confirmation_code_column"
        ]

    params["model_score_review_config"] = stored_payload
    chart.params = json.dumps(params)
    db.session.commit()
    return stored_payload


def enforce_role_access(effective_config: dict[str, Any]) -> None:
    """Enforce global and chart-level role allowlists."""
    user_roles = set(_user_role_names())
    global_roles: list[str] = effective_config.get("global_allowed_roles") or []
    chart_roles: list[str] = effective_config.get("allowed_roles") or []

    if global_roles and not user_roles.intersection(global_roles):
        raise PermissionDeniedError(
            "Your role is not permitted to review model scores."
        )
    if chart_roles and not user_roles.intersection(chart_roles):
        raise PermissionDeniedError(
            "Your role is not permitted to review model scores on this chart."
        )


def enforce_rate_limit(user_id: int, *, weight: int = 1) -> None:
    """Enforce per-user rate limit using atomic Redis counter when available."""
    app_cfg = current_app.config
    limit = int(app_cfg.get("MODEL_SCORE_REVIEW_RATE_LIMIT_MAX", 100))
    window_seconds = int(
        app_cfg.get("MODEL_SCORE_REVIEW_RATE_LIMIT_WINDOW_SECONDS", 3600)
    )
    if limit <= 0 or window_seconds <= 0:
        return

    bucket = int(time.time() // window_seconds)
    redis_key = f"model_score_review:rl:{user_id}:{bucket}"

    backend = getattr(cache_manager.cache, "cache", None)
    redis_client = getattr(backend, "_write_client", None) or getattr(
        backend, "_client", None
    )
    if redis_client is not None and hasattr(redis_client, "incrby"):
        try:
            count = int(redis_client.incrby(redis_key, weight))
            if count == weight:
                redis_client.expire(redis_key, window_seconds + 5)
            if count > limit:
                raise RateLimitExceededError(
                    "Rate limit exceeded for model score reviews. Please wait before retrying."
                )
            return
        except RateLimitExceededError:
            raise
        except Exception:  # pylint: disable=broad-except
            logger.debug(
                "Falling back to generic cache rate limiter for model score review."
            )

    # Generic fallback for non-Redis cache backends (e.g. unit tests).
    fallback_key = f"model_score_review:rl_fallback:{user_id}"
    now = time.time()
    window_start = now - window_seconds
    timestamps: list[float] = cache_manager.cache.get(fallback_key) or []
    timestamps = [ts for ts in timestamps if ts > window_start]
    if len(timestamps) + weight > limit:
        raise RateLimitExceededError(
            "Rate limit exceeded for model score reviews. Please wait before retrying."
        )
    timestamps.extend([now] * weight)
    cache_manager.cache.set(fallback_key, timestamps, timeout=window_seconds)


def _match_lookup_codes(
    lookups: dict[str, list[dict[str, Any]]],
    *,
    feedback_status: str,
    reason_category_code: str | None,
    source_code: str | None,
    effective_config: dict[str, Any],
) -> tuple[str, str | None, str | None, str | None]:
    """Validate codes against a lookup snapshot.

    Returns ``(canonical_status, canonical_reason, canonical_source, error_msg)``.
    """
    status_map = {
        str(item.get("statusCode", "")).upper(): item
        for item in lookups.get("statuses", [])
        if item.get("statusCode")
    }
    status_entry = status_map.get(feedback_status.upper())
    if status_entry is None:
        return "", None, None, f"Unsupported feedback status: {feedback_status}."

    canonical_status = str(status_entry["statusCode"])
    if canonical_status.upper() == "UNREVIEWED" and not effective_config.get(
        "allow_unreviewed", False
    ):
        return "", None, None, "Setting status to UNREVIEWED is not permitted."
    if canonical_status.upper() == "INCONCLUSIVE" and not effective_config.get(
        "allow_inconclusive", True
    ):
        return "", None, None, "INCONCLUSIVE status is disabled by configuration."

    canonical_reason: str | None = None
    if reason_category_code is not None:
        reason_map = {
            str(item.get("categoryCode", "")).upper(): item
            for item in lookups.get("reason_categories", [])
            if item.get("categoryCode")
        }
        reason_entry = reason_map.get(reason_category_code.upper())
        if reason_entry is None:
            return (
                "",
                None,
                None,
                f"Unknown or inactive reason category: {reason_category_code}.",
            )
        applies_to = reason_entry.get("appliesToStatusCode")
        if applies_to is not None and str(applies_to).upper() != canonical_status.upper():
            return (
                "",
                None,
                None,
                f"Reason category '{reason_entry['categoryCode']}' is only valid for "
                f"status '{applies_to}', not '{canonical_status}'.",
            )
        canonical_reason = str(reason_entry["categoryCode"])
    elif effective_config.get("require_reason_category", True):
        return "", None, None, "A reason category is required."

    effective_source = source_code
    if not effective_config.get("allow_source_selection", True):
        effective_source = effective_config.get("default_source_code") or None
    elif not effective_source:
        effective_source = effective_config.get("default_source_code") or None

    canonical_source: str | None = None
    if effective_source is not None:
        source_map = {
            str(item.get("sourceCode", "")).upper(): item
            for item in lookups.get("sources", [])
            if item.get("sourceCode")
        }
        source_entry = source_map.get(effective_source.upper())
        if source_entry is None:
            return (
                "",
                None,
                None,
                f"Unknown or inactive feedback source: {effective_source}.",
            )
        canonical_source = str(source_entry["sourceCode"])

    return canonical_status, canonical_reason, canonical_source, None


def validate_against_lookups(
    client: ModelScoreFeedbackClient,
    *,
    feedback_status: str,
    reason_category_code: str | None,
    source_code: str | None,
    effective_config: dict[str, Any],
) -> tuple[str, str | None, str | None]:
    """Validate submitted codes against active upstream lookups (refreshing once on miss)."""
    lookups = client.get_lookups(force_refresh=False)
    status_code, reason_code, resolved_source, err = _match_lookup_codes(
        lookups,
        feedback_status=feedback_status,
        reason_category_code=reason_category_code,
        source_code=source_code,
        effective_config=effective_config,
    )
    if err is None:
        return status_code, reason_code, resolved_source

    # Refresh once in case an upstream admin recently added a new category or source.
    if "Unknown or inactive" in err or "Unsupported feedback status" in err:
        refreshed = client.get_lookups(force_refresh=True)
        status_code, reason_code, resolved_source, err = _match_lookup_codes(
            refreshed,
            feedback_status=feedback_status,
            reason_category_code=reason_category_code,
            source_code=source_code,
            effective_config=effective_config,
        )
        if err is None:
            return status_code, reason_code, resolved_source

    raise ReviewValidationError(err)


def _persist_audit_logs(
    *,
    dashboard_id: int | None,
    chart_id: int | None,
    user_id: int,
    reviewer_email: str,
    feedback_status: str,
    reason_category_code: str | None,
    source_code: str | None,
    notes: str | None,
    case_reference: str | None,
    results: list[dict[str, Any]],
    http_status: int | None,
) -> None:
    """Persist local audit records when MODEL_SCORE_REVIEW_AUDIT_LOG_ENABLED is True."""
    if not current_app.config.get("MODEL_SCORE_REVIEW_AUDIT_LOG_ENABLED", True):
        return

    for item in results:
        feedback = item.get("feedback") if isinstance(item.get("feedback"), dict) else {}
        log_row = ModelScoreReviewLog(
            dashboard_id=dashboard_id,
            chart_id=chart_id,
            confirmation_code=str(item["confirmation_code"]),
            feedback_status=str(
                feedback.get("feedbackStatus") or feedback_status
            ),
            evaluation_outcome=feedback.get("evaluationOutcome"),
            reason_category_code=feedback.get("reasonCategoryCode")
            or reason_category_code,
            source_code=feedback.get("sourceCode") or source_code,
            notes=notes,
            case_reference=case_reference,
            is_flagged=feedback.get("isFlagged"),
            risk_tier=feedback.get("riskTier"),
            model_version=feedback.get("modelVersion"),
            row_version=feedback.get("rowVersion"),
            api_status="success" if item.get("success") else "failed",
            http_status=item.get("http_status") or http_status,
            error_message=item.get("error"),
            reviewed_by_fk=user_id or None,
            reviewed_by_email=reviewer_email,
        )
        db.session.add(log_row)

    try:
        db.session.commit()
    except Exception:  # pylint: disable=broad-except
        db.session.rollback()
        logger.exception("Failed to persist ModelScoreReviewLog audit rows.")


def submit_reviews(
    validated_payload: dict[str, Any],
    *,
    client: ModelScoreFeedbackClient | None = None,
) -> dict[str, Any]:
    """Validate authorization and submit 1..N model score reviews."""
    ensure_feature_enabled()
    user_id, reviewer_email, reviewer_display_name = get_authenticated_reviewer()

    chart_id: int | None = validated_payload.get("chart_id")
    dashboard_id: int | None = validated_payload.get("dashboard_id")
    chart, dashboard = authorize_resource_read(
        chart_id=chart_id, dashboard_id=dashboard_id
    )

    effective_config = resolve_effective_config(chart=chart, dashboard=dashboard)
    if not effective_config.get("enabled"):
        raise FeatureDisabledError(
            "Model score review is not enabled on this chart."
        )

    enforce_role_access(effective_config)

    # Deduplicate confirmation codes while preserving selection order.
    deduped_items: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for item in validated_payload["items"]:
        code = item["confirmation_code"]
        if code not in seen_codes:
            seen_codes.add(code)
            deduped_items.append(item)

    max_batch_size = int(effective_config["max_batch_size"])
    if len(deduped_items) > max_batch_size:
        raise ReviewValidationError(
            f"A maximum of {max_batch_size} transaction(s) can be reviewed per submission."
        )

    notes: str | None = validated_payload.get("notes")
    if effective_config.get("require_notes", False) and not notes:
        raise ReviewValidationError("Review notes are required.")

    case_reference: str | None = (
        validated_payload.get("case_reference")
        if effective_config.get("show_case_reference", True)
        else None
    )

    enforce_rate_limit(user_id, weight=len(deduped_items))

    api_client = client or ModelScoreFeedbackClient.from_app_config(current_app.config)
    canonical_status, canonical_reason, canonical_source = validate_against_lookups(
        api_client,
        feedback_status=validated_payload["feedback_status"],
        reason_category_code=validated_payload.get("reason_category_code"),
        source_code=validated_payload.get("source_code"),
        effective_config=effective_config,
    )

    def _build_upstream_item(code: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "confirmationCode": code,
            "feedbackStatus": canonical_status,
            "reviewedBy": reviewer_email,
            "reviewerDisplayName": reviewer_display_name,
        }
        if canonical_reason is not None:
            payload["reasonCategoryCode"] = canonical_reason
        if canonical_source is not None:
            payload["sourceCode"] = canonical_source
        if notes is not None:
            payload["notes"] = notes
        if case_reference is not None:
            payload["caseReference"] = case_reference
        return payload

    results: list[dict[str, Any]] = []
    http_status: int | None = 200

    if len(deduped_items) == 1:
        item = deduped_items[0]
        code = item["confirmation_code"]
        upstream_body = _build_upstream_item(code)
        try:
            http_status, feedback_resp = api_client.submit_single(
                upstream_body,
                is_reclassification=bool(item.get("is_reclassification", False)),
            )
            results.append(
                {
                    "confirmation_code": feedback_resp.get("confirmationCode") or code,
                    "success": True,
                    "error": None,
                    "retryable": False,
                    "http_status": http_status,
                    "feedback": feedback_resp,
                }
            )
        except ModelScoreReviewError as exc:
            http_status = exc.status_code
            results.append(
                {
                    "confirmation_code": code,
                    "success": False,
                    "error": exc.message,
                    "retryable": exc.retryable,
                    "http_status": exc.status_code,
                    "feedback": None,
                }
            )
    else:
        upstream_items = [
            _build_upstream_item(item["confirmation_code"])
            for item in deduped_items
        ]
        http_status, batch_resp = api_client.submit_batch(upstream_items)
        for entry in batch_resp.get("results", []):
            if not isinstance(entry, dict):
                continue
            success = bool(entry.get("success"))
            err_msg = entry.get("error")
            results.append(
                {
                    "confirmation_code": str(entry.get("confirmationCode", "")),
                    "success": success,
                    "error": str(err_msg) if err_msg else None,
                    "retryable": False,
                    "http_status": http_status if success else 400,
                    "feedback": entry.get("feedback") if success else None,
                }
            )

    _persist_audit_logs(
        dashboard_id=dashboard_id,
        chart_id=chart_id,
        user_id=user_id,
        reviewer_email=reviewer_email,
        feedback_status=canonical_status,
        reason_category_code=canonical_reason,
        source_code=canonical_source,
        notes=notes,
        case_reference=case_reference,
        results=results,
        http_status=http_status,
    )

    succeeded = sum(1 for r in results if r["success"])
    failed = len(results) - succeeded

    logger.info(
        "Model score review submitted: chart_id=%s total=%s succeeded=%s failed=%s",
        chart_id,
        len(results),
        succeeded,
        failed,
    )

    return {
        "total_items": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "results": [
            {
                "confirmation_code": r["confirmation_code"],
                "success": r["success"],
                "error": r["error"],
                "retryable": r["retryable"],
                "feedback": r["feedback"],
            }
            for r in results
        ],
    }


def list_review_logs(params: dict[str, Any]) -> dict[str, Any]:
    """Query paginated local model score review audit logs."""
    ensure_feature_enabled()

    query = db.session.query(ModelScoreReviewLog, User).outerjoin(
        User, ModelScoreReviewLog.reviewed_by_fk == User.id
    )

    if code := params.get("confirmation_code"):
        query = query.filter(
            ModelScoreReviewLog.confirmation_code == code.strip()
        )
    if status := params.get("feedback_status"):
        query = query.filter(
            ModelScoreReviewLog.feedback_status == status.strip().upper()
        )
    if outcome := params.get("evaluation_outcome"):
        query = query.filter(
            ModelScoreReviewLog.evaluation_outcome == outcome.strip().upper()
        )
    if api_status := params.get("api_status"):
        query = query.filter(ModelScoreReviewLog.api_status == api_status)
    if dashboard_id := params.get("dashboard_id"):
        query = query.filter(ModelScoreReviewLog.dashboard_id == dashboard_id)
    if chart_id := params.get("chart_id"):
        query = query.filter(ModelScoreReviewLog.chart_id == chart_id)
    if reviewed_by_fk := params.get("reviewed_by_fk"):
        query = query.filter(
            ModelScoreReviewLog.reviewed_by_fk == reviewed_by_fk
        )
    if date_from_raw := params.get("date_from"):
        try:
            date_from = datetime.fromisoformat(date_from_raw)
        except ValueError as exc:
            raise ReviewValidationError(
                "Invalid date_from format; expected ISO-8601."
            ) from exc
        query = query.filter(ModelScoreReviewLog.submitted_at >= date_from)
    if date_to_raw := params.get("date_to"):
        try:
            date_to = datetime.fromisoformat(date_to_raw)
        except ValueError as exc:
            raise ReviewValidationError(
                "Invalid date_to format; expected ISO-8601."
            ) from exc
        query = query.filter(ModelScoreReviewLog.submitted_at <= date_to)

    order_col = _LOG_ORDER_COLUMNS[params.get("order_column", "submitted_at")]
    if params.get("order_direction", "desc") == "asc":
        query = query.order_by(order_col.asc())
    else:
        query = query.order_by(order_col.desc())

    page = int(params.get("page", 0))
    page_size = int(params.get("page_size", 25))
    total = query.count()
    rows = query.offset(page * page_size).limit(page_size).all()

    items = [
        {
            "uuid": str(log.uuid),
            "dashboard_id": log.dashboard_id,
            "chart_id": log.chart_id,
            "confirmation_code": log.confirmation_code,
            "feedback_status": log.feedback_status,
            "evaluation_outcome": log.evaluation_outcome,
            "reason_category_code": log.reason_category_code,
            "source_code": log.source_code,
            "notes": log.notes,
            "case_reference": log.case_reference,
            "is_flagged": log.is_flagged,
            "risk_tier": log.risk_tier,
            "model_version": log.model_version,
            "row_version": log.row_version,
            "api_status": log.api_status,
            "http_status": log.http_status,
            "error_message": log.error_message,
            "reviewed_by_email": log.reviewed_by_email,
            "reviewed_by": (
                f"{user.first_name} {user.last_name}".strip() or user.username
                if user is not None
                else log.reviewed_by_email
            ),
            "submitted_at": (
                log.submitted_at.isoformat() if log.submitted_at else None
            ),
        }
        for log, user in rows
    ]

    return {
        "result": items,
        "count": total,
        "page": page,
        "page_size": page_size,
    }
