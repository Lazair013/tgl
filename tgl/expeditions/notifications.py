import logging

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


logger = logging.getLogger(__name__)


def user_group(user_id):
    return f"user_{user_id}"


def notify_expedition_event(expedition, event, payload):
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    message = {
        "type": "expedition.event",
        "event": event,
        "expedition_id": expedition.id,
        "payload": payload,
    }
    user_ids = set(
        expedition.memberships.values_list("user_id", flat=True)
    )
    user_ids.add(expedition.chief_id)
    for user_id in user_ids:
        try:
            async_to_sync(channel_layer.group_send)(
                user_group(user_id),
                message,
            )
        except Exception:
            logger.exception("Failed to send expedition event %s to user %s", event, user_id)
