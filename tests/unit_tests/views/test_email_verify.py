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
"""Unit tests for chargeback extensions and XSS/SSTI hardening in Email Verify."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from flask import Flask

from superset.models.email_verify import (
    EmailVerificationLog,
    EmailVerificationTemplate,
    TEMPLATE_TYPES,
)
from superset.utils.email_verify_mailer import (
    render_html_template,
    render_text_template,
    sanitize_email_html,
    sanitize_email_subject,
    validate_template_syntax,
)
from superset.views.email_verify import (
    _resolve_delivery_config,
    _validate_email_addresses,
    _validate_template_body,
)


def test_template_types_include_chargeback() -> None:
    assert "chargeback" in TEMPLATE_TYPES
    assert "transaction_verification" in TEMPLATE_TYPES
    assert "merchant_verification" in TEMPLATE_TYPES


@pytest.mark.parametrize(
    "payload",
    [
        "{{ ''.__class__.__mro__ }}",
        "{{ cycler.__init__.__globals__ }}",
        "{% import os %}",
        "{{ MerchantName | upper }}",
        "{{ MerchantName[0] }}",
        "{{ range(10) }}",
    ],
)
def test_validate_template_syntax_rejects_ssti_and_expressions(payload: str) -> None:
    with pytest.raises(ValueError):
        validate_template_syntax(f"<p>{payload}</p>")


def test_validate_template_syntax_allows_plain_placeholders() -> None:
    validate_template_syntax(
        "<p>Dear {{ MerchantName }}, respond before {{ Deadline }}.</p>"
    )


def test_render_html_template_escapes_xss_in_variables() -> None:
    template = "<p>Merchant: {{ MerchantName }}</p>"
    rendered = render_html_template(
        template, {"MerchantName": '<script>alert("xss")</script><b>Co</b>'}
    )
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered


def test_render_text_template_preserves_plain_text_characters() -> None:
    rendered = render_text_template(
        "Notice for {{ MerchantName }}", {"MerchantName": "A & B Tours"}
    )
    assert rendered == "Notice for A & B Tours"


def test_sanitize_email_html_strips_dangerous_tags_css_escapes_and_smuggled_styles() -> None:
    dirty = (
        '<div onclick="alert(1)">Hello'
        "<script>alert(1)</script>"
        '<iframe src="https://evil.example"></iframe>'
        '<svg onload="alert(1)"></svg>'
        '<img src="x" onerror="alert(1)" />'
        '<a href="javascript:alert(1)">Bad link</a>'
        '<a href="data:text/html,<script>alert(1)</script>">Bad data</a>'
        '<textarea><style>body { background: url(https://evil.example/leak); }</style></textarea>'
        '<p style="background:url(java\\73 cript:alert(1));width:exp/**/ression(alert(1));height:\\65 xpression(alert(1))">Styled</p>'
        "</div>"
    )
    cleaned = sanitize_email_html(dirty)
    lower = cleaned.lower()
    assert "<script" not in lower
    assert "<iframe" not in lower
    assert "<svg" not in lower
    assert "onclick" not in lower
    assert "onerror" not in lower
    assert "onload" not in lower
    assert "javascript:" not in lower
    assert "data:text/html" not in lower
    assert "expression(" not in lower
    assert "evil.example/leak" not in lower


def test_sanitize_email_html_preserves_pesapal_layout_and_cid_logo() -> None:
    sample_doc = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <style>
    @media only screen and (max-width: 480px) {
      .content-td { padding: 12px 24px !important; }
    }
    @import url("https://evil.example/steal.css");
  </style>
</head>
<body style="background-color: #f4f7fa; color: #1a1f36;">
  <table width="100%" bgcolor="#f4f7fa">
    <tr>
      <td>
        <a href="https://www.pesapal.com" target="_blank">
          <img src="cid:pesapal_logo" alt="Pesapal" width="130" />
        </a>
        <p>Dear {{ MerchantName }},</p>
        <a href="mailto:risk@pesapal.com">risk@pesapal.com</a>
      </td>
    </tr>
  </table>
</body>
</html>"""
    cleaned = sanitize_email_html(sample_doc, preserve_placeholders=True)
    assert "<!DOCTYPE html>" in cleaned
    assert '<html lang="en">' in cleaned
    assert "@media only screen" in cleaned
    assert "@import" not in cleaned
    assert 'style="background-color: #f4f7fa; color: #1a1f36;"' in cleaned
    assert 'src="cid:pesapal_logo"' in cleaned
    assert 'rel="noopener noreferrer"' in cleaned
    assert 'href="mailto:risk@pesapal.com"' in cleaned
    assert "{{ MerchantName }}" in cleaned


