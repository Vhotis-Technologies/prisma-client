"""Transactional mail is sent through Microsoft Graph as noreply@, reply-to support@."""
from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase, override_settings

from main.services.NotificationServices import NotificationService
from main.tests.helpers import make_address, make_service, make_user, make_valet, make_vehicle
from main.utils.graph_mail import send_mail, send_mail_with_attachments

GRAPH_SETTINGS = {
    "GRAPH_TENANT_ID": "test-tenant",
    "GRAPH_CLIENT_ID": "test-client-id",
    "GRAPH_CLIENT_SECRET": "test-client-secret",
    "GRAPH_USER": "support@prismavalet.com",
    "GRAPH_API_ENDPOINT": "https://graph.microsoft.com/v1.0",
    "GRAPH_FROM_EMAIL": "noreply@prismavalet.com",
    "GRAPH_FROM_NAME": "Prisma Car Care",
    "GRAPH_REPLY_TO": "support@prismavalet.com",
}

_SKIP_CONTACT_CHECK = {
    "base_email.html",
    "legal/document.html",
    "valet_eod_alert.html",
}
# Exact footer line from base_email.html. Body copy uses "Contact us at", not this.
_FOOTER_CONTACT = 'Contact us: <a href="mailto:support@prismavalet.com">'


def _graph_mocks():
    """Patch MSAL and requests so sendMail can be inspected without calling Graph."""
    app_patch = patch("main.utils.graph_mail.msal.ConfidentialClientApplication")
    post_patch = patch("main.utils.graph_mail.requests.post")
    return app_patch, post_patch


def _arm_graph(mock_app_cls, mock_post, status_code=202):
    app = mock_app_cls.return_value
    app.acquire_token_silent.return_value = None
    app.acquire_token_for_client.return_value = {"access_token": "test-token"}
    mock_post.return_value = MagicMock(status_code=status_code, text="")
    return app


