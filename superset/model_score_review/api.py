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
"""REST API and UI view for Model Score Review.

Registered at:
  - REST API: /api/v1/model-score-review/
  - UI View:  /model-score-review/logs/
"""
from __future__ import annotations

import logging
from typing import Any

from flask import abort, current_app, request
from flask_appbuilder.api import expose, permission_name, protect, safe
from flask_appbuilder.security.decorators import has_access
from marshmallow import ValidationError as MarshmallowValidationError

from superset.extensions import security_manager
from superset.model_score_review.client import ModelScoreFeedbackClient
from superset.model_score_review.exceptions import ModelScoreReviewError
from superset.model_score_review.schemas import (
    ChartConfigSchema,
    ReviewLogQuerySchema,
    SubmitReviewRequestSchema,
)
from superset.model_score_review.service import (
    authorize_chart_edit,
    authorize_resource_read,
    ensure_feature_enabled,
    list_review_logs,
    resolve_effective_config,
    save_chart_config,
    submit_reviews,
)
from superset.superset_typing import FlaskResponse
from superset.views.base import BaseSupersetView
from superset.views.base_api import BaseSupersetApi

logger = logging.getLogger(__name__)


class ModelScoreReviewView(BaseSupersetView):
    """SPA host view for the Model Score Review Audit Log."""

    route_base = "/model-score-review"
    class_permission_name = "ModelScoreReviewView"
    allow_browser_login = True

    @expose("/logs/")
    @has_access
    def logs(self) -> FlaskResponse:
        """Render the model score review audit log page."""
        if current_app.config.get("MODEL_SCORE_REVIEW_ENABLED", False) is not True:
            abort(404)
        return self.render_app_template()