def test_sanitize_email_subject_prevents_header_injection() -> None:
    assert (
        sanitize_email_subject("Chargeback\r\nBcc: attacker@evil.com")
        == "Chargeback Bcc: attacker@evil.com"
    )


def test_validate_email_addresses_blocks_crlf_and_invalid_emails() -> None:
    _, err = _validate_email_addresses(
        "merchant@example.com\r\nBcc: evil@example.com", "recipient_email"
    )
    assert err is not None

    _, err_bad = _validate_email_addresses("not-an-email", "cc")
    assert err_bad is not None

    addrs, err_ok = _validate_email_addresses(
        "a@example.com; b@example.com", "bcc"
    )
    assert err_ok is None
    assert addrs == ["a@example.com", "b@example.com"]


def test_validate_template_body_requires_chargeback_reason() -> None:
    err = _validate_template_body(
        {
            "name": "CB Template",
            "type": "chargeback",
            "subject": "Dispute {{ ConfirmationCode }}",
            "html_body": "<p>{{ Deadline }}</p>",
        }
    )
    assert err == "Field 'chargeback_reason' is required for chargeback templates."

    ok = _validate_template_body(
        {
            "name": "CB Template",
            "type": "chargeback",
            "chargeback_reason": "Services Not Rendered",
            "sector": "Hotel",
            "subject": "Dispute {{ ConfirmationCode }}",
            "html_body": "<p>{{ Deadline }}</p>",
        }
    )
    assert ok is None


def test_resolve_delivery_config_falls_back_to_email_verify_defaults() -> None:
    app = Flask(__name__)
    app.config["EMAIL_VERIFY_FROM_ADDRESS"] = "risk@pesapal.com"
    app.config["EMAIL_VERIFY_NOTIFY_MODE"] = "cc"
    app.config["ZOHO_DESK_DEPT_ID"] = "dept-1"
    app.config["ZOHO_DESK_CLASS"] = "Verification"
    app.config["ZOHO_DESK_SUBCATEGORY"] = "General"

    with app.app_context():
        cfg = _resolve_delivery_config("chargeback")
        assert cfg["from_address"] == "risk@pesapal.com"
        assert cfg["notify_mode"] == "cc"
        assert cfg["zoho_dept_id"] == "dept-1"

        app.config["CHARGEBACK_FROM_ADDRESS"] = "chargebacks@pesapal.com"
        app.config["CHARGEBACK_ZOHO_DESK_DEPT_ID"] = "dept-cb"
        overridden = _resolve_delivery_config("chargeback")
        assert overridden["from_address"] == "chargebacks@pesapal.com"
        assert overridden["zoho_dept_id"] == "dept-cb"


def test_create_chargeback_template_api_sanitizes_and_rejects_ssti(
    client: Any,
    full_api_access: None,
) -> None:
    # Missing chargeback_reason -> 400
    resp_missing = client.post(
        "/api/v1/email-verify/templates",
        data=json.dumps(
            {
                "name": "CB Test",
                "type": "chargeback",
                "subject": "Dispute {{ ConfirmationCode }}",
                "html_body": "<p>{{ Deadline }}</p>",
            }
        ),
        content_type="application/json",
    )
    assert resp_missing.status_code == 400

    # SSTI payload -> 400
    resp_ssti = client.post(
        "/api/v1/email-verify/templates",
        data=json.dumps(
            {
                "name": "CB SSTI",
                "type": "chargeback",
                "chargeback_reason": "Fraud",
                "subject": "Dispute",
                "html_body": "<p>{{ ''.__class__ }}</p>",
            }
        ),
        content_type="application/json",
    )
    assert resp_ssti.status_code == 400

    added: list[Any] = []
    with (
        patch("superset.views.email_verify.get_user_id", return_value=1),
        patch("superset.views.email_verify.db.session") as mock_db,
    ):
        mock_db.add.side_effect = added.append
        resp_ok = client.post(
            "/api/v1/email-verify/templates",
            data=json.dumps(
                {
                    "name": "CB Hotel",
                    "type": "chargeback",
                    "chargeback_reason": "Services Not Rendered",
                    "sector": "Hotel",
                    "subject": "Dispute {{ ConfirmationCode }}",
                    "html_body": '<p>Dear {{ MerchantName }}</p><script>alert(1)</script>',
                }
            ),
            content_type="application/json",
        )
        assert resp_ok.status_code == 201
        assert len(added) == 1
        saved_tpl: EmailVerificationTemplate = added[0]
        assert "<script>" not in saved_tpl.html_body
        assert saved_tpl.chargeback_reason == "Services Not Rendered"
        assert saved_tpl.sector == "Hotel"