@override_settings(**GRAPH_SETTINGS)
class GraphPayloadTests(SimpleTestCase):
    def test_send_mail_sets_from_reply_to_and_mailbox(self):
        app_patch, post_patch = _graph_mocks()
        with app_patch as mock_app_cls, post_patch as mock_post:
            _arm_graph(mock_app_cls, mock_post)
            sent = send_mail("Booking cancelled", "<p>Hello</p>", "customer@example.com")

        self.assertTrue(sent)
        self.assertEqual(mock_post.call_count, 1)
        url = mock_post.call_args.args[0]
        self.assertEqual(
            url,
            "https://graph.microsoft.com/v1.0/users/support@prismavalet.com/sendMail",
        )
        payload = mock_post.call_args.kwargs["json"]
        message = payload["message"]
        self.assertEqual(message["subject"], "Booking cancelled")
        self.assertEqual(message["body"], {"contentType": "HTML", "content": "<p>Hello</p>"})
        self.assertEqual(
            message["toRecipients"],
            [{"emailAddress": {"address": "customer@example.com"}}],
        )
        self.assertEqual(
            message["from"],
            {
                "emailAddress": {
                    "address": "noreply@prismavalet.com",
                    "name": "Prisma Car Care",
                }
            },
        )
        self.assertEqual(
            message["replyTo"],
            [{"emailAddress": {"address": "support@prismavalet.com"}}],
        )
        self.assertNotIn("noreply@prismavalet.com", url)
        headers = mock_post.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer test-token")

    def test_attachments_keep_from_and_reply_to(self):
        app_patch, post_patch = _graph_mocks()
        with app_patch as mock_app_cls, post_patch as mock_post:
            _arm_graph(mock_app_cls, mock_post)
            send_mail_with_attachments(
                "Export",
                "<p>File</p>",
                "customer@example.com",
                attachments=[{
                    "name": "export.txt",
                    "content_type": "text/plain",
                    "content_bytes": b"hello",
                }],
            )
        message = mock_post.call_args.kwargs["json"]["message"]
        self.assertEqual(message["from"]["emailAddress"]["address"], "noreply@prismavalet.com")
        self.assertEqual(message["replyTo"][0]["emailAddress"]["address"], "support@prismavalet.com")
        self.assertEqual(len(message["attachments"]), 1)
        self.assertEqual(message["attachments"][0]["name"], "export.txt")

    def test_blank_settings_use_noreply_and_support_defaults(self):
        app_patch, post_patch = _graph_mocks()
        with override_settings(
            GRAPH_FROM_EMAIL="",
            GRAPH_FROM_NAME="",
            GRAPH_REPLY_TO="",
            GRAPH_USER="support@prismavalet.com",
            GRAPH_TENANT_ID="test-tenant",
            GRAPH_CLIENT_ID="test-client-id",
            GRAPH_CLIENT_SECRET="test-client-secret",
        ):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GRAPH_FROM_EMAIL", None)
                os.environ.pop("GRAPH_FROM_NAME", None)
                os.environ.pop("GRAPH_REPLY_TO", None)
                with app_patch as mock_app_cls, post_patch as mock_post:
                    _arm_graph(mock_app_cls, mock_post)
                    send_mail("Hi", "<p>Hi</p>", "customer@example.com")
        message = mock_post.call_args.kwargs["json"]["message"]
        self.assertEqual(message["from"]["emailAddress"]["address"], "noreply@prismavalet.com")
        self.assertEqual(message["from"]["emailAddress"]["name"], "Prisma Car Care")
        self.assertEqual(
            message["replyTo"],
            [{"emailAddress": {"address": "support@prismavalet.com"}}],
        )

    def test_custom_from_and_reply_to_come_from_settings(self):
        app_patch, post_patch = _graph_mocks()
        with override_settings(
            GRAPH_FROM_EMAIL="alias@example.com",
            GRAPH_FROM_NAME="Alias Name",
            GRAPH_REPLY_TO="replies@example.com",
            GRAPH_USER="support@prismavalet.com",
        ):
            with app_patch as mock_app_cls, post_patch as mock_post:
                _arm_graph(mock_app_cls, mock_post)
                send_mail("Hi", "<p>Hi</p>", "customer@example.com")
        message = mock_post.call_args.kwargs["json"]["message"]
        self.assertEqual(message["from"]["emailAddress"]["address"], "alias@example.com")
        self.assertEqual(message["from"]["emailAddress"]["name"], "Alias Name")
        self.assertEqual(message["replyTo"][0]["emailAddress"]["address"], "replies@example.com")
        self.assertIn("/users/support@prismavalet.com/sendMail", mock_post.call_args.args[0])


class EmailTemplateContactTests(SimpleTestCase):
    def test_customer_templates_show_support_contact_once(self):
        root = Path(settings.BASE_DIR) / "main" / "templates"
        for path in sorted(root.rglob("*.html")):
            rel = path.relative_to(root).as_posix()
            if rel in _SKIP_CONTACT_CHECK:
                continue
            source = path.read_text()
            html = render_to_string(rel, {})
            self.assertIn(
                "mailto:support@prismavalet.com",
                html,
                f"{rel} should show a support@prismavalet.com contact link",
            )
            blanks_shared_footer = "{% block footer_contact %}{% endblock %}" in source
            if blanks_shared_footer:
                self.assertNotIn(
                    _FOOTER_CONTACT,
                    html,
                    f"{rel} already links support@ and should not repeat it in the footer",
                )
            elif "mailto:support@prismavalet.com" not in source:
                self.assertEqual(html.count(_FOOTER_CONTACT), 1, rel)
                self.assertEqual(html.count("mailto:support@prismavalet.com"), 1, rel)
            else:
                # Standalone page that already linked support@. Keep that link and
                # do not add another one.
                self.assertLessEqual(
                    html.count("mailto:support@prismavalet.com"),
                    source.count("mailto:support@prismavalet.com"),
                    rel,
                )

    def test_internal_valet_eod_alert_has_no_support_link(self):
        html = render_to_string(
            "valet_eod_alert.html",
            {"venue_name": "Depot", "on_date": "1 June", "references": ["APT1"]},
        )
        self.assertNotIn("support@prismavalet.com", html)
        self.assertNotIn("mailto:support@prismavalet.com", html)

    def test_tests_use_locmem_mail_backend(self):
        self.assertEqual(
            settings.EMAIL_BACKEND,
            "django.core.mail.backends.locmem.EmailBackend",
        )


