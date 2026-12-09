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

"""
REST API for Merchant Email Verification and Chargeback Notifications.

All endpoints use FAB's BaseSupersetApi pattern (same as the rest of Superset)
so that CSRF protection, auth, and Swagger UI come for free.

Registered at:  /api/v1/email-verify/
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from flask import current_app, g, request
from flask_appbuilder.api import expose, protect, safe

from superset.extensions import cache_manager, db
from superset.models.dashboard import Dashboard
from superset.models.email_verify import (
    EMAIL_VERIFY_STATUSES,
    EmailVerificationLog,
    EmailVerificationTemplate,
    TEMPLATE_TYPES,
)
from superset.models.slice import Slice
from superset.superset_typing import FlaskResponse
from superset.utils import json
from superset.utils.core import get_user_id
from superset.utils.email_verify_mailer import (
    render_html_template,
    render_text_template,
    sanitize_email_html,
    sanitize_email_subject,
    send_verification_email,
    validate_template_syntax,
)
from superset.views.base import BaseSupersetView
from superset.views.base_api import BaseSupersetApi

logger = logging.getLogger(__name__)

# Regex that matches Jinja2-style {{ variable_name }} placeholders
_VAR_REGEX = re.compile(r"\{\{\s*(\w+)\s*\}\}")
_EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DEADLINE_VAR_NAMES = frozenset({"deadline", "responsedeadline", "duedate"})


# Helpers


def _extract_variables(text: str) -> list[str]:
    """Return de-duplicated list of Jinja2 variables found in *text*."""
    return list(dict.fromkeys(_VAR_REGEX.findall(text)))


def _extract_template_variables(
    subject: str, html_body: str, text_body: str | None = None
) -> list[str]:
    """Extract de-duplicated variables across subject, HTML body, and text body."""
    combined = (
        _extract_variables(html_body)
        + _extract_variables(subject)
        + (_extract_variables(text_body) if text_body else [])
    )
    return list(dict.fromkeys(combined))


def _is_deadline_var(name: str) -> bool:
    """Return True if *name* represents a chargeback/verification deadline variable."""
    return name.lower() in _DEADLINE_VAR_NAMES


def _validate_email_addresses(
    raw: str, field_name: str
) -> tuple[list[str], str | None]:
    """Validate comma/semicolon-separated email addresses and block header injection."""
    if not raw:
        return [], None
    if "\r" in raw or "\n" in raw:
        return [], f"Invalid characters in {field_name}."
    addresses = [addr.strip() for addr in re.split(r"[,;]", raw) if addr.strip()]
    for addr in addresses:
        if not _EMAIL_REGEX.match(addr):
            return [], f"Invalid email address in {field_name}: {addr}"
    return addresses, None


def _parse_response_deadline(raw: Any) -> tuple[date | None, str | None]:
    """Parse and validate an optional ISO YYYY-MM-DD deadline date."""
    if raw is None or str(raw).strip() == "":
        return None, None
    try:
        parsed = datetime.strptime(str(raw).strip(), "%Y-%m-%d").date()
    except ValueError:
        return None, "Invalid response_deadline format. Use YYYY-MM-DD."
    if parsed < date.today():
        return None, "response_deadline cannot be in the past."
    return parsed, None


def _check_rate_limit(
    user_id: int, limit: int = 20, window_seconds: int = 3600
) -> bool:
    """
    Simple sliding-window rate limiter backed by Superset's cache manager.

    Returns True if the user is within the rate limit, False if exceeded.
    The limit is applied per-user per rolling hour window.
    """
    key = f"email_verify_rate_limit:{user_id}"
    now = time.time()
    window_start = now - window_seconds

    timestamps: list[float] = cache_manager.cache.get(key) or []
    timestamps = [t for t in timestamps if t > window_start]

    if len(timestamps) >= limit:
        return False

    timestamps.append(now)
    cache_manager.cache.set(key, timestamps, timeout=window_seconds)
    return True


def _user_role_names() -> list[str]:
    """Return the list of role names for the currently authenticated user."""
    user = g.user
    if user is None or user.is_anonymous:
        return []
    return [role.name for role in user.roles]


def _get_email_verify_config(
    dashboard_id: int | None = None, chart_id: int | None = None
) -> dict[str, Any] | None:
    """
    Read email_verify_config from the params JSON of a Slice (chart-level),
    or fall back to the json_metadata of a Dashboard.

    Chart-level config takes priority because configuration was migrated from
    dashboard-level to chart-level via the Chart Properties Modal.
    """
    if chart_id is not None:
        chart = db.session.query(Slice).filter_by(id=chart_id).one_or_none()
        if chart is not None:
            try:
                params = json.loads(chart.params or "{}")
            except Exception:  # pylint: disable=broad-except
                params = {}
            cfg = params.get("email_verify_config")
            if cfg is not None:
                return cfg

    if dashboard_id is not None:
        dash = db.session.query(Dashboard).filter_by(id=dashboard_id).one_or_none()
        if dash is None:
            return None
        try:
            metadata = json.loads(dash.json_metadata or "{}")
        except Exception:  # pylint: disable=broad-except
            return None
        return metadata.get("email_verify_config")

    return None


def _load_pesapal_logo() -> dict[str, bytes]:
    """Load the Pesapal logo asset for inline CID email embedding."""
    images: dict[str, bytes] = {}
    try:
        base_dir = current_app.config["BASE_DIR"]
        logo_paths = [
            os.path.join(
                base_dir,
                "static",
                "assets",
                "images",
                "base_pesapal_logo.png",
            ),
            os.path.join(
                base_dir,
                "..",
                "superset-frontend",
                "src",
                "assets",
                "images",
                "base_pesapal_logo.png",
            ),
        ]
        for path in logo_paths:
            if os.path.exists(path):
                logger.info("Loading Pesapal logo for email CID from: %s", path)
                with open(path, "rb") as logo_file:
                    images["pesapal_logo"] = logo_file.read()
                break
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning("Failed to load Pesapal logo for email CID: %s", exc)
    return images


def _resolve_delivery_config(template_type: str) -> dict[str, str | None]:
    """Resolve sender, notify mode, and Zoho Desk routing for a template type.

    Chargeback templates check optional ``CHARGEBACK_*`` settings first and fall
    back to ``EMAIL_VERIFY_*`` / ``ZOHO_DESK_*`` when unset.
    """
    config = current_app.config
    default_from = config.get("EMAIL_VERIFY_FROM_ADDRESS") or ""
    default_notify = config.get("EMAIL_VERIFY_NOTIFY_MODE", "cc")
    default_dept = config.get("ZOHO_DESK_DEPT_ID") or None
    default_class = config.get("ZOHO_DESK_CLASS") or None
    default_subcat = config.get("ZOHO_DESK_SUBCATEGORY") or None

    if template_type == "chargeback":
        return {
            "from_address": config.get("CHARGEBACK_FROM_ADDRESS") or default_from,
            "notify_mode": config.get("CHARGEBACK_NOTIFY_MODE") or default_notify,
            "zoho_dept_id": config.get("CHARGEBACK_ZOHO_DESK_DEPT_ID") or default_dept,
            "zoho_class": config.get("CHARGEBACK_ZOHO_DESK_CLASS") or default_class,
            "zoho_subcategory": (
                config.get("CHARGEBACK_ZOHO_DESK_SUBCATEGORY") or default_subcat
            ),
        }

    return {
        "from_address": default_from,
        "notify_mode": default_notify,
        "zoho_dept_id": default_dept,
        "zoho_class": default_class,
        "zoho_subcategory": default_subcat,
    }


def _maybe_open_zoho_ticket(
    rendered_subject: str,
    rendered_html: str,
    delivery_cfg: dict[str, str | None],
) -> str | None:
    """Open a Zoho Desk ticket when notify_mode is ``zoho_ticket``.

    Failures are logged and never propagated to the caller.
    """
    if delivery_cfg.get("notify_mode") != "zoho_ticket":
        return None
    try:
        from superset.utils.zoho_desk import open_zoho_ticket  # pylint: disable=import-outside-toplevel

        ticket_result = open_zoho_ticket(
            subject=rendered_subject,
            description=rendered_html,
            department_id=delivery_cfg.get("zoho_dept_id"),
            classification=delivery_cfg.get("zoho_class"),
            sub_category=delivery_cfg.get("zoho_subcategory"),
        )
        if ticket_result.get("Code") == 200:
            zoho_ticket_id = (
                str(ticket_result.get("data", {}).get("ticketNumber", "id")) or None
            )
            logger.info("ZohoTicket Opened ticket. Ticket number- %s", zoho_ticket_id)
            return zoho_ticket_id
        logger.warning("ZohoTicket Non-200 response: %s", ticket_result)
    except Exception as zoho_exc:  # pylint: disable=broad-except
        logger.warning("[ZohoTicket] Failed to open ticket: %s", zoho_exc)
    return None


def _render_template_bundle(
    tpl: EmailVerificationTemplate,
    variables: dict[str, Any],
    *,
    subject_prefix: str = "",
) -> tuple[str, str, str | None]:
    """Render and sanitize subject, HTML body, and optional text body."""
    rendered_subject = sanitize_email_subject(
        render_text_template(tpl.subject, variables)
    )
    if subject_prefix:
        rendered_subject = sanitize_email_subject(f"{subject_prefix}{rendered_subject}")
    rendered_html = render_html_template(tpl.html_body, variables)
    rendered_text = (
        render_text_template(tpl.text_body, variables) if tpl.text_body else None
    )
    return rendered_subject, rendered_html, rendered_text


def _serialize_template(tpl: EmailVerificationTemplate) -> dict[str, Any]:
    """Serialize an EmailVerificationTemplate instance for JSON API responses."""
    return {
        "id": tpl.id,
        "name": tpl.name,
        "type": tpl.type,
        "subject": tpl.subject,
        "html_body": tpl.html_body,
        "text_body": tpl.text_body,
        "variables": tpl.variables or [],
        "chargeback_reason": tpl.chargeback_reason,
        "sector": tpl.sector,
        "is_active": tpl.is_active,
        "created_at": tpl.created_at.isoformat() if tpl.created_at else None,
    }


def _serialize_log(log: EmailVerificationLog) -> dict[str, Any]:
    """Serialize an EmailVerificationLog instance for JSON API responses."""
    return {
        "id": log.id,
        "template_id": log.template_id,
        "template_name": log.template.name if log.template else None,
        "template_type": log.template.type if log.template else None,
        "sent_by_fk": log.sent_by_fk,
        "sent_by_name": (
            f"{log.sent_by.first_name} {log.sent_by.last_name}"
            if log.sent_by
            else None
        ),
        "recipient_email": log.recipient_email,
        "merchant_id": log.merchant_id,
        "dashboard_id": log.dashboard_id,
        "chart_id": log.chart_id,
        "payload_snapshot": log.payload_snapshot,
        "status": log.status,
        "error_message": log.error_message,
        "sent_at": log.sent_at.isoformat() if log.sent_at else None,
        "confirmation_code": log.confirmation_code,
        "cc_address": log.cc_address or "",
        "bcc_address": log.bcc_address or "",
        "zoho_ticket_id": log.zoho_ticket_id or "",
        "chargeback_reason": log.chargeback_reason,
        "response_deadline": (
            log.response_deadline.isoformat() if log.response_deadline else None
        ),
    }


# Views


class EmailVerifyView(BaseSupersetView):
    """View – Merchant Email Verification & Chargeback UI."""

    route_base = "/emailverify"
    allow_browser_login = True

    @expose("/templates/list/")
    @protect("can_manage_email_templates")
    def templates_list(self) -> FlaskResponse:
        """Render the email verification template manager UI."""
        return self.render_app_template()

    @expose("/logs/")
    @protect("can_manage_email_templates")
    def logs(self) -> FlaskResponse:
        """Render the email verification audit log UI."""
        return self.render_app_template()


# API class


class EmailVerifyRestApi(BaseSupersetApi):
    """REST API — Merchant Email Verification & Chargeback Notifications."""

    csrf_exempt = True
    resource_name = "email-verify"
    route_base = "/api/v1/email-verify"
    allow_browser_login = True
    include_route_methods = {
        "list_templates",
        "create_template",
        "update_template",
        "patch_template",
        "preview_template",
        "get_config",
        "save_dashboard_config",
        "save_chart_config",
        "send_email",
        "resend_email",
        "list_logs",
    }

    # Templates

    @expose("/templates", methods=("GET",))
    @protect("can_read")
    @safe
    def list_templates(self) -> FlaskResponse:
        """List email verification and chargeback templates.
        ---
        get:
          summary: List email templates
          parameters:
            - in: query
              name: type
              schema:
                type: string
            - in: query
              name: active_only
              schema:
                type: boolean
            - in: query
              name: chargeback_reason
              schema:
                type: string
          responses:
            200:
              description: List of templates
            401:
              $ref: '#/components/responses/401'
            403:
              $ref: '#/components/responses/403'
        """
        type_filter = request.args.get("type")
        active_only = request.args.get("active_only", "false").lower() == "true"
        reason_filter = (request.args.get("chargeback_reason") or "").strip()

        query = db.session.query(EmailVerificationTemplate)
        if type_filter and type_filter in TEMPLATE_TYPES:
            query = query.filter_by(type=type_filter)
        if active_only:
            query = query.filter_by(is_active=True)
        if reason_filter:
            query = query.filter_by(chargeback_reason=reason_filter)

        templates = query.order_by(EmailVerificationTemplate.created_at.desc()).all()
        result = [_serialize_template(t) for t in templates]
        return self.response(200, result=result, count=len(result))

    @expose("/templates", methods=("POST",))
    @protect("can_manage_email_templates")
    @safe
    def create_template(self) -> FlaskResponse:
        """Create a new email verification or chargeback template.
        ---
        post:
          summary: Create email template
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [name, type, subject, html_body]
                  properties:
                    name: {type: string}
                    type: {type: string}
                    subject: {type: string}
                    html_body: {type: string}
                    text_body: {type: string}
                    chargeback_reason: {type: string}
                    sector: {type: string}
          responses:
            201:
              description: Template created
            400:
              $ref: '#/components/responses/400'
            401:
              $ref: '#/components/responses/401'
            403:
              $ref: '#/components/responses/403'
        """
        body = request.get_json(force=True, silent=True) or {}
        error = _validate_template_body(body)
        if error:
            return self.response(400, message=error)

        sanitized_html = sanitize_email_html(
            body["html_body"], preserve_placeholders=True
        )
        text_body = body.get("text_body")
        variables = _extract_template_variables(
            body.get("subject", ""), sanitized_html, text_body
        )

        is_chargeback = body["type"] == "chargeback"
        chargeback_reason = (
            str(body.get("chargeback_reason") or "").strip() or None
            if is_chargeback
            else None
        )
        sector = (
            str(body.get("sector") or "").strip() or None if is_chargeback else None
        )

        tpl = EmailVerificationTemplate(
            name=str(body["name"]).strip(),
            type=body["type"],
            subject=sanitize_email_subject(str(body["subject"])),
            html_body=sanitized_html,
            text_body=text_body,
            variables=variables,
            chargeback_reason=chargeback_reason,
            sector=sector,
            is_active=True,
            created_by_fk=get_user_id(),
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.session.add(tpl)
        db.session.commit()

        return self.response(
            201,
            result={
                "id": tpl.id,
                "name": tpl.name,
                "variables": tpl.variables,
                "chargeback_reason": tpl.chargeback_reason,
                "sector": tpl.sector,
            },
        )

    @expose("/templates/<int:pk>", methods=("PUT",))
    @protect("can_manage_email_templates")
    @safe
    def update_template(self, pk: int) -> FlaskResponse:
        """Update an existing email verification or chargeback template.
        ---
        put:
          summary: Update email template
          parameters:
            - in: path
              name: pk
              schema: {type: integer}
          responses:
            200:
              description: Template updated
            400:
              $ref: '#/components/responses/400'
            401:
              $ref: '#/components/responses/401'
            403:
              $ref: '#/components/responses/403'
            404:
              $ref: '#/components/responses/404'
        """
        tpl = (
            db.session.query(EmailVerificationTemplate)
            .filter_by(id=pk)
            .one_or_none()
        )
        if tpl is None:
            return self.response_404()

        body = request.get_json(force=True, silent=True) or {}
        error = _validate_template_body(body)
        if error:
            return self.response(400, message=error)

        sanitized_html = sanitize_email_html(
            body["html_body"], preserve_placeholders=True
        )
        text_body = body.get("text_body", tpl.text_body)
        variables = _extract_template_variables(
            body.get("subject", ""), sanitized_html, text_body
        )

        is_chargeback = body["type"] == "chargeback"
        tpl.name = str(body["name"]).strip()
        tpl.type = body["type"]
        tpl.subject = sanitize_email_subject(str(body["subject"]))
        tpl.html_body = sanitized_html
        tpl.text_body = text_body
        tpl.variables = variables
        tpl.chargeback_reason = (
            str(body.get("chargeback_reason") or "").strip() or None
            if is_chargeback
            else None
        )
        tpl.sector = (
            str(body.get("sector") or "").strip() or None if is_chargeback else None
        )
        tpl.updated_at = datetime.utcnow()
        db.session.commit()

        return self.response(
            200,
            result={
                "id": tpl.id,
                "variables": tpl.variables,
                "chargeback_reason": tpl.chargeback_reason,
                "sector": tpl.sector,
            },
        )

    @expose("/templates/<int:pk>", methods=("PATCH",))
    @protect("can_manage_email_templates")
    @safe
    def patch_template(self, pk: int) -> FlaskResponse:
        """Enable or disable an email template.
        ---
        patch:
          summary: Enable/disable template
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
                  properties:
                    is_active: {type: boolean}
          responses:
            200:
              description: Template status updated
        """
        tpl = (
            db.session.query(EmailVerificationTemplate)
            .filter_by(id=pk)
            .one_or_none()
        )
        if tpl is None:
            return self.response_404()

        body = request.get_json(force=True, silent=True) or {}
        if "is_active" in body:
            tpl.is_active = bool(body["is_active"])
            tpl.updated_at = datetime.utcnow()
            db.session.commit()

        return self.response(200, result={"id": tpl.id, "is_active": tpl.is_active})

    @expose("/templates/<int:pk>/preview", methods=("POST",))
    @protect("can_read")
    @safe
    def preview_template(self, pk: int) -> FlaskResponse:
        """Preview a template rendered with test variable values.
        ---
        post:
          summary: Preview template with test variables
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
                  properties:
                    variables:
                      type: object
                      additionalProperties: {type: string}
          responses:
            200:
              description: Rendered template preview
        """
        tpl = (
            db.session.query(EmailVerificationTemplate)
            .filter_by(id=pk)
            .one_or_none()
        )
        if tpl is None:
            return self.response_404()

        body = request.get_json(force=True, silent=True) or {}
        raw_vars = body.get("variables") or {}
        if not isinstance(raw_vars, dict):
            return self.response(400, message="variables must be an object.")
        variables: dict[str, str] = {
            str(k): "" if v is None else str(v) for k, v in raw_vars.items()
        }

        try:
            rendered_subject, rendered_html, rendered_text = _render_template_bundle(
                tpl, variables
            )
        except ValueError as exc:
            return self.response(400, message=str(exc))

        return self.response(
            200,
            result={
                "subject": rendered_subject,
                "html_body": rendered_html,
                "text_body": rendered_text,
            },
        )

    # Dashboard / Chart email verify config

    @expose("/config", methods=("GET",))
    @protect()
    @safe
    def get_config(self) -> FlaskResponse:
        """Get email verify config for a dashboard or chart.
        ---
        get:
          summary: Get email verify config
          parameters:
            - in: query
              name: dashboard_id
              schema: {type: integer}
            - in: query
              name: chart_id
              schema: {type: integer}
          responses:
            200:
              description: Email verify config
        """
        dashboard_id = request.args.get("dashboard_id", type=int)
        chart_id = request.args.get("chart_id", type=int)

        if not dashboard_id and not chart_id:
            return self.response(
                400,
                message="Either dashboard_id or chart_id query param is required.",
            )

        config = _get_email_verify_config(
            dashboard_id=dashboard_id, chart_id=chart_id
        )
        if config is None:
            return self.response(
                200,
                result={"enabled": False, "allowed_types": [], "allowed_roles": []},
            )
        result = dict(config)
        result.setdefault(
            "from_address",
            current_app.config.get("EMAIL_VERIFY_FROM_ADDRESS") or "",
        )
        result["notify_mode"] = current_app.config.get(
            "EMAIL_VERIFY_NOTIFY_MODE", "cc"
        )
        return self.response(200, result=result)

    @expose("/config/dashboard/<int:pk>", methods=("PUT",))
    @protect("can_configure_email_verify")
    @safe
    def save_dashboard_config(self, pk: int) -> FlaskResponse:
        """Save email verify config on a dashboard.
        ---
        put:
          summary: Save dashboard email verify config
          parameters:
            - in: path
              name: pk
              schema: {type: integer}
          responses:
            200:
              description: Config saved
        """
        dash = db.session.query(Dashboard).filter_by(id=pk).one_or_none()
        if dash is None:
            return self.response_404()

        body = request.get_json(force=True, silent=True) or {}
        try:
            metadata: dict[str, Any] = json.loads(dash.json_metadata or "{}")
        except Exception:  # pylint: disable=broad-except
            metadata = {}

        metadata["email_verify_config"] = dict(body)
        dash.json_metadata = json.dumps(metadata)
        db.session.commit()

        return self.response(200, result={"dashboard_id": pk, "saved": True})

    @expose("/config/chart/<int:pk>", methods=("PUT",))
    @protect("can_configure_email_verify")
    @safe
    def save_chart_config(self, pk: int) -> FlaskResponse:
        """Save email verify config on a chart (slice).
        ---
        put:
          summary: Save chart email verify config
          parameters:
            - in: path
              name: pk
              schema: {type: integer}
          responses:
            200:
              description: Config saved
        """
        chart = db.session.query(Slice).filter_by(id=pk).one_or_none()
        if chart is None:
            return self.response_404()

        body = request.get_json(force=True, silent=True) or {}
        try:
            params: dict[str, Any] = json.loads(chart.params or "{}")
        except Exception:  # pylint: disable=broad-except
            params = {}

        params["email_verify_config"] = dict(body)
        chart.params = json.dumps(params)
        db.session.commit()

        return self.response(200, result={"chart_id": pk, "saved": True})

    # Send email

    @expose("/send", methods=("POST",))
    @protect("can_send_verification_email")
    @safe
    def send_email(self) -> FlaskResponse:
        """Send a verification or chargeback email to a merchant.
        ---
        post:
          summary: Send merchant verification or chargeback email
          requestBody:
            required: true
            content:
              application/json:
                schema:
                  type: object
                  required: [template_id, recipient_email]
                  properties:
                    template_id: {type: integer}
                    recipient_email: {type: string}
                    merchant_id: {type: string}
                    dashboard_id: {type: integer}
                    chart_id: {type: integer}
                    chargeback_reason: {type: string}
                    response_deadline: {type: string, format: date}
                    variables:
                      type: object
                      additionalProperties: {type: string}
          responses:
            200:
              description: Email sent
            400:
              $ref: '#/components/responses/400'
            401:
              $ref: '#/components/responses/401'
            403:
              $ref: '#/components/responses/403'
            409:
              description: Duplicate send blocked
            429:
              description: Rate limit exceeded
        """
        if not current_app.config.get("EMAIL_VERIFY_ENABLED", True):
            return self.response(
                403, message="Email verification feature is disabled."
            )

        body = request.get_json(force=True, silent=True) or {}

        template_id_raw: Any = body.get("template_id")
        template_id: int | None = int(template_id_raw) if template_id_raw else None
        recipient_email: str = str(body.get("recipient_email", "")).strip()
        merchant_id: str | None = (
            str(body.get("merchant_id")) if body.get("merchant_id") else None
        )
        dashboard_id_raw: Any = body.get("dashboard_id")
        dashboard_id: int | None = int(dashboard_id_raw) if dashboard_id_raw else None
        chart_id_raw: Any = body.get("chart_id")
        chart_id: int | None = int(chart_id_raw) if chart_id_raw else None

        raw_vars = body.get("variables") or {}
        if not isinstance(raw_vars, dict):
            return self.response(400, message="variables must be an object.")
        variables: dict[str, str] = {
            str(k): "" if v is None else str(v) for k, v in raw_vars.items()
        }

        cc_address: str = str(body.get("cc") or "").strip()
        bcc_address: str = str(body.get("bcc") or "").strip()

        if not template_id:
            return self.response(400, message="template_id is required.")
        if not recipient_email:
            return self.response(400, message="recipient_email is required.")

        _, recipient_err = _validate_email_addresses(recipient_email, "recipient_email")
        if recipient_err:
            return self.response(400, message=recipient_err)
        _, cc_err = _validate_email_addresses(cc_address, "cc")
        if cc_err:
            return self.response(400, message=cc_err)
        _, bcc_err = _validate_email_addresses(bcc_address, "bcc")
        if bcc_err:
            return self.response(400, message=bcc_err)

        # Load dashboard/chart config and verify feature + role permissions before
        # looking up the template to prevent unauthorized template enumeration.
        ev_config: dict[str, Any] | None = None
        if dashboard_id or chart_id:
            ev_config = _get_email_verify_config(
                dashboard_id=dashboard_id, chart_id=chart_id
            )
            if not ev_config or not ev_config.get("enabled"):
                return self.response(
                    403,
                    message="Email verification is not enabled on this dashboard/chart.",
                )

            allowed_roles: list[str] = ev_config.get("allowed_roles", [])
            if allowed_roles:
                user_roles = _user_role_names()
                if not set(user_roles).intersection(allowed_roles):
                    return self.response(
                        403,
                        message="Your role is not permitted to send emails from this dashboard.",
                    )

        # Load active template
        tpl = (
            db.session.query(EmailVerificationTemplate)
            .filter_by(id=template_id, is_active=True)
            .one_or_none()
        )
        if tpl is None:
            return self.response_404()

        # Enforce explicit opt-in for chargeback templates on configured charts/dashboards
        if ev_config is not None:
            allowed_types: list[str] = ev_config.get("allowed_types") or []
            if tpl.type == "chargeback":
                if "chargeback" not in allowed_types:
                    return self.response(
                        403,
                        message="Chargeback emails are not enabled on this dashboard/chart.",
                    )
            elif allowed_types and tpl.type not in allowed_types:
                return self.response(
                    400,
                    message=f"Template type '{tpl.type}' is not allowed on this dashboard.",
                )

        # Parse and validate optional chargeback deadline
        response_deadline, deadline_err = _parse_response_deadline(
            body.get("response_deadline")
        )
        if deadline_err:
            return self.response(400, message=deadline_err)

        chargeback_reason: str | None = None
        if tpl.type == "chargeback":
            chargeback_reason = (
                str(body.get("chargeback_reason") or "").strip()
                or tpl.chargeback_reason
                or None
            )
            for var_name in tpl.variables or []:
                if _is_deadline_var(var_name) and not str(
                    variables.get(var_name, "")
                ).strip():
                    return self.response(
                        400,
                        message=f"Chargeback deadline variable '{var_name}' is required.",
                    )

        # Rate limit check
        user_id = get_user_id() or 0
        rate_limit = int(
            current_app.config.get("EMAIL_VERIFY_RATE_LIMIT", "20/hour").split("/")[0]
        )
        if not _check_rate_limit(user_id, limit=rate_limit):
            return self.response(
                429,
                message=(
                    f"Rate limit exceeded. You may send at most "
                    f"{rate_limit} emails per hour."
                ),
            )

        # Idempotency — one successful send per (confirmation_code + template + recipient)
        confirmation_code: str | None = (
            str(variables.get("ConfirmationCode", "")).strip() or None
        )
        if confirmation_code and template_id:
            already_sent = (
                db.session.query(EmailVerificationLog)
                .filter(
                    EmailVerificationLog.confirmation_code == confirmation_code,
                    EmailVerificationLog.template_id == template_id,
                    EmailVerificationLog.recipient_email == recipient_email,
                    EmailVerificationLog.status == "sent",
                )
                .first()
            )
            if already_sent:
                email_kind = (
                    "chargeback email"
                    if tpl.type == "chargeback"
                    else "verification email"
                )
                return self.response(
                    409,
                    message=(
                        f"A {email_kind} has already been sent for "
                        f"ConfirmationCode '{confirmation_code}' using this template "
                        f"to '{recipient_email}'. Duplicate sends are not allowed."
                    ),
                )

        # Validate variables — only keys declared in template.variables are accepted
        allowed_vars: set[str] = set(tpl.variables or [])
        extra_vars = set(variables.keys()) - allowed_vars
        if extra_vars:
            return self.response(
                400,
                message=f"Extra variables not declared in template: {sorted(extra_vars)}",
            )

        # Render and sanitize the template
        try:
            rendered_subject, rendered_html, rendered_text = _render_template_bundle(
                tpl, variables
            )
        except ValueError as exc:
            return self.response(400, message=str(exc))

        delivery_cfg = _resolve_delivery_config(tpl.type)
        notify_mode = delivery_cfg["notify_mode"] or "cc"
        from_addr = delivery_cfg["from_address"] or ""
        if notify_mode == "cc" and from_addr and from_addr not in cc_address:
            cc_address = ",".join(filter(None, [cc_address, from_addr]))

        images = _load_pesapal_logo()
        status = "failed"
        error_message: str | None = None

        try:
            send_verification_email(
                to_address=recipient_email,
                subject=rendered_subject,
                html_body=rendered_html,
                text_body=rendered_text,
                images=images,
                cc=cc_address,
                bcc=bcc_address,
                from_address=from_addr or None,
            )
            status = "sent"
        except Exception as exc:  # pylint: disable=broad-except
            error_message = str(exc)
            logger.exception("Failed to send email to %s", recipient_email)

        zoho_ticket_id: str | None = None
        if status == "sent":
            zoho_ticket_id = _maybe_open_zoho_ticket(
                rendered_subject, rendered_html, delivery_cfg
            )

        log_id: int | None = None
        try:
            log = EmailVerificationLog(
                template_id=tpl.id,
                sent_by_fk=user_id,
                recipient_email=recipient_email,
                merchant_id=merchant_id,
                dashboard_id=dashboard_id,
                chart_id=chart_id,
                payload_snapshot=variables,
                status=status,
                error_message=error_message,
                sent_at=datetime.utcnow(),
                confirmation_code=confirmation_code,
                cc_address=cc_address or None,
                bcc_address=bcc_address or None,
                zoho_ticket_id=zoho_ticket_id,
                chargeback_reason=chargeback_reason,
                response_deadline=response_deadline,
            )
            db.session.add(log)
            db.session.commit()
            log_id = log.id
        except Exception as log_exc:  # pylint: disable=broad-except
            logger.exception("Failed to write email verify audit log: %s", log_exc)

        if status == "sent":
            return self.response(
                200,
                result={
                    "success": True,
                    "log_id": log_id,
                    "zoho_ticket_id": zoho_ticket_id,
                },
            )
        return self.response(
            200,
            result={"success": False, "error": error_message, "log_id": log_id},
        )

    # Audit log

    @expose("/logs", methods=("GET",))
    @protect("can_manage_email_templates")
    @safe
    def list_logs(self) -> FlaskResponse:
        """List email verification and chargeback audit logs.
        ---
        get:
          summary: List email audit logs
          parameters:
            - in: query
              name: dashboard_id
              schema: {type: integer}
            - in: query
              name: chart_id
              schema: {type: integer}
            - in: query
              name: merchant_id
              schema: {type: string}
            - in: query
              name: sent_by
              schema: {type: integer}
            - in: query
              name: status
              schema: {type: string}
            - in: query
              name: template_type
              schema: {type: string}
            - in: query
              name: chargeback_reason
              schema: {type: string}
            - in: query
              name: confirmation_code
              schema: {type: string}
            - in: query
              name: date_from
              schema: {type: string, format: date}
            - in: query
              name: date_to
              schema: {type: string, format: date}
            - in: query
              name: page
              schema: {type: integer}
            - in: query
              name: page_size
              schema: {type: integer}
          responses:
            200:
              description: Paginated audit log
        """
        dashboard_id = request.args.get("dashboard_id", type=int)
        chart_id = request.args.get("chart_id", type=int)
        merchant_id = request.args.get("merchant_id")
        sent_by = request.args.get("sent_by", type=int)
        status_filter = request.args.get("status")
        template_type = request.args.get("template_type")
        chargeback_reason = (request.args.get("chargeback_reason") or "").strip()
        confirmation_code = (request.args.get("confirmation_code") or "").strip()
        date_from = request.args.get("date_from")
        date_to = request.args.get("date_to")
        page = request.args.get("page", 0, type=int)
        page_size = min(request.args.get("page_size", 25, type=int), 100)

        query = db.session.query(EmailVerificationLog)
        if dashboard_id:
            query = query.filter(EmailVerificationLog.dashboard_id == dashboard_id)
        if chart_id:
            query = query.filter(EmailVerificationLog.chart_id == chart_id)
        if merchant_id:
            query = query.filter(EmailVerificationLog.merchant_id == merchant_id)
        if sent_by:
            query = query.filter(EmailVerificationLog.sent_by_fk == sent_by)
        if status_filter and status_filter in EMAIL_VERIFY_STATUSES:
            query = query.filter(EmailVerificationLog.status == status_filter)
        if template_type and template_type in TEMPLATE_TYPES:
            query = query.join(EmailVerificationLog.template).filter(
                EmailVerificationTemplate.type == template_type
            )
        if chargeback_reason:
            query = query.filter(
                EmailVerificationLog.chargeback_reason == chargeback_reason
            )
        if confirmation_code:
            query = query.filter(
                EmailVerificationLog.confirmation_code == confirmation_code
            )
        if date_from:
            try:
                query = query.filter(
                    EmailVerificationLog.sent_at
                    >= datetime.strptime(date_from, "%Y-%m-%d")
                )
            except ValueError:
                return self.response(
                    400, message="Invalid date_from format. Use YYYY-MM-DD."
                )
        if date_to:
            try:
                query = query.filter(
                    EmailVerificationLog.sent_at
                    <= datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1)
                )
            except ValueError:
                return self.response(
                    400, message="Invalid date_to format. Use YYYY-MM-DD."
                )

        total = query.count()
        logs = (
            query.order_by(EmailVerificationLog.sent_at.desc())
            .offset(page * page_size)
            .limit(page_size)
            .all()
        )

        result = [_serialize_log(log) for log in logs]
        return self.response(
            200, result=result, count=total, page=page, page_size=page_size
        )

    # Resend

    @expose("/resend/<int:log_id>", methods=("POST",))
    @protect("can_send_verification_email")
    @safe
    def resend_email(self, log_id: int) -> FlaskResponse:
        """Resend an email from a previous audit log entry.
        ---
        post:
          summary: Resend email from log entry
          parameters:
            - in: path
              name: log_id
              schema: {type: integer}
          responses:
            200:
              description: Email resent
            404:
              $ref: '#/components/responses/404'
        """
        original = (
            db.session.query(EmailVerificationLog)
            .filter_by(id=log_id)
            .one_or_none()
        )
        if original is None:
            return self.response_404()

        tpl = (
            db.session.query(EmailVerificationTemplate)
            .filter_by(id=original.template_id, is_active=True)
            .one_or_none()
        )
        if tpl is None:
            return self.response(
                400,
                message="The original template is no longer active and cannot be used for resend.",
            )

        user_id = get_user_id() or 0
        rate_limit = int(
            current_app.config.get("EMAIL_VERIFY_RATE_LIMIT", "20/hour").split("/")[0]
        )
        if not _check_rate_limit(user_id, limit=rate_limit):
            return self.response(
                429,
                message=f"Rate limit exceeded. You may send at most {rate_limit} emails per hour.",
            )

        variables: dict[str, Any] = dict(original.payload_snapshot or {})

        try:
            reminder_subject, rendered_html, rendered_text = _render_template_bundle(
                tpl, variables, subject_prefix="[Polite Reminder] "
            )
        except ValueError as exc:
            return self.response(400, message=str(exc))

        delivery_cfg = _resolve_delivery_config(tpl.type)
        notify_mode = delivery_cfg["notify_mode"] or "cc"
        from_addr = delivery_cfg["from_address"] or ""
        cc_address: str = original.cc_address or ""
        bcc_address: str = original.bcc_address or ""
        if notify_mode == "cc" and from_addr and from_addr not in cc_address:
            cc_address = ",".join(filter(None, [cc_address, from_addr]))

        images = _load_pesapal_logo()
        status = "failed"
        error_message: str | None = None

        try:
            send_verification_email(
                to_address=original.recipient_email,
                subject=reminder_subject,
                html_body=rendered_html,
                text_body=rendered_text,
                images=images,
                cc=cc_address,
                bcc=bcc_address,
                from_address=from_addr or None,
            )
            status = "sent"
        except Exception as exc:  # pylint: disable=broad-except
            error_message = str(exc)
            logger.exception("Resend failed for log_id=%s: %s", log_id, exc)

        zoho_ticket_id: str | None = None
        if status == "sent":
            zoho_ticket_id = _maybe_open_zoho_ticket(
                reminder_subject, rendered_html, delivery_cfg
            )

        new_log_id: int | None = None
        try:
            new_log = EmailVerificationLog(
                template_id=original.template_id,
                sent_by_fk=user_id,
                recipient_email=original.recipient_email,
                merchant_id=original.merchant_id,
                dashboard_id=original.dashboard_id,
                chart_id=original.chart_id,
                payload_snapshot=variables,
                status=status,
                error_message=error_message,
                sent_at=datetime.utcnow(),
                confirmation_code=original.confirmation_code,
                cc_address=cc_address or None,
                bcc_address=bcc_address or None,
                zoho_ticket_id=zoho_ticket_id,
                chargeback_reason=original.chargeback_reason,
                response_deadline=original.response_deadline,
            )
            db.session.add(new_log)
            db.session.commit()
            new_log_id = new_log.id
        except Exception as log_exc:  # pylint: disable=broad-except
            logger.exception("Failed to write resend audit log: %s", log_exc)

        if status == "sent":
            return self.response(
                200,
                result={
                    "success": True,
                    "log_id": new_log_id,
                    "zoho_ticket_id": zoho_ticket_id,
                },
            )
        return self.response(
            200,
            result={"success": False, "error": error_message, "log_id": new_log_id},
        )


# Validation helpers


def _validate_template_body(body: dict[str, Any]) -> str | None:
    """Return an error message string if template payload validation fails, else None."""
    for field in ("name", "type", "subject", "html_body"):
        if not body.get(field):
            return f"Field '{field}' is required."
    if body["type"] not in TEMPLATE_TYPES:
        return (
            f"Invalid type '{body['type']}'. "
            f"Must be one of: {', '.join(TEMPLATE_TYPES)}."
        )
    if body["type"] == "chargeback":
        reason = str(body.get("chargeback_reason") or "").strip()
        if not reason:
            return "Field 'chargeback_reason' is required for chargeback templates."
        if len(reason) > 255:
            return "Field 'chargeback_reason' must be 255 characters or fewer."
        sector = str(body.get("sector") or "").strip()
        if len(sector) > 100:
            return "Field 'sector' must be 100 characters or fewer."

    try:
        validate_template_syntax(str(body["subject"]))
        validate_template_syntax(str(body["html_body"]))
        if body.get("text_body"):
            validate_template_syntax(str(body["text_body"]))
    except ValueError as exc:
        return str(exc)

    return None