class ModelScoreReviewRestApi(BaseSupersetApi):
    """REST API for Model Score Review.

    CSRF protection stays enabled for browser-authenticated requests.
    """

    resource_name = "model-score-review"
    route_base = "/api/v1/model-score-review"
    allow_browser_login = True
    class_permission_name = "ModelScoreReview"
    method_permission_name = {
        "get_config": "read",
        "get_lookups": "read",
        "save_chart_config": "configure",
        "submit": "submit",
        "list_logs": "read_logs",
    }
    include_route_methods = {
        "get_config",
        "save_chart_config",
        "get_lookups",
        "submit",
        "list_logs",
    }

    _chart_config_schema = ChartConfigSchema()
    _submit_schema = SubmitReviewRequestSchema()
    _log_query_schema = ReviewLogQuerySchema()

    def _handle_domain_error(self, exc: ModelScoreReviewError) -> FlaskResponse:
        return self.response(
            exc.status_code,
            message=exc.message,
            error_code=exc.error_code,
        )

    @expose("/config", methods=("GET",))
    @protect()
    @permission_name("read")
    @safe
    def get_config(self) -> FlaskResponse:
        """Get merged, sanitized model score review config for a chart/dashboard.
        ---
        get:
          summary: Get model score review configuration
          parameters:
            - in: query
              name: chart_id
              schema: {type: integer}
            - in: query
              name: dashboard_id
              schema: {type: integer}
          responses:
            200:
              description: Sanitized model score review configuration
            400:
              $ref: '#/components/responses/400'
            403:
              $ref: '#/components/responses/403'
            404:
              $ref: '#/components/responses/404'
        """
        try:
            ensure_feature_enabled()
            if security_manager.is_guest_user():
                return self.response_403()
            chart_id = request.args.get("chart_id", type=int)
            dashboard_id = request.args.get("dashboard_id", type=int)
            chart, dashboard = authorize_resource_read(
                chart_id=chart_id, dashboard_id=dashboard_id
            )
            config = resolve_effective_config(chart=chart, dashboard=dashboard)
            return self.response(200, result=config)
        except ModelScoreReviewError as exc:
            return self._handle_domain_error(exc)

    @expose("/config/chart/<int:pk>", methods=("PUT",))
    @protect()
    @permission_name("configure")
    @safe
    def save_chart_config(self, pk: int) -> FlaskResponse:
        """Save per-chart model score review settings on a chart.
        ---
        put:
          summary: Save chart model score review configuration
          parameters:
            - in: path
              name: pk
              schema: {type: integer}
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [enabled]
                  properties:
                    enabled:
                      type: boolean
                    confirmation_code_column:
                      type: string
                    allowed_roles:
                      type: array
                      items:
                        type: string
          responses:
            200:
              description: Configuration saved
            400:
              $ref: '#/components/responses/400'
            403:
              $ref: '#/components/responses/403'
            404:
              $ref: '#/components/responses/404'
        """
        try:
            ensure_feature_enabled()
            chart = authorize_chart_edit(pk)
            raw_body = request.get_json(silent=True)
            if not isinstance(raw_body, dict):
                return self.response(400, message="JSON request body is required.")
            validated = self._chart_config_schema.load(raw_body)
            saved = save_chart_config(chart, validated)
            return self.response(
                200, result={"chart_id": pk, "saved": True, "config": saved}
            )
        except MarshmallowValidationError as exc:
            return self.response(400, message=exc.messages)
        except ModelScoreReviewError as exc:
            return self._handle_domain_error(exc)

    @expose("/lookups", methods=("GET",))
    @protect()
    @permission_name("read")
    @safe
    def get_lookups(self) -> FlaskResponse:
        """Return cached active feedback statuses, reason categories, and sources.
        ---
        get:
          summary: Get active feedback lookup codes
          parameters:
            - in: query
              name: refresh
              schema: {type: boolean}
          responses:
            200:
              description: Active lookup codes
            403:
              $ref: '#/components/responses/403'
            502:
              description: Upstream lookup fetch failed
        """
        try:
            ensure_feature_enabled()
            if security_manager.is_guest_user():
                return self.response_403()
            refresh_requested = (
                request.args.get("refresh", "false").strip().lower() == "true"
            )
            force_refresh = refresh_requested and security_manager.has_access(
                "can_configure", self.class_permission_name
            )
            client = ModelScoreFeedbackClient.from_app_config(current_app.config)
            lookups = client.get_lookups(force_refresh=force_refresh)
            return self.response(200, result=lookups)
        except ModelScoreReviewError as exc:
            return self._handle_domain_error(exc)

    @expose("/submit", methods=("POST",))
    @protect()
    @permission_name("submit")
    @safe
    def submit(self) -> FlaskResponse:
        """Submit or reclassify model score review feedback for 1..N transactions.
        ---
        post:
          summary: Submit model score review feedback
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [items, feedback_status]
                  properties:
                    dashboard_id:
                      type: integer
                    chart_id:
                      type: integer
                    items:
                      type: array
                      items:
                        type: object
                        required: [confirmation_code]
                        properties:
                          confirmation_code:
                            type: string
                          is_reclassification:
                            type: boolean
                    feedback_status:
                      type: string
                    reason_category_code:
                      type: string
                    source_code:
                      type: string
                    notes:
                      type: string
                    case_reference:
                      type: string
          responses:
            200:
              description: Submission result with per-item outcomes
            400:
              $ref: '#/components/responses/400'
            403:
              $ref: '#/components/responses/403'
            429:
              description: Rate limit exceeded
        """
        try:
            ensure_feature_enabled()
            raw_body = request.get_json(silent=True)
            if not isinstance(raw_body, dict):
                return self.response(400, message="JSON request body is required.")
            validated: dict[str, Any] = self._submit_schema.load(raw_body)
            result = submit_reviews(validated)
            return self.response(200, result=result)
        except MarshmallowValidationError as exc:
            return self.response(400, message=exc.messages)
        except ModelScoreReviewError as exc:
            return self._handle_domain_error(exc)

    @expose("/logs", methods=("GET",))
    @protect()
    @permission_name("read_logs")
    @safe
    def list_logs(self) -> FlaskResponse:
        """List local model score review audit logs.
        ---
        get:
          summary: List model score review audit logs
          parameters:
            - in: query
              name: confirmation_code
              schema: {type: string}
            - in: query
              name: feedback_status
              schema: {type: string}
            - in: query
              name: evaluation_outcome
              schema: {type: string}
            - in: query
              name: api_status
              schema: {type: string, enum: [success, failed]}
            - in: query
              name: dashboard_id
              schema: {type: integer}
            - in: query
              name: chart_id
              schema: {type: integer}
            - in: query
              name: page
              schema: {type: integer}
            - in: query
              name: page_size
              schema: {type: integer}
            - in: query
              name: order_column
              schema: {type: string}
            - in: query
              name: order_direction
              schema: {type: string, enum: [asc, desc]}
          responses:
            200:
              description: Paginated audit log entries
            400:
              $ref: '#/components/responses/400'
            403:
              $ref: '#/components/responses/403'
        """
        try:
            ensure_feature_enabled()
            raw_args = {k: v for k, v in request.args.items() if v != ""}
            validated = self._log_query_schema.load(raw_args)
            payload = list_review_logs(validated)
            return self.response(200, **payload)
        except MarshmallowValidationError as exc:
            return self.response(400, message=exc.messages)
        except ModelScoreReviewError as exc:
            return self._handle_domain_error(exc)
