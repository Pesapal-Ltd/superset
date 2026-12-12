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
"""Marshmallow validation schemas for Model Score Review API endpoints."""
from __future__ import annotations

import re
from typing import Any

from marshmallow import (
    fields,
    pre_load,
    RAISE,
    Schema,
    validate,
    validates,
    validates_schema,
    ValidationError,
)

# Reject ASCII control characters (0x00-0x1F and 0x7F) in single-line identifiers.
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
# Reject disallowed control chars in multi-line notes (allow \t, \n, \r).
_NOTES_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

MAX_CONFIRMATION_CODE_LEN = 64
MAX_FEEDBACK_STATUS_LEN = 20
MAX_REASON_CATEGORY_LEN = 64
MAX_SOURCE_CODE_LEN = 32
MAX_NOTES_LEN = 1000
MAX_CASE_REFERENCE_LEN = 64
MAX_UPSTREAM_BATCH_SIZE = 500

ALLOWED_LOG_ORDER_COLUMNS = (
    "submitted_at",
    "confirmation_code",
    "feedback_status",
    "evaluation_outcome",
    "api_status",
)


def _strip_optional_string(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return value


class ChartConfigSchema(Schema):
    """Strict allowlist schema for per-chart model_score_review_config."""

    class Meta:
        unknown = RAISE

    enabled = fields.Boolean(required=True)
    confirmation_code_column = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(min=1, max=128),
    )
    allowed_roles = fields.List(
        fields.String(validate=validate.Length(min=1, max=128)),
        load_default=list,
    )

    @pre_load
    def normalize_fields(self, data: Any, **_kwargs: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        if "confirmation_code_column" in cleaned:
            cleaned["confirmation_code_column"] = _strip_optional_string(
                cleaned["confirmation_code_column"]
            )
        if isinstance(cleaned.get("allowed_roles"), list):
            cleaned["allowed_roles"] = [
                role.strip()
                for role in cleaned["allowed_roles"]
                if isinstance(role, str) and role.strip()
            ]
        return cleaned

    @validates("confirmation_code_column")
    def validate_code_column(
        self, value: str | None, **_kwargs: Any
    ) -> None:
        if value is not None and _CONTROL_CHAR_RE.search(value):
            raise ValidationError("Invalid control characters in column name.")


class ReviewItemSchema(Schema):
    """A single transaction selected for review."""

    class Meta:
        unknown = RAISE

    confirmation_code = fields.String(
        required=True,
        validate=validate.Length(min=1, max=MAX_CONFIRMATION_CODE_LEN),
    )
    is_reclassification = fields.Boolean(load_default=False)

    @pre_load
    def trim_code(self, data: Any, **_kwargs: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        if isinstance(cleaned.get("confirmation_code"), str):
            cleaned["confirmation_code"] = cleaned["confirmation_code"].strip()
        return cleaned

    @validates("confirmation_code")
    def validate_confirmation_code(
        self, value: str, **_kwargs: Any
    ) -> None:
        if not value:
            raise ValidationError("confirmation_code must not be blank.")
        if _CONTROL_CHAR_RE.search(value):
            raise ValidationError("confirmation_code contains invalid characters.")


class SubmitReviewRequestSchema(Schema):
    """Payload schema for POST /api/v1/model-score-review/submit.

    Unknown keys (including spoofed identity keys such as reviewedBy or
    reviewerDisplayName) are explicitly rejected.
    """

    class Meta:
        unknown = RAISE

    dashboard_id = fields.Integer(
        load_default=None,
        allow_none=True,
        validate=validate.Range(min=1),
    )
    chart_id = fields.Integer(
        load_default=None,
        allow_none=True,
        validate=validate.Range(min=1),
    )
    items = fields.List(
        fields.Nested(ReviewItemSchema),
        required=True,
        validate=validate.Length(min=1, max=MAX_UPSTREAM_BATCH_SIZE),
    )
    feedback_status = fields.String(
        required=True,
        validate=validate.Length(min=1, max=MAX_FEEDBACK_STATUS_LEN),
    )
    reason_category_code = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=MAX_REASON_CATEGORY_LEN),
    )
    source_code = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=MAX_SOURCE_CODE_LEN),
    )
    notes = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=MAX_NOTES_LEN),
    )
    case_reference = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=MAX_CASE_REFERENCE_LEN),
    )

    @pre_load
    def normalize_strings(self, data: Any, **_kwargs: Any) -> Any:
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        if isinstance(cleaned.get("feedback_status"), str):
            cleaned["feedback_status"] = cleaned["feedback_status"].strip()
        for optional_key in (
            "reason_category_code",
            "source_code",
            "notes",
            "case_reference",
        ):
            if optional_key in cleaned:
                cleaned[optional_key] = _strip_optional_string(cleaned[optional_key])
        return cleaned

    @validates("feedback_status")
    def validate_feedback_status(self, value: str, **_kwargs: Any) -> None:
        if not value or _CONTROL_CHAR_RE.search(value):
            raise ValidationError("Invalid feedback_status value.")

    @validates("reason_category_code")
    def validate_reason_category(
        self, value: str | None, **_kwargs: Any
    ) -> None:
        if value is not None and _CONTROL_CHAR_RE.search(value):
            raise ValidationError("Invalid reason_category_code value.")

    @validates("source_code")
    def validate_source_code(
        self, value: str | None, **_kwargs: Any
    ) -> None:
        if value is not None and _CONTROL_CHAR_RE.search(value):
            raise ValidationError("Invalid source_code value.")

    @validates("case_reference")
    def validate_case_reference(
        self, value: str | None, **_kwargs: Any
    ) -> None:
        if value is not None and _CONTROL_CHAR_RE.search(value):
            raise ValidationError("Invalid case_reference value.")

    @validates("notes")
    def validate_notes(self, value: str | None, **_kwargs: Any) -> None:
        if value is not None and _NOTES_CONTROL_CHAR_RE.search(value):
            raise ValidationError("Invalid control characters in notes.")

    @validates_schema
    def validate_context(self, data: dict[str, Any], **_kwargs: Any) -> None:
        if data.get("chart_id") is None and data.get("dashboard_id") is None:
            raise ValidationError(
                "Either chart_id or dashboard_id is required.",
                field_name="chart_id",
            )


