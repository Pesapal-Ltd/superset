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
Email dispatch and template sanitization utility for Merchant Email Verification
and Chargeback Notifications.

Supports SMTP (via Superset's existing send_email_smtp) with a provider
abstraction that allows SendGrid / SES to be dropped in by changing the
EMAIL_VERIFY_PROVIDER config key, without modifying call sites.
"""
from __future__ import annotations

import html
import logging
import re
from typing import Any

import nh3
from flask import current_app
from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError, nodes
from jinja2.exceptions import SecurityError
from jinja2.sandbox import ImmutableSandboxedEnvironment

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Jinja2 rendering & AST validation
# ---------------------------------------------------------------------------

# Sandboxed environments with empty globals block SSTI gadgets.
# HTML rendering enables autoescaping unconditionally (select_autoescape returns
# False for from_string() calls without a template name).
_html_jinja_env = ImmutableSandboxedEnvironment(
    autoescape=True,
    undefined=StrictUndefined,
)
_html_jinja_env.globals.clear()

_text_jinja_env = ImmutableSandboxedEnvironment(
    autoescape=False,
    undefined=StrictUndefined,
)
_text_jinja_env.globals.clear()

_VAR_PLACEHOLDER_RE = re.compile(r"\{\{\s*(\w+)\s*\}\}")

# ---------------------------------------------------------------------------
# HTML / CSS sanitization rules
# ---------------------------------------------------------------------------

_EMAIL_ALLOWED_TAGS: set[str] = {
    "a",
    "abbr",
    "b",
    "blockquote",
    "br",
    "caption",
    "center",
    "code",
    "col",
    "colgroup",
    "dd",
    "del",
    "div",
    "dl",
    "dt",
    "em",
    "font",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "i",
    "img",
    "ins",
    "li",
    "mark",
    "ol",
    "p",
    "pre",
    "q",
    "s",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "u",
    "ul",
}

_EMAIL_CLEAN_CONTENT_TAGS: set[str] = {
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "applet",
    "svg",
    "math",
    "noscript",
    "template",
    "textarea",
    "title",
}

_EMAIL_GENERIC_ATTRIBUTES: set[str] = {
    "class",
    "id",
    "dir",
    "lang",
    "style",
    "title",
    "align",
    "valign",
    "bgcolor",
    "width",
    "height",
}

# Note: "rel" must not appear in attributes["a"] when link_rel is set in nh3.
_EMAIL_TAG_ATTRIBUTES: dict[str, set[str]] = {
    "a": {"href", "target", "name"},
    "img": {"src", "alt", "border", "hspace", "vspace"},
    "table": {"border", "cellpadding", "cellspacing", "role", "summary"},
    "td": {"colspan", "rowspan", "nowrap", "headers"},
    "th": {"colspan", "rowspan", "nowrap", "scope"},
    "col": {"span"},
    "colgroup": {"span"},
    "font": {"color", "face", "size"},
}

_EMAIL_URL_SCHEMES: set[str] = {"http", "https", "mailto", "tel", "cid"}

_FULL_DOC_RE = re.compile(r"<!doctype|<html\b|<body\b", re.IGNORECASE)
_HTML_LANG_RE = re.compile(r"<html\b[^>]*\blang\s*=\s*['\"]?([a-zA-Z0-9-]{2,20})['\"]?", re.IGNORECASE)
_STYLE_BLOCK_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
_HEAD_BLOCK_RE = re.compile(r"<head\b[^>]*>.*?</head>", re.IGNORECASE | re.DOTALL)
_BODY_TAG_RE = re.compile(
    r"<body\b([^>]*)>(.*?)</body>", re.IGNORECASE | re.DOTALL
)
_BODY_ATTR_RE = re.compile(
    r"\b(style|bgcolor|class|id|dir|width)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))",
    re.IGNORECASE,
)

_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_HEX_ESCAPE_RE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?")
_CSS_IMPORT_RE = re.compile(r"@import\b[^;]*;?", re.IGNORECASE)
_CSS_EXPRESSION_RE = re.compile(r"expression\s*\([^)]*\)", re.IGNORECASE)
_CSS_BEHAVIOR_RE = re.compile(r"(?:behavior|-moz-binding)\s*:[^;}\"']*;?", re.IGNORECASE)
_CSS_URL_RE = re.compile(r"url\s*\(([^)]*)\)", re.IGNORECASE)
_DANGEROUS_RAW_TEXT_RE = re.compile(
    r"<(?:script|textarea|noscript|template|svg|math)\b[^>]*>.*?</(?:script|textarea|noscript|template|svg|math)>",
    re.IGNORECASE | re.DOTALL,
)


def _decode_css_hex_escape(match: re.Match[str]) -> str:
    """Decode valid CSS hex escapes so obfuscated directives cannot bypass filters."""
    code = int(match.group(1), 16)
    if code == 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return ""
    return chr(code)


def _sanitize_css(css_text: str) -> str:
    """Strip dangerous CSS constructs (tag breakouts, @import, expressions, unsafe url())."""
    if not css_text:
        return ""
    cleaned = _CSS_COMMENT_RE.sub("", css_text)
    cleaned = _CSS_HEX_ESCAPE_RE.sub(_decode_css_hex_escape, cleaned)
    cleaned = cleaned.replace("\\", "")
    cleaned = cleaned.replace("<", "")
    cleaned = _CSS_IMPORT_RE.sub("", cleaned)
    cleaned = _CSS_EXPRESSION_RE.sub("", cleaned)
    cleaned = _CSS_BEHAVIOR_RE.sub("", cleaned)

    def _filter_url(match: re.Match[str]) -> str:
        target = match.group(1).strip().strip("\"'").strip()
        if target.lower().startswith(("https://", "http://")):
            return match.group(0)
        return "none"

    return _CSS_URL_RE.sub(_filter_url, cleaned)


def _clean_email_attribute(tag: str, attr: str, value: str) -> str | None:
    """Validate and sanitize per-attribute values during nh3 cleaning."""
    del tag
    if attr == "style":
        cleaned = _sanitize_css(value).strip()
        return cleaned or None
    if attr == "target":
        return value if value in ("_blank", "_self") else None
    return value


def _extract_safe_body_attrs(raw_attrs: str) -> str:
    """Extract and sanitize safe attributes from an HTML <body> tag."""
    if not raw_attrs:
        return ""
    attrs: list[str] = []
    seen: set[str] = set()
    for match in _BODY_ATTR_RE.finditer(raw_attrs):
        name = match.group(1).lower()
        if name in seen:
            continue
        raw_val = match.group(2) if match.group(2) is not None else (
            match.group(3) if match.group(3) is not None else (match.group(4) or "")
        )
        if name == "style":
            val = _sanitize_css(raw_val).strip()
        else:
            val = re.sub(r"[\r\n<>\"']", "", raw_val).strip()
        if val:
            seen.add(name)
            attrs.append(f'{name}="{html.escape(val, quote=True)}"')
    return (" " + " ".join(attrs)) if attrs else ""


def sanitize_email_html(
    raw_html: str,
    *,
    preserve_placeholders: bool = False,
) -> str:
    """Sanitize email HTML with nh3 while preserving responsive email layout.

    Supports both full HTML documents (<!DOCTYPE html>, <html>, <head>, <style>,
    <body>) and HTML fragments, as well as inline ``cid:`` image references.

    When ``preserve_placeholders`` is True, plain ``{{ variable }}`` tokens are
    temporarily shielded so ``nh3`` does not percent-encode braces inside
    attributes such as ``mailto:{{ ContactEmail }}``. Rendered output must be
    sanitized with ``preserve_placeholders=False``.
    """
    if not raw_html:
        return ""

    working = raw_html
    placeholder_map: dict[str, str] = {}
    if preserve_placeholders:
        def _shield(match: re.Match[str]) -> str:
            token = f"JINJAVARTOKEN{len(placeholder_map)}END"
            placeholder_map[token] = f"{{{{ {match.group(1)} }}}}"
            return token

        working = _VAR_PLACEHOLDER_RE.sub(_shield, working)

    is_full_doc = bool(_FULL_DOC_RE.search(working))
    lang_match = _HTML_LANG_RE.search(working)
    safe_lang = lang_match.group(1) if lang_match else "en"

    # Extract and sanitize <style> blocks after stripping dangerous raw-text
    # containers so e.g. <textarea><style>...</style></textarea> cannot smuggle CSS.
    style_source = _DANGEROUS_RAW_TEXT_RE.sub("", working)
    style_blocks: list[str] = []
    for style_match in _STYLE_BLOCK_RE.finditer(style_source):
        cleaned_css = _sanitize_css(style_match.group(1)).strip()
        if cleaned_css:
            style_blocks.append(f"<style>\n{cleaned_css}\n</style>")
    sanitized_styles = "\n".join(style_blocks)

    body_attrs = ""
    body_match = _BODY_TAG_RE.search(working)
    if body_match:
        body_attrs = _extract_safe_body_attrs(body_match.group(1))
        body_source = body_match.group(2)
    else:
        body_source = _HEAD_BLOCK_RE.sub("", working)
        body_source = _STYLE_BLOCK_RE.sub("", body_source)

    cleaned_body = nh3.clean(
        body_source,
        tags=_EMAIL_ALLOWED_TAGS,
        clean_content_tags=_EMAIL_CLEAN_CONTENT_TAGS,
        generic_attributes=_EMAIL_GENERIC_ATTRIBUTES,
        attributes=_EMAIL_TAG_ATTRIBUTES,
        url_schemes=_EMAIL_URL_SCHEMES,
        link_rel="noopener noreferrer",
        strip_comments=True,
        attribute_filter=_clean_email_attribute,
    )

    if is_full_doc:
        head_parts = [
            '<meta charset="UTF-8" />',
            '<meta name="viewport" content="width=device-width, initial-scale=1.0" />',
        ]
        if sanitized_styles:
            head_parts.append(sanitized_styles)
        head_content = "\n".join(head_parts)
        result = (
            "<!DOCTYPE html>\n"
            f'<html lang="{html.escape(safe_lang, quote=True)}">\n'
            "<head>\n"
            f"{head_content}\n"
            "</head>\n"
            f"<body{body_attrs}>\n"
            f"{cleaned_body}\n"
            "</body>\n"
            "</html>"
        )
    elif sanitized_styles:
        result = f"{sanitized_styles}\n{cleaned_body}"
    else:
        result = cleaned_body

    if placeholder_map:
        for token, original in placeholder_map.items():
            result = result.replace(token, original)

    return result


def validate_template_syntax(template_body: str) -> None:
    """Validate that a template uses only plain ``{{ variable_name }}`` placeholders.

    Rejects Jinja2 control blocks, filters, function calls, attribute lookups,
    subscripts, and other complex expressions to prevent SSTI attacks.

    Raises:
        ValueError: If the template has syntax errors or disallowed Jinja2 nodes.
    """
    try:
        parsed = _html_jinja_env.parse(template_body)
    except TemplateSyntaxError as exc:
        context = ""
        if exc.lineno is not None:
            lines = template_body.splitlines()
            if 0 < exc.lineno <= len(lines):
                error_line = lines[exc.lineno - 1]
                context = f" at line {exc.lineno}: '{error_line.strip()}'"
        raise ValueError(f"Template syntax error{context}: {exc.message}") from exc

    for stmt in parsed.body:
        if not isinstance(stmt, nodes.Output):
            raise ValueError(
                "Only plain {{ variable_name }} placeholders are allowed in email templates."
            )
        for child in stmt.nodes:
            if not isinstance(child, (nodes.TemplateData, nodes.Name)):
                raise ValueError(
                    "Only plain {{ variable_name }} placeholders are allowed in email templates."
                )


def sanitize_email_subject(subject: str) -> str:
    """Remove CR/LF characters from rendered subjects to prevent header injection."""
    return re.sub(r"[\r\n]+", " ", subject).strip()


def render_html_template(template_body: str, variables: dict[str, Any]) -> str:
    """Render and sanitize an HTML email template with strict variable checking."""
    validate_template_syntax(template_body)
    try:
        rendered = _html_jinja_env.from_string(template_body).render(**variables)
    except (UndefinedError, SecurityError) as exc:
        raise ValueError(f"Template rendering error: {exc}") from exc
    return sanitize_email_html(rendered, preserve_placeholders=False)


def render_text_template(template_body: str, variables: dict[str, Any]) -> str:
    """Render a plain-text template or subject without HTML entity escaping."""
    validate_template_syntax(template_body)
    try:
        return _text_jinja_env.from_string(template_body).render(**variables)
    except (UndefinedError, SecurityError) as exc:
        raise ValueError(f"Template rendering error: {exc}") from exc


def render_template(
    template_body: str,
    variables: dict[str, Any],
    *,
    is_html: bool = True,
) -> str:
    """Render a Jinja2 template string with the supplied variables.

    Raises:
        ValueError: If a variable referenced in the template is missing or
                    if the template contains disallowed/invalid syntax.
    """
    if is_html:
        return render_html_template(template_body, variables)
    return render_text_template(template_body, variables)


# ---------------------------------------------------------------------------
# Provider interface
# ---------------------------------------------------------------------------


def send_verification_email(
    to_address: str,
    subject: str,
    html_body: str,
    text_body: str | None = None,
    images: dict[str, bytes] | None = None,
    cc: str = "",
    bcc: str = "",
    from_address: str | None = None,
) -> bool:
    """Dispatch an email through the configured provider.

    Args:
        to_address: Recipient email address.
        subject: Email subject line (already rendered).
        html_body: HTML email body (already rendered).
        text_body: Optional plain-text fallback (already rendered).
        images: Optional dictionary of image content indexed by CID.
        cc: Comma-separated CC email addresses.
        bcc: Comma-separated BCC email addresses.
        from_address: Optional explicit sender override.

    Returns:
        True on success.

    Raises:
        RuntimeError: If the provider is unknown or dispatch fails.
    """
    config = current_app.config
    provider = config.get("EMAIL_VERIFY_PROVIDER", "smtp").lower()

    if provider == "smtp":
        return _send_via_smtp(
            to_address,
            subject,
            html_body,
            text_body,
            images,
            config,
            cc=cc,
            bcc=bcc,
            from_address=from_address,
        )
    if provider == "sendgrid":
        return _send_via_sendgrid(
            to_address,
            subject,
            html_body,
            text_body,
            config,
            from_address=from_address,
        )
    if provider == "ses":
        return _send_via_ses(
            to_address,
            subject,
            html_body,
            text_body,
            config,
            from_address=from_address,
        )

    raise RuntimeError(
        f"Unknown EMAIL_VERIFY_PROVIDER '{provider}'. "
        "Valid values: 'smtp', 'sendgrid', 'ses'."
    )


def _resolve_from_address(
    config: dict[str, Any],
    from_address: str | None = None,
    *,
    include_smtp_fallback: bool = True,
) -> str:
    """Return explicit sender override or fall back to configured default."""
    if from_address:
        return from_address
    resolved = (
        config.get("EMAIL_VERIFY_FROM_ADDRESS")
        or config.get("EMAIL_NOTIFY_ADDRESS")
        or ""
    )
    if not resolved and include_smtp_fallback:
        resolved = config.get("SMTP_MAIL_FROM", "")
    return str(resolved)


# ---------------------------------------------------------------------------
# SMTP implementation
# ---------------------------------------------------------------------------


def _send_via_smtp(
    to_address: str,
    subject: str,
    html_body: str,
    text_body: str | None,
    images: dict[str, bytes] | None,
    config: dict[str, Any],
    cc: str = "",
    bcc: str = "",
    from_address: str | None = None,
) -> bool:
    """Send via Superset's existing SMTP infrastructure."""
    # Import here to avoid circular imports at module load time
    from superset.utils.core import send_email_smtp  # pylint: disable=import-outside-toplevel

    resolved_from = _resolve_from_address(config, from_address)

    send_email_smtp(
        to=to_address,
        subject=subject,
        html_content=html_body,
        config=config,
        files=None,
        data=None,
        images=images,
        dryrun=False,
        cc=cc,
        bcc=bcc,
        mime_subtype="mixed",
        from_address=resolved_from,
    )
    logger.info("Email sent via SMTP to %s", to_address)
    return True


# ---------------------------------------------------------------------------
# SendGrid implementation
# ---------------------------------------------------------------------------


def _send_via_sendgrid(
    to_address: str,
    subject: str,
    html_body: str,
    text_body: str | None,
    config: dict[str, Any],
    from_address: str | None = None,
) -> bool:
    """Send via SendGrid API. Requires sendgrid Python SDK."""
    del text_body
    try:
        import sendgrid  # type: ignore  # pylint: disable=import-outside-toplevel
        from sendgrid.helpers.mail import Mail  # type: ignore  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise RuntimeError(
            "sendgrid package is not installed. "
            "Run: pip install sendgrid"
        ) from exc

    api_key = config.get("EMAIL_VERIFY_SENDGRID_API_KEY", "")
    if not api_key:
        raise RuntimeError("EMAIL_VERIFY_SENDGRID_API_KEY is not configured.")

    resolved_from = _resolve_from_address(
        config, from_address, include_smtp_fallback=False
    )

    message = Mail(
        from_email=resolved_from,
        to_emails=to_address,
        subject=subject,
        html_content=html_body,
    )
    sg = sendgrid.SendGridAPIClient(api_key=api_key)
    response = sg.send(message)

    if response.status_code not in (200, 201, 202):
        raise RuntimeError(
            f"SendGrid returned status {response.status_code}: {response.body}"
        )

    logger.info("Email sent via SendGrid to %s", to_address)
    return True


# ---------------------------------------------------------------------------
# AWS SES implementation
# ---------------------------------------------------------------------------


def _send_via_ses(
    to_address: str,
    subject: str,
    html_body: str,
    text_body: str | None,
    config: dict[str, Any],
    from_address: str | None = None,
) -> bool:
    """Send via AWS SES. Requires boto3."""
    try:
        import boto3  # type: ignore  # pylint: disable=import-outside-toplevel
    except ImportError as exc:
        raise RuntimeError(
            "boto3 package is not installed. Run: pip install boto3"
        ) from exc

    resolved_from = _resolve_from_address(
        config, from_address, include_smtp_fallback=False
    )

    region = config.get("AWS_DEFAULT_REGION", "us-east-1")
    client = boto3.client("ses", region_name=region)

    body: dict[str, Any] = {
        "Html": {"Data": html_body, "Charset": "UTF-8"},
    }
    if text_body:
        body["Text"] = {"Data": text_body, "Charset": "UTF-8"}

    response = client.send_email(
        Source=resolved_from,
        Destination={"ToAddresses": [to_address]},
        Message={
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": body,
        },
    )

    logger.info(
        "Email sent via SES to %s (MessageId: %s)",
        to_address,
        response.get("MessageId"),
    )
    return True