@override_settings(**GRAPH_SETTINGS)
class CancelRescheduleGraphTests(TestCase):
    def setUp(self):
        self.user = make_user(
            email="customer@example.com",
            allow_push_notifications=False,
            allow_email_notifications=True,
        )
        self.service = make_service()
        self.valet = make_valet()
        self.vehicle = make_vehicle(self.user)
        self.address = make_address(self.user)
        from main.models import BookedAppointment

        self.booking = BookedAppointment.objects.create(
            user=self.user,
            vehicle=self.vehicle,
            service_type=self.service,
            valet_type=self.valet,
            address=self.address,
            booking_reference="APTCANCELGRAPH1",
            appointment_date="2030-06-15",
            start_time="10:00:00",
            duration=60,
            total_amount=Decimal("100.00"),
            status="confirmed",
        )

    def _assert_graph_customer_mail(self, mock_post, subject):
        self.assertEqual(mock_post.call_count, 1)
        url = mock_post.call_args.args[0]
        self.assertTrue(url.endswith("/users/support@prismavalet.com/sendMail"), url)
        message = mock_post.call_args.kwargs["json"]["message"]
        self.assertEqual(message["subject"], subject)
        self.assertEqual(
            message["toRecipients"],
            [{"emailAddress": {"address": "customer@example.com"}}],
        )
        self.assertEqual(message["from"]["emailAddress"]["address"], "noreply@prismavalet.com")
        self.assertEqual(message["from"]["emailAddress"]["name"], "Prisma Car Care")
        self.assertEqual(
            message["replyTo"],
            [{"emailAddress": {"address": "support@prismavalet.com"}}],
        )
        self.assertIn("mailto:support@prismavalet.com", message["body"]["content"])

    def test_cancel_sends_through_graph(self):
        app_patch, post_patch = _graph_mocks()
        with app_patch as mock_app_cls, post_patch as mock_post, patch(
            "django.core.mail.send_mail"
        ) as django_send:
            _arm_graph(mock_app_cls, mock_post)
            result = NotificationService().send_booking_cancelled(self.user, self.booking)

        self.assertEqual(result["errors"], [])
        self.assertTrue(result["email_notification"])
        django_send.assert_not_called()
        self._assert_graph_customer_mail(mock_post, "Booking Cancelled")

    def test_reschedule_sends_through_graph(self):
        app_patch, post_patch = _graph_mocks()
        with app_patch as mock_app_cls, post_patch as mock_post, patch(
            "django.core.mail.send_mail"
        ) as django_send:
            _arm_graph(mock_app_cls, mock_post)
            result = NotificationService().send_booking_rescheduled(self.user, self.booking)

        self.assertEqual(result["errors"], [])
        self.assertTrue(result["email_notification"])
        django_send.assert_not_called()
        self._assert_graph_customer_mail(mock_post, "Booking Rescheduled - Prisma Car Care")

    def test_missing_template_does_not_raise_or_send(self):
        app_patch, post_patch = _graph_mocks()
        with app_patch as mock_app_cls, post_patch as mock_post:
            _arm_graph(mock_app_cls, mock_post)
            sent = NotificationService()._send_email_notification(
                self.user,
                "Service Completed - Prisma Car Care",
                "service_completed.html",
                {"user": self.user},
            )
        self.assertFalse(sent)
        mock_post.assert_not_called()

    def test_unused_helpers_do_not_email(self):
        app_patch, post_patch = _graph_mocks()
        with app_patch as mock_app_cls, post_patch as mock_post:
            _arm_graph(mock_app_cls, mock_post)
            service = NotificationService()
            confirmed = service.send_booking_confirmation(self.user, self.booking)
            completed = service.send_service_completed(self.user, self.booking)
            self.user.allow_marketing_emails = True
            marketing = service.send_marketing_notification(
                [self.user],
                "Offer",
                "Hello",
            )
        self.assertEqual(confirmed["errors"], [])
        self.assertIsNone(confirmed["email_notification"])
        self.assertEqual(completed["errors"], [])
        self.assertEqual(marketing["errors"], [])
        mock_post.assert_not_called()
