import asyncio

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken
from tgl.asgi import application

from .models import ActiveExpeditionMember, Expedition, ExpeditionMember, ExpeditionMemberState, ExpeditionStatus, User, UserRole
from .notifications import user_group


@override_settings(CHANNEL_LAYERS={"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}})
class ExpeditionApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.chief = User.objects.create_user(
            email="chief@example.com",
            name="Chief",
            role=UserRole.CHIEF,
            password="password123",
        )
        self.other_chief = User.objects.create_user(
            email="other-chief@example.com",
            name="Other Chief",
            role=UserRole.CHIEF,
            password="password123",
        )
        self.member_one = User.objects.create_user(
            email="member-one@example.com",
            name="Member One",
            role=UserRole.MEMBER,
            password="password123",
        )
        self.member_two = User.objects.create_user(
            email="member-two@example.com",
            name="Member Two",
            role=UserRole.MEMBER,
            password="password123",
        )
        self.member_three = User.objects.create_user(
            email="member-three@example.com",
            name="Member Three",
            role=UserRole.MEMBER,
            password="password123",
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def create_expedition(self, chief=None, capacity=3, start_at=None):
        return Expedition.objects.create(
            title="North route",
            description="Test expedition",
            start_at=start_at or timezone.now() - timezone.timedelta(hours=1),
            capacity=capacity,
            chief=chief or self.chief,
        )

    def invite(self, expedition, member):
        self.authenticate(self.chief)
        return self.client.post(
            f"/api/expeditions/{expedition.id}/invite/",
            {"user_id": member.id},
            format="json",
        )

    def confirm(self, expedition, member):
        self.authenticate(member)
        return self.client.post(f"/api/expeditions/{expedition.id}/confirm/", {}, format="json")

    def set_status(self, expedition, user, status):
        self.authenticate(user)
        return self.client.post(
            f"/api/expeditions/{expedition.id}/status/",
            {"status": status},
            format="json",
        )

    def test_member_cannot_create_expedition(self):
        self.authenticate(self.member_one)

        response = self.client.post(
            "/api/expeditions/",
            {
                "title": "Denied route",
                "description": "",
                "start_at": timezone.now().isoformat(),
                "capacity": 2,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)

    def test_chief_creates_draft_expedition(self):
        self.authenticate(self.chief)

        response = self.client.post(
            "/api/expeditions/",
            {
                "title": "New route",
                "description": "A route",
                "start_at": timezone.now().isoformat(),
                "capacity": 2,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], ExpeditionStatus.DRAFT)
        self.assertEqual(response.data["chief"]["id"], self.chief.id)

    def test_expedition_list_is_paginated(self):
        expedition = self.create_expedition()
        self.authenticate(self.chief)

        response = self.client.get("/api/expeditions/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("results", response.data)
        self.assertEqual(response.data["results"][0]["id"], expedition.id)

    def test_create_ignores_end_at_until_finished(self):
        self.authenticate(self.chief)

        response = self.client.post(
            "/api/expeditions/",
            {
                "title": "New route",
                "description": "A route",
                "start_at": timezone.now().isoformat(),
                "end_at": timezone.now().isoformat(),
                "capacity": 2,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.data["end_at"])
        self.assertIsNone(Expedition.objects.get(id=response.data["id"]).end_at)

    def test_register_token_and_me_endpoints(self):
        weak_response = self.client.post(
            "/api/auth/register/",
            {
                "email": "weak@example.com",
                "name": "Weak",
                "role": UserRole.MEMBER,
                "password": "password",
            },
            format="json",
        )
        register_response = self.client.post(
            "/api/auth/register/",
            {
                "email": "new-member@example.com",
                "name": "New Member",
                "role": UserRole.MEMBER,
                "password": "N3w-member-password-42!",
            },
            format="json",
        )
        token_response = self.client.post(
            "/api/auth/token/",
            {"email": "new-member@example.com", "password": "N3w-member-password-42!"},
            format="json",
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token_response.data['access']}")
        me_response = self.client.get("/api/users/me/")

        self.assertEqual(weak_response.status_code, 400)
        self.assertEqual(register_response.status_code, 201)
        self.assertIn("access", register_response.data)
        self.assertEqual(token_response.status_code, 200)
        self.assertEqual(me_response.status_code, 200)
        self.assertEqual(me_response.data["email"], "new-member@example.com")

    @override_settings(CHIEF_REGISTRATION_CODE="chief-code")
    def test_chief_registration_requires_valid_code(self):
        denied_response = self.client.post(
            "/api/auth/register/",
            {
                "email": "public-chief@example.com",
                "name": "Public Chief",
                "role": UserRole.CHIEF,
                "password": "Publ1c-chief-password-42!",
            },
            format="json",
        )
        allowed_response = self.client.post(
            "/api/auth/register/",
            {
                "email": "coded-chief@example.com",
                "name": "Coded Chief",
                "role": UserRole.CHIEF,
                "chief_code": "chief-code",
                "password": "C0ded-chief-password-42!",
            },
            format="json",
        )

        self.assertEqual(denied_response.status_code, 400)
        self.assertEqual(allowed_response.status_code, 201)
        self.assertEqual(allowed_response.data["user"]["role"], UserRole.CHIEF)

    def test_invite_confirm_and_duplicate_rules(self):
        expedition = self.create_expedition()

        invite_response = self.invite(expedition, self.member_one)
        duplicate_response = self.invite(expedition, self.member_one)
        outsider_confirm_response = self.confirm(expedition, self.member_two)
        confirm_response = self.confirm(expedition, self.member_one)
        second_confirm_response = self.confirm(expedition, self.member_one)

        self.assertEqual(invite_response.status_code, 201)
        self.assertEqual(duplicate_response.status_code, 400)
        self.assertEqual(outsider_confirm_response.status_code, 404)
        self.assertEqual(confirm_response.status_code, 200)
        self.assertEqual(confirm_response.data["state"], ExpeditionMemberState.CONFIRMED)
        self.assertEqual(second_confirm_response.status_code, 400)

    def test_invite_sends_event_to_invited_member_group(self):
        channel_layer = get_channel_layer()
        channel_name = async_to_sync(channel_layer.new_channel)()
        async_to_sync(channel_layer.group_add)(user_group(self.member_one.id), channel_name)
        expedition = self.create_expedition()

        with self.captureOnCommitCallbacks(execute=True):
            response = self.invite(expedition, self.member_one)
        message = async_to_sync(channel_layer.receive)(channel_name)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(message["event"], "member_invited")
        self.assertEqual(message["expedition_id"], expedition.id)
        self.assertEqual(message["payload"]["member_id"], self.member_one.id)

    def test_invite_rejects_chief_user(self):
        expedition = self.create_expedition()

        response = self.invite(expedition, self.other_chief)

        self.assertEqual(response.status_code, 400)

    def test_member_cannot_confirm_after_draft(self):
        expedition = self.create_expedition()
        self.invite(expedition, self.member_one)
        ready_response = self.set_status(expedition, self.chief, ExpeditionStatus.READY)
        confirm_response = self.confirm(expedition, self.member_one)

        self.assertEqual(ready_response.status_code, 200)
        self.assertEqual(confirm_response.status_code, 400)

    def test_only_chief_can_invite_and_change_status(self):
        expedition = self.create_expedition()

        self.authenticate(self.member_one)
        invite_response = self.client.post(
            f"/api/expeditions/{expedition.id}/invite/",
            {"user_id": self.member_two.id},
            format="json",
        )
        status_response = self.set_status(expedition, self.member_one, ExpeditionStatus.READY)

        self.assertEqual(invite_response.status_code, 404)
        self.assertEqual(status_response.status_code, 404)

    def test_status_lifecycle(self):
        expedition = self.create_expedition(capacity=2)
        self.invite(expedition, self.member_one)
        self.invite(expedition, self.member_two)
        self.confirm(expedition, self.member_one)
        self.confirm(expedition, self.member_two)

        ready_response = self.set_status(expedition, self.chief, ExpeditionStatus.READY)
        active_response = self.set_status(expedition, self.chief, ExpeditionStatus.ACTIVE)
        finished_response = self.set_status(expedition, self.chief, ExpeditionStatus.FINISHED)
        restart_response = self.set_status(expedition, self.chief, ExpeditionStatus.ACTIVE)

        self.assertEqual(ready_response.status_code, 200)
        self.assertEqual(active_response.status_code, 200)
        self.assertEqual(finished_response.status_code, 200)
        self.assertEqual(finished_response.data["status"], ExpeditionStatus.FINISHED)
        self.assertIsNotNone(finished_response.data["end_at"])
        self.assertEqual(restart_response.status_code, 400)
        self.assertFalse(ActiveExpeditionMember.objects.filter(expedition=expedition).exists())

    def test_active_requires_start_time_minimum_members_and_capacity(self):
        future_expedition = self.create_expedition(start_at=timezone.now() + timezone.timedelta(days=1))
        self.invite(future_expedition, self.member_one)
        self.invite(future_expedition, self.member_two)
        self.confirm(future_expedition, self.member_one)
        self.confirm(future_expedition, self.member_two)
        self.set_status(future_expedition, self.chief, ExpeditionStatus.READY)

        min_members_expedition = self.create_expedition()
        self.invite(min_members_expedition, self.member_three)
        self.confirm(min_members_expedition, self.member_three)
        self.set_status(min_members_expedition, self.chief, ExpeditionStatus.READY)

        capacity_expedition = self.create_expedition(capacity=1)
        self.invite(capacity_expedition, self.member_one)
        self.invite(capacity_expedition, self.member_two)
        self.confirm(capacity_expedition, self.member_one)
        self.confirm(capacity_expedition, self.member_two)
        self.set_status(capacity_expedition, self.chief, ExpeditionStatus.READY)

        self.assertEqual(self.set_status(future_expedition, self.chief, ExpeditionStatus.ACTIVE).status_code, 400)
        self.assertEqual(self.set_status(min_members_expedition, self.chief, ExpeditionStatus.ACTIVE).status_code, 400)
        self.assertEqual(self.set_status(capacity_expedition, self.chief, ExpeditionStatus.ACTIVE).status_code, 400)

    def test_active_rejects_member_busy_in_another_active_expedition(self):
        first = self.create_expedition()
        self.invite(first, self.member_one)
        self.invite(first, self.member_two)
        self.confirm(first, self.member_one)
        self.confirm(first, self.member_two)
        self.set_status(first, self.chief, ExpeditionStatus.READY)
        self.set_status(first, self.chief, ExpeditionStatus.ACTIVE)

        second = self.create_expedition(chief=self.other_chief)
        ExpeditionMember.objects.create(
            expedition=second,
            user=self.member_one,
            state=ExpeditionMemberState.CONFIRMED,
            confirmed_at=timezone.now(),
        )
        ExpeditionMember.objects.create(
            expedition=second,
            user=self.member_three,
            state=ExpeditionMemberState.CONFIRMED,
            confirmed_at=timezone.now(),
        )
        ready_response = self.set_status(second, self.other_chief, ExpeditionStatus.READY)
        active_response = self.set_status(second, self.other_chief, ExpeditionStatus.ACTIVE)

        self.assertEqual(ready_response.status_code, 200)
        self.assertEqual(active_response.status_code, 400)

    def test_active_creates_unique_member_locks(self):
        expedition = self.create_expedition(capacity=2)
        self.invite(expedition, self.member_one)
        self.invite(expedition, self.member_two)
        self.confirm(expedition, self.member_one)
        self.confirm(expedition, self.member_two)

        self.set_status(expedition, self.chief, ExpeditionStatus.READY)
        response = self.set_status(expedition, self.chief, ExpeditionStatus.ACTIVE)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(ActiveExpeditionMember.objects.filter(expedition=expedition).values_list("user_id", flat=True)),
            {self.member_one.id, self.member_two.id},
        )

    def test_model_rejects_illegal_status_and_timestamp_states(self):
        with self.assertRaises(DjangoValidationError):
            Expedition(
                title="Bad",
                start_at=timezone.now(),
                capacity=2,
                chief=self.chief,
                status=ExpeditionStatus.READY,
            ).save()

        expedition = self.create_expedition()
        expedition.status = ExpeditionStatus.ACTIVE
        with self.assertRaises(DjangoValidationError):
            expedition.save()

        with self.assertRaises(DjangoValidationError):
            ExpeditionMember(
                expedition=expedition,
                user=self.member_one,
                state=ExpeditionMemberState.CONFIRMED,
            ).save()

    def test_websocket_rejects_missing_and_invalid_token(self):
        missing = WebsocketCommunicator(application, "/ws/expeditions/")
        missing_connected, _ = async_to_sync(missing.connect)()
        invalid = WebsocketCommunicator(application, "/ws/expeditions/?token=invalid")
        invalid_connected, _ = async_to_sync(invalid.connect)()

        self.assertFalse(missing_connected)
        self.assertFalse(invalid_connected)

    def test_websocket_delivers_channel_layer_event(self):
        async def run_scenario():
            communicator = WebsocketCommunicator(
                application,
                f"/ws/expeditions/?token={AccessToken.for_user(self.chief)}",
            )
            connected, _ = await communicator.connect()
            self.assertTrue(connected)
            await get_channel_layer().group_send(
                user_group(self.chief.id),
                {
                    "type": "expedition.event",
                    "event": "expedition_status",
                    "expedition_id": 123,
                    "payload": {"status": ExpeditionStatus.READY},
                },
            )
            event = await communicator.receive_json_from()
            await communicator.disconnect()
            return event

        event = async_to_sync(run_scenario)()

        self.assertEqual(event["event"], "expedition_status")
        self.assertEqual(event["expedition_id"], 123)
        self.assertEqual(event["payload"]["status"], ExpeditionStatus.READY)

    def test_websocket_sends_events_only_to_related_users(self):
        channel_layer = get_channel_layer()
        expedition = self.create_expedition()
        chief_channel = async_to_sync(channel_layer.new_channel)()
        invited_channel = async_to_sync(channel_layer.new_channel)()
        unrelated_channel = async_to_sync(channel_layer.new_channel)()
        async_to_sync(channel_layer.group_add)(user_group(self.chief.id), chief_channel)
        async_to_sync(channel_layer.group_add)(user_group(self.member_one.id), invited_channel)
        async_to_sync(channel_layer.group_add)(user_group(self.member_two.id), unrelated_channel)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.invite(expedition, self.member_one)

        chief_event = async_to_sync(channel_layer.receive)(chief_channel)
        invited_event = async_to_sync(channel_layer.receive)(invited_channel)
        with self.assertRaises(asyncio.TimeoutError):
            async_to_sync(asyncio.wait_for)(channel_layer.receive(unrelated_channel), timeout=0.1)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(chief_event["event"], "member_invited")
        self.assertEqual(invited_event["event"], "member_invited")
        self.assertEqual(chief_event["expedition_id"], expedition.id)
        self.assertEqual(invited_event["expedition_id"], expedition.id)
