"""
Celery task for Expo push notifications to mobile clients.

``send_push_notification`` loads the user, respects opt-out and token presence,
normalizes payload values to strings (Expo requirement), and publishes via
``exponent_server_sdk``.
"""
import logging

from celery import shared_task
from exponent_server_sdk import PushClient, PushMessage

from main.tasks.celery_helpers import fail_and_retry

logger = logging.getLogger(__name__)


def _normalize_push_data(type_or_data, title, message):
    """
    Build Expo-compatible push ``data`` dict with string values only.

    Args:
        type_or_data: Either a notification type string or a dict of custom fields.
        title: Push title (also copied into data when missing).
        message: Push body (also copied into data when missing).

    Returns:
        dict: String-keyed payload for ``PushMessage.data``.
    """
    if isinstance(type_or_data, dict):
        data = {str(k): "" if v is None else str(v) for k, v in type_or_data.items()}
    else:
        data = {"type": str(type_or_data)}
    data.setdefault("title", str(title))
    data.setdefault("body", str(message))
    return data


def _clear_invalid_token(user, response) -> None:
    """Clear ``notification_token`` when Expo reports the device is gone."""
    try:
        errors = []
        data = getattr(response, "data", None)
        if isinstance(data, dict):
            details = data.get("details") or data.get("error")
            if details:
                errors.append(str(details))
        text = " ".join(errors).lower()
        if "devicenotregistered" in text or "not registered" in text:
            user.notification_token = None
            user.save(update_fields=["notification_token"])
            logger.info("push_token_cleared user_id=%s reason=DeviceNotRegistered", user.id)
    except Exception:
        logger.exception("push_token_clear_failed user_id=%s", getattr(user, "id", None))


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_push_notification(self, user_id, title, message, type):
    """
    Send a single Expo push notification to one user asynchronously.

    Args:
        user_id: Primary key of ``User``.
        title: Notification title shown on device.
        message: Notification body text.
        type: Either a type string or dict merged into push data.

    Returns:
        str: Human-readable success or skip reason (Celery result).
    """
    try:
        from main.models import User
        user = User.objects.get(id=user_id)

        if not user.notification_token:
            return f"Push notification not sent: User {user_id} has no notification token"

        if not user.allow_push_notifications:
            return f"Push notification not sent: User {user_id} has disabled push notifications"

        push_data = _normalize_push_data(type, title, message)
        push_client = PushClient()
        response = push_client.publish(
            PushMessage(
                to=user.notification_token,
                title=title,
                body=message,
                data=push_data,
            )
        )

        # Validate ticket when the SDK exposes validate_response.
        if response is not None:
            validate = getattr(response, "validate_response", None)
            if callable(validate):
                try:
                    validate()
                except Exception as exc:
                    _clear_invalid_token(user, response)
                    raise

        if response and hasattr(response, "data") and response.data:
            return f"Push notification sent successfully to user {user_id}"
        logger.warning("push_invalid_response user_id=%s", user_id)
        return f"Push notification failed for user {user_id}: Invalid response"

    except Exception as exc:
        from main.models import User

        # DeviceNotRegistered is final — clear token, do not retry forever.
        msg = str(exc).lower()
        if "devicenotregistered" in msg or "notregistered" in msg:
            try:
                u = User.objects.filter(id=user_id).first()
                if u and u.notification_token:
                    u.notification_token = None
                    u.save(update_fields=["notification_token"])
            except Exception:
                logger.exception("push_token_clear_failed user_id=%s", user_id)
            logger.warning("push_failed_final user_id=%s reason=DeviceNotRegistered", user_id)
            return f"Push notification not sent: device not registered for user {user_id}"

        fail_and_retry(self, exc, task_name="send_push_notification", user_id=user_id)