def test_send_chargeback_requires_explicit_chart_opt_in(
    client: Any,
    full_api_access: None,
) -> None:
    tpl = EmailVerificationTemplate(
        id=101,
        name="Incorrect Charge",
        type="chargeback",
        chargeback_reason="Incorrect Charge",
        subject="Dispute {{ ConfirmationCode }}",
        html_body="<p>Respond by {{ Deadline }}</p>",
        variables=["ConfirmationCode", "Deadline"],
        is_active=True,
        created_by_fk=1,
    )
    future_iso = (date.today() + timedelta(days=5)).isoformat()
    payload = {
        "template_id": 101,
        "recipient_email": "merchant@example.com",
        "chart_id": 55,
        "chargeback_reason": "Incorrect Charge",
        "response_deadline": future_iso,
        "variables": {
            "ConfirmationCode": "ABC123",
            "Deadline": "7th January 2027",
        },
    }

    with (
        patch(
            "superset.views.email_verify._get_email_verify_config",
            return_value={"enabled": True, "allowed_types": [], "allowed_roles": []},
        ),
        patch("superset.views.email_verify.db.session") as mock_db,
    ):
        mock_db.query.return_value.filter_by.return_value.one_or_none.return_value = tpl
        resp = client.post(
            "/api/v1/email-verify/send",
            data=json.dumps(payload),
            content_type="application/json",
        )
        assert resp.status_code == 403
        assert "Chargeback emails are not enabled" in resp.get_json()["message"]


def test_send_chargeback_validates_deadline_logs_and_blocks_duplicates(
    client: Any,
    full_api_access: None,
) -> None:
    tpl = EmailVerificationTemplate(
        id=102,
        name="Services Not Rendered - Hotel",
        type="chargeback",
        chargeback_reason="Services Not Rendered",
        sector="Hotel",
        subject="Chargeback {{ ConfirmationCode }}",
        html_body="<p>Dear {{ MerchantName }}, respond by {{ Deadline }}</p>",
        variables=["ConfirmationCode", "MerchantName", "Deadline"],
        is_active=True,
        created_by_fk=1,
    )

    past_iso = (date.today() - timedelta(days=1)).isoformat()
    with (
        patch(
            "superset.views.email_verify._get_email_verify_config",
            return_value={
                "enabled": True,
                "allowed_types": ["chargeback"],
                "allowed_roles": [],
            },
        ),
        patch("superset.views.email_verify.db.session") as mock_db,
    ):
        mock_db.query.return_value.filter_by.return_value.one_or_none.return_value = tpl
        resp_past = client.post(
            "/api/v1/email-verify/send",
            data=json.dumps(
                {
                    "template_id": 102,
                    "recipient_email": "merchant@example.com",
                    "chart_id": 55,
                    "response_deadline": past_iso,
                    "variables": {
                        "ConfirmationCode": "ABC123",
                        "MerchantName": "Safari Lodge",
                        "Deadline": "1st January 2020",
                    },
                }
            ),
            content_type="application/json",
        )
        assert resp_past.status_code == 400
        assert "past" in resp_past.get_json()["message"]

    future_date = date.today() + timedelta(days=7)
    valid_payload = {
        "template_id": 102,
        "recipient_email": "merchant@example.com",
        "chart_id": 55,
        "chargeback_reason": "Services Not Rendered",
        "response_deadline": future_date.isoformat(),
        "variables": {
            "ConfirmationCode": "ABC123",
            "MerchantName": "Safari Lodge",
            "Deadline": "16th December 2026",
        },
    }

    added_rows: list[Any] = []
    with (
        patch(
            "superset.views.email_verify._get_email_verify_config",
            return_value={
                "enabled": True,
                "allowed_types": ["chargeback"],
                "allowed_roles": [],
            },
        ),
        patch("superset.views.email_verify.get_user_id", return_value=7),
        patch("superset.views.email_verify._check_rate_limit", return_value=True),
        patch("superset.views.email_verify.send_verification_email") as mock_send,
        patch("superset.views.email_verify.db.session") as mock_db,
    ):
        mock_db.query.return_value.filter_by.return_value.one_or_none.return_value = tpl
        mock_db.query.return_value.filter.return_value.first.return_value = None
        mock_db.add.side_effect = added_rows.append
        resp_ok = client.post(
            "/api/v1/email-verify/send",
            data=json.dumps(valid_payload),
            content_type="application/json",
        )
        assert resp_ok.status_code == 200
        assert resp_ok.get_json()["result"]["success"] is True
        mock_send.assert_called_once()
        assert len(added_rows) == 1
        log_entry: EmailVerificationLog = added_rows[0]
        assert log_entry.chargeback_reason == "Services Not Rendered"
        assert log_entry.response_deadline == future_date

    # Duplicate send -> 409
    with (
        patch(
            "superset.views.email_verify._get_email_verify_config",
            return_value={
                "enabled": True,
                "allowed_types": ["chargeback"],
                "allowed_roles": [],
            },
        ),
        patch("superset.views.email_verify.get_user_id", return_value=7),
        patch("superset.views.email_verify._check_rate_limit", return_value=True),
        patch("superset.views.email_verify.db.session") as mock_db,
    ):
        mock_db.query.return_value.filter_by.return_value.one_or_none.return_value = tpl
        mock_db.query.return_value.filter.return_value.first.return_value = EmailVerificationLog(
            id=1
        )
        resp_dup = client.post(
            "/api/v1/email-verify/send",
            data=json.dumps(valid_payload),
            content_type="application/json",
        )
        assert resp_dup.status_code == 409
        assert "chargeback email" in resp_dup.get_json()["message"]


