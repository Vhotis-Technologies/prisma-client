"""
Microsoft Graph API client for sending email.

Uses MSAL client-credentials flow; ``get_access_token`` and ``send_mail`` call Graph.
The app posts to ``/users/{GRAPH_USER}/sendMail``. ``GRAPH_USER`` is the real mailbox
(``support@prismavalet.com``). ``noreply@prismavalet.com`` is an alias of that mailbox,
and the tenant has send-from-alias enabled, so the message ``from`` address can be the
alias while the mailbox path stays ``GRAPH_USER``.

Requires ``GRAPH_CLIENT_ID``, ``GRAPH_CLIENT_SECRET``, ``GRAPH_TENANT_ID``, ``GRAPH_USER``.
``GRAPH_FROM_EMAIL``, ``GRAPH_FROM_NAME``, and ``GRAPH_REPLY_TO`` are optional and fall
back to noreply@ / Prisma Car Care / support@.
"""
import base64
import os
import requests
import msal

_DEFAULT_ENDPOINT = "https://graph.microsoft.com/v1.0"
_DEFAULT_FROM_EMAIL = "noreply@prismavalet.com"
_DEFAULT_FROM_NAME = "Prisma Car Care"
_DEFAULT_REPLY_TO = "support@prismavalet.com"


def _configured(name, default=None):
    """
    Read a mail setting from Django settings, then the environment, then ``default``.

    Blank strings are treated as unset so an empty env var does not hide the default.
    """
    try:
        from django.conf import settings

        if settings.configured:
            value = getattr(settings, name, None)
            if value not in (None, ""):
                return value
    except Exception:
        pass
    env_value = os.getenv(name)
    if env_value not in (None, ""):
        return env_value
    return default


def get_access_token():
    """
    Acquire a Microsoft Graph access token via MSAL (silent cache or client credentials).

    Returns:
        str: Bearer token for Graph API requests.

    Raises:
        Exception: When token acquisition fails (includes MSAL error description).
    """
    tenant_id = _configured("GRAPH_TENANT_ID")
    client_id = _configured("GRAPH_CLIENT_ID")
    client_secret = _configured("GRAPH_CLIENT_SECRET")
    authority = f"https://login.microsoftonline.com/{tenant_id}"
    app = msal.ConfidentialClientApplication(
        client_id, authority=authority, client_credential=client_secret
    )

    # Prefer cached token from a prior acquisition in-process.
    result = app.acquire_token_silent(
        ["https://graph.microsoft.com/.default"], account=None
    )

    if not result:
        result = app.acquire_token_for_client(
            scopes=["https://graph.microsoft.com/.default"]
        )

    if "access_token" in result:
        return result["access_token"]
    else:
        raise Exception(
            f"Failed to acquire access token: {result.get('error')}, {result.get('error_description')}"
        )


def send_mail(subject, body_html, recipient):
    """
    Send an HTML email as the configured Graph mailbox user.

    The visible From address is ``GRAPH_FROM_EMAIL`` (default noreply@prismavalet.com)
    with display name ``GRAPH_FROM_NAME``. Reply-To is ``GRAPH_REPLY_TO``
    (default support@prismavalet.com). The Graph mailbox path stays ``GRAPH_USER``.

    Args:
        subject: Email subject line.
        body_html: HTML body content.
        recipient: To-address string.

    Returns:
        bool: True when Graph returns HTTP 202 Accepted.

    Raises:
        Exception: On non-202 Graph API responses (includes response body).
    """
    return send_mail_with_attachments(subject, body_html, recipient)


def send_mail_with_attachments(subject, body_html, recipient, attachments=None):
    """
    Send HTML email with optional file attachments via Microsoft Graph.

    Args:
        subject: Email subject line.
        body_html: HTML body content.
        recipient: To-address string.
        attachments: Optional list of dicts with keys ``name``, ``content_type``,
            ``content_bytes`` (raw bytes).

    Returns:
        bool: True when Graph returns HTTP 202 Accepted.

    Raises:
        Exception: On non-202 Graph API responses (includes response body).
    """
    access_token = get_access_token()
    headers = {"Authorization": f"Bearer {access_token}"}
    from_email = _configured("GRAPH_FROM_EMAIL", _DEFAULT_FROM_EMAIL)
    from_name = _configured("GRAPH_FROM_NAME", _DEFAULT_FROM_NAME)
    reply_to = _configured("GRAPH_REPLY_TO", _DEFAULT_REPLY_TO)
    mailbox = _configured("GRAPH_USER")
    endpoint = _configured("GRAPH_API_ENDPOINT", _DEFAULT_ENDPOINT)
    message = {
        "subject": subject,
        "body": {"contentType": "HTML", "content": body_html},
        "toRecipients": [{"emailAddress": {"address": recipient}}],
        "from": {
            "emailAddress": {
                "address": from_email,
                "name": from_name,
            }
        },
        "replyTo": [{"emailAddress": {"address": reply_to}}],
    }
    if attachments:
        message["attachments"] = [
            {
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": item["name"],
                "contentType": item.get("content_type", "application/octet-stream"),
                "contentBytes": base64.b64encode(item["content_bytes"]).decode("ascii"),
            }
            for item in attachments
        ]
    email_msg = {"message": message}

    response = requests.post(
        f"{endpoint}/users/{mailbox}/sendMail",
        headers=headers,
        json=email_msg,
    )

    if response.status_code == 202:
        return True
    else:
        raise Exception(f"Graph API error {response.status_code}: {response.text}")
