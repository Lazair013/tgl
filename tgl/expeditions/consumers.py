from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .notifications import user_group


class ExpeditionConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope["user"]
        if not user.is_authenticated:
            await self.close(code=4401)
            return
        self.group_name = user_group(user.id)
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, "group_name"):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def expedition_event(self, event):
        await self.send_json(
            {
                "event": event["event"],
                "expedition_id": event["expedition_id"],
                "payload": event["payload"],
            }
        )