def test_list_logs_filters_and_resend_preserves_chargeback_fields(
    client: Any,
    full_api_access: None,
) -> None:
    future_date = date.today() + timedelta(days=5)
    tpl = EmailVerificationTemplate(
        id=102,
        name="Fraud - POS CNP",
        type="chargeback",
        chargeback_reason="Fraud",
        subject="Chargeback {{ ConfirmationCode }}",
        html_body="<p>{{ Deadline }}</p>",
        variables=["ConfirmationCode", "Deadline"],
        is_active=True,
        created_by_fk=1,
    )
    existing_log = EmailVerificationLog(
        id=50,
        template_id=102,
        sent_by_fk=7,
        recipient_email="merchant@example.com",
        merchant_id="M-1",
        payload_snapshot={"ConfirmationCode": "C-1", "Deadline": "14th December 2026"},
        status="sent",
        sent_at=datetime.utcnow(),
        confirmation_code="C-1",
        chargeback_reason="Fraud",
        response_deadline=future_date,
    )
    existing_log.template = tpl
    existing_log.sent_by = None

    with patch("superset.views.email_verify.db.session") as mock_db:
        query_mock = mock_db.query.return_value
        query_mock.filter.return_value = query_mock
        query_mock.join.return_value = query_mock
        query_mock.count.return_value = 1
        query_mock.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [
            existing_log
        ]

        resp_logs = client.get(
            "/api/v1/email-verify/logs?template_type=chargeback&chargeback_reason=Fraud&status=sent&confirmation_code=C-1"
        )
        assert resp_logs.status_code == 200
        body = resp_logs.get_json()
        assert body["count"] == 1
        assert body["result"][0]["chargeback_reason"] == "Fraud"
        assert body["result"][0]["response_deadline"] == future_date.isoformat()

    added_resends: list[Any] = []
    with (
        patch("superset.views.email_verify.get_user_id", return_value=7),
        patch("superset.views.email_verify._check_rate_limit", return_value=True),
        patch("superset.views.email_verify.send_verification_email"),
        patch("superset.views.email_verify.db.session") as mock_db,
    ):
        mock_db.query.return_value.filter_by.return_value.one_or_none.side_effect = [
            existing_log,
            tpl,
        ]
        mock_db.add.side_effect = added_resends.append
        resp_resend = client.post("/api/v1/email-verify/resend/50")
        assert resp_resend.status_code == 200
        assert len(added_resends) == 1
        assert added_resends[0].chargeback_reason == "Fraud"
        assert added_resends[0].response_deadline == future_date
