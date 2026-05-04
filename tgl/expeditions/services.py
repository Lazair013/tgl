from django.db import transaction
from django.db.models import Count
from django.db.utils import IntegrityError
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import (
    ActiveExpeditionMember,
    Expedition,
    ExpeditionMember,
    ExpeditionMemberState,
    ExpeditionStatus,
    User,
    UserRole,
)
from .notifications import notify_expedition_event


def ensure_chief(user, expedition):
    if expedition.chief_id != user.id:
        raise PermissionDenied("Only the expedition chief can perform this action")


def create_expedition(user, attrs):
    if user.role != UserRole.CHIEF:
        raise PermissionDenied("Only chief users can create expeditions")
    expedition = Expedition(chief=user, **attrs)
    expedition.full_clean()
    expedition.save(skip_validation=True)
    return expedition


@transaction.atomic
def invite_member(user, expedition, member_id):
    expedition = Expedition.objects.select_for_update().get(id=expedition.id)
    ensure_chief(user, expedition)
    if expedition.status != ExpeditionStatus.DRAFT:
        raise ValidationError("Members can be invited only while expedition is draft")

    try:
        member = User.objects.select_for_update().get(id=member_id, role=UserRole.MEMBER)
    except User.DoesNotExist as exc:
        raise ValidationError("Invited user must exist and have member role") from exc

    if ExpeditionMember.objects.filter(expedition=expedition, user=member).exists():
        raise ValidationError("Member is already invited to this expedition")

    membership = ExpeditionMember(expedition=expedition, user=member)
    try:
        membership.full_clean()
        membership.save(skip_validation=True)
    except IntegrityError as exc:
        raise ValidationError("Member is already invited to this expedition") from exc

    transaction.on_commit(
        lambda: notify_expedition_event(expedition, "member_invited", {"member_id": member.id})
    )
    return membership


@transaction.atomic
def confirm_membership(user, expedition):
    expedition = Expedition.objects.select_for_update().get(id=expedition.id)
    if expedition.status != ExpeditionStatus.DRAFT:
        raise ValidationError("Participation can be confirmed only while expedition is draft")

    try:
        membership = ExpeditionMember.objects.select_for_update().get(expedition=expedition, user=user)
    except ExpeditionMember.DoesNotExist as exc:
        raise PermissionDenied("Only invited members can confirm participation") from exc

    if membership.state != ExpeditionMemberState.INVITED:
        raise ValidationError("Only invited memberships can be confirmed")

    membership.state = ExpeditionMemberState.CONFIRMED
    membership.confirmed_at = timezone.now()
    membership.full_clean()
    membership.save(skip_validation=True, update_fields=["state", "confirmed_at"])
    transaction.on_commit(
        lambda: notify_expedition_event(expedition, "member_confirmed", {"member_id": user.id})
    )
    return membership


@transaction.atomic
def set_status(user, expedition, status):
    expedition = Expedition.objects.select_for_update().get(id=expedition.id)
    ensure_chief(user, expedition)

    active_member_ids = []
    if status == ExpeditionStatus.READY:
        transition_to_ready(expedition)
    elif status == ExpeditionStatus.ACTIVE:
        active_member_ids = transition_to_active(expedition)
    elif status == ExpeditionStatus.FINISHED:
        transition_to_finished(expedition)
    else:
        raise ValidationError("Unsupported expedition status")

    expedition.status = status
    if status == ExpeditionStatus.FINISHED and expedition.end_at is None:
        expedition.end_at = timezone.now()
    expedition.full_clean()
    expedition.save(skip_validation=True, update_fields=["status", "end_at", "updated_at"])

    if status == ExpeditionStatus.ACTIVE:
        create_active_member_locks(expedition, active_member_ids)
    elif status == ExpeditionStatus.FINISHED:
        ActiveExpeditionMember.objects.filter(expedition=expedition).delete()

    transaction.on_commit(
        lambda: notify_expedition_event(expedition, "expedition_status", {"status": expedition.status})
    )
    return expedition


def transition_to_ready(expedition):
    if expedition.status != ExpeditionStatus.DRAFT:
        raise ValidationError("Only draft expeditions can become ready")


def transition_to_active(expedition):
    if expedition.status != ExpeditionStatus.READY:
        raise ValidationError("Only ready expeditions can become active")
    if expedition.start_at > timezone.now():
        raise ValidationError("Expedition cannot start before start_at")

    confirmed = ExpeditionMember.objects.filter(
        expedition=expedition,
        state=ExpeditionMemberState.CONFIRMED,
    )
    confirmed_user_ids = list(confirmed.values_list("user_id", flat=True))
    confirmed_count = len(confirmed_user_ids)

    if confirmed_count < 2:
        raise ValidationError("At least 2 confirmed members are required")
    if confirmed_count > expedition.capacity:
        raise ValidationError("Confirmed members count exceeds capacity")

    list(User.objects.select_for_update().filter(id__in=confirmed_user_ids).order_by("id"))
    list(
        ActiveExpeditionMember.objects.select_for_update()
        .filter(user_id__in=confirmed_user_ids)
        .order_by("user_id")
    )

    busy_members = Expedition.objects.filter(
        status=ExpeditionStatus.ACTIVE,
        memberships__user_id__in=confirmed_user_ids,
        memberships__state=ExpeditionMemberState.CONFIRMED,
    ).exclude(id=expedition.id).aggregate(total=Count("id", distinct=True))["total"]

    if busy_members:
        raise ValidationError("Confirmed member is already in another active expedition")
    if ActiveExpeditionMember.objects.filter(user_id__in=confirmed_user_ids).exists():
        raise ValidationError("Confirmed member is already in another active expedition")

    return confirmed_user_ids


def transition_to_finished(expedition):
    if expedition.status != ExpeditionStatus.ACTIVE:
        raise ValidationError("Only active expeditions can be finished")


def create_active_member_locks(expedition, user_ids):
    try:
        ActiveExpeditionMember.objects.bulk_create(
            [ActiveExpeditionMember(expedition=expedition, user_id=user_id) for user_id in user_ids]
        )
    except IntegrityError as exc:
        raise ValidationError("Confirmed member is already in another active expedition") from exc