class ReviewLogQuerySchema(Schema):
    """Query parameter schema for GET /api/v1/model-score-review/logs."""

    class Meta:
        unknown = RAISE

    confirmation_code = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=MAX_CONFIRMATION_CODE_LEN),
    )
    feedback_status = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=MAX_FEEDBACK_STATUS_LEN),
    )
    evaluation_outcome = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.Length(max=20),
    )
    api_status = fields.String(
        load_default=None,
        allow_none=True,
        validate=validate.OneOf(["success", "failed"]),
    )
    dashboard_id = fields.Integer(
        load_default=None,
        allow_none=True,
        validate=validate.Range(min=1),
    )
    chart_id = fields.Integer(
        load_default=None,
        allow_none=True,
        validate=validate.Range(min=1),
    )
    reviewed_by_fk = fields.Integer(
        load_default=None,
        allow_none=True,
        validate=validate.Range(min=1),
    )
    date_from = fields.String(load_default=None, allow_none=True)
    date_to = fields.String(load_default=None, allow_none=True)
    page = fields.Integer(load_default=0, validate=validate.Range(min=0))
    page_size = fields.Integer(
        load_default=25, validate=validate.Range(min=1, max=100)
    )
    order_column = fields.String(
        load_default="submitted_at",
        validate=validate.OneOf(ALLOWED_LOG_ORDER_COLUMNS),
    )
    order_direction = fields.String(
        load_default="desc",
        validate=validate.OneOf(["asc", "desc"]),
    )
