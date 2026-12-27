"""Generic notification delivery framework (gap 3.3 primitives).

Channels are pluggable adapters registered with ``register_adapter``. The
``test`` adapter records delivery as sent without external I/O so tests and
local workflows can verify digest rendering and delivery history. The ``smtp``
adapter uses the configured ``MAIL_*`` settings when present.
"""
from __future__ import annotations

import os
import smtplib
from datetime import datetime
from email.message import EmailMessage
from typing import Any, Callable

from hms.extensions import db

ADAPTERS: dict[str, Callable[[Any], dict]] = {}
DEFAULT_MAX_ATTEMPTS = 3


class NotificationError(Exception):
    """A notification could not be queued or delivered."""


def _utcnow() -> datetime:
    return datetime.utcnow()


def _delivery_model():
    from hms.services.qf_models import get_model
    model = get_model('NotificationDeliveries') or get_model('NotificationDelivery')
    if model is None:
        raise NotificationError('Notification deliveries table is not available. Run migrations.')
    return model


def _json_safe(value: Any):
    from hms.utils import _json_safe as safe
    return safe(value)


def _validate_text(value: Any, label: str, required: bool = False) -> str:
    text = '' if value is None else str(value)
    if required and not text.strip():
        raise NotificationError(f'{label} is required.')
    if any(ch in text for ch in ('\r', '\n')) and label in ('Recipient', 'Subject'):
        raise NotificationError(f'{label} must be a single line.')
    return text.strip()


def register_adapter(name: str, func: Callable[[Any], dict]):
    name = str(name or '').strip()
    if not name:
        raise NotificationError('Notification adapter needs a name.')
    ADAPTERS[name] = func
    return func


def _test_adapter(delivery) -> dict:
    return {'ok': True, 'message_id': f'test-{delivery.id}',
            'recipient': delivery.recipient, 'subject': delivery.subject}


def _smtp_adapter(delivery) -> dict:
    from flask import current_app, has_app_context
    config = current_app.config if has_app_context() else {}
    server = config.get('MAIL_SERVER') or os.environ.get('MAIL_SERVER')
    if not server:
        raise NotificationError('MAIL_SERVER is not configured for smtp delivery.')
    port = int(config.get('MAIL_PORT') or os.environ.get('MAIL_PORT') or 25)
    username = config.get('MAIL_USERNAME') or os.environ.get('MAIL_USERNAME')
    password = config.get('MAIL_PASSWORD') or os.environ.get('MAIL_PASSWORD')
    use_tls = bool(config.get('MAIL_USE_TLS') or os.environ.get('MAIL_USE_TLS'))
    message = EmailMessage()
    message['Subject'] = delivery.subject or 'Qrokflow notification'
    message['From'] = (config.get('MAIL_DEFAULT_SENDER')
                       or os.environ.get('MAIL_DEFAULT_SENDER')
                       or username or 'no-reply@localhost')
    message['To'] = delivery.recipient
    message.set_content(delivery.body or '')
    if delivery.attachment_path and os.path.isfile(delivery.attachment_path):
        with open(delivery.attachment_path, 'rb') as handle:
            payload = handle.read()
        filename = delivery.attachment_filename or os.path.basename(delivery.attachment_path)
        message.add_attachment(
            payload, maintype=(delivery.attachment_content_type or 'application/octet-stream').split('/')[0],
            subtype=(delivery.attachment_content_type or 'application/octet-stream').partition('/')[2] or 'octet-stream',
            filename=filename)
    with smtplib.SMTP(server, port, timeout=15) as client:
        if use_tls:
            client.starttls()
        if username and password:
            client.login(username, password)
        client.send_message(message)
    return {'ok': True, 'message_id': message.get('Message-ID') or ''}


register_adapter('test', _test_adapter)
register_adapter('smtp', _smtp_adapter)


def configured_adapter() -> str:
    from flask import current_app, has_app_context
    if has_app_context():
        configured = current_app.config.get('NOTIFICATION_ADAPTER')
        if configured:
            return str(configured)
        if current_app.config.get('MAIL_SERVER'):
            return 'smtp'
    env = os.environ.get('NOTIFICATION_ADAPTER')
    if env:
        return env
    return 'smtp' if os.environ.get('MAIL_SERVER') else 'test'


def serialize_delivery(delivery) -> dict:
    return {
        'id': delivery.id,
        'channel': delivery.channel,
        'adapter': delivery.adapter,
        'recipient': delivery.recipient,
        'subject': delivery.subject,
        'status': delivery.status,
        'attempts': delivery.attempts,
        'error': delivery.error,
        'related_table': delivery.related_table,
        'related_id': delivery.related_id,
        'created_at': delivery.created_at.isoformat() if delivery.created_at else None,
        'sent_at': delivery.sent_at.isoformat() if delivery.sent_at else None,
    }


def dispatch_delivery(delivery):
    adapter_name = str(delivery.adapter or configured_adapter())
    adapter = ADAPTERS.get(adapter_name)
    delivery.attempts = int(delivery.attempts or 0) + 1
    if adapter is None:
        delivery.status = 'failed'
        delivery.error = f'Unknown notification adapter {adapter_name!r}.'
        db.session.commit()
        return delivery
    try:
        result = adapter(delivery) or {}
        delivery.status = 'sent'
        delivery.sent_at = _utcnow()
        delivery.error = None
        if delivery.payload is None:
            delivery.payload = {}
        delivery.payload = _json_safe({**(delivery.payload or {}),
                                       'adapter_result': result})
    except Exception as exc:
        delivery.status = 'failed'
        delivery.error = str(exc)[:2000]
        delivery.next_attempt_at = None
    db.session.commit()
    return delivery


def notify(recipient: str, subject: str, body: str = '', *,
           channel: str = 'email', adapter: str | None = None,
           payload: dict | None = None, attachment_filename: str | None = None,
           attachment_content_type: str | None = None,
           attachment_path: str | None = None,
           related_table: str | None = None, related_id: int | None = None,
           created_by: int | None = None,
           dispatch: bool = True):
    """Create a notification delivery entry and dispatch through the adapter."""
    recipient = _validate_text(recipient, 'Recipient', required=True)
    subject = _validate_text(subject, 'Subject', required=True)
    adapter_name = str(adapter or configured_adapter())
    Delivery = _delivery_model()
    delivery = Delivery(
        channel=channel or 'email', adapter=adapter_name,
        recipient=recipient, subject=subject, body=body or '',
        payload=_json_safe(payload or {}),
        attachment_filename=attachment_filename,
        attachment_content_type=attachment_content_type,
        attachment_path=attachment_path,
        status='queued', attempts=0,
        related_table=related_table, related_id=related_id,
        created_by=created_by, created_at=_utcnow())
    db.session.add(delivery)
    db.session.commit()
    if dispatch:
        dispatch_delivery(delivery)
    return delivery


def send_pending(limit: int = 50) -> list[Any]:
    Delivery = _delivery_model()
    now = _utcnow()
    rows = (Delivery.query
            .filter(Delivery.status.in_(['queued', 'failed']))
            .filter((Delivery.next_attempt_at.is_(None)) |
                    (Delivery.next_attempt_at <= now))
            .order_by(Delivery.id.asc())
            .limit(max(1, int(limit or 1))).all())
    delivered = []
    for delivery in rows:
        if int(delivery.attempts or 0) >= DEFAULT_MAX_ATTEMPTS:
            continue
        delivered.append(dispatch_delivery(delivery))
    return delivered
