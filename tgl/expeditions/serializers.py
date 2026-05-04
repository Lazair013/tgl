from django.contrib.auth.password_validation import validate_password
from django.conf import settings
from rest_framework import serializers

from .models import Expedition, ExpeditionMember, ExpeditionStatus, User, UserRole
from .services import create_expedition


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "name", "role", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    chief_code = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = User
        fields = ["id", "email", "name", "role", "password", "chief_code"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        chief_code = attrs.pop("chief_code", "")
        if attrs.get("role") == UserRole.CHIEF and (
            not settings.CHIEF_REGISTRATION_CODE or chief_code != settings.CHIEF_REGISTRATION_CODE
        ):
            raise serializers.ValidationError({"role": "Chief registration requires a valid chief_code"})
        return attrs

    def validate_password(self, value):
        validate_password(value)
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(password=password, **validated_data)


class ExpeditionMemberSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)

    class Meta:
        model = ExpeditionMember
        fields = ["id", "user", "state", "invited_at", "confirmed_at"]
        read_only_fields = fields


class ExpeditionSerializer(serializers.ModelSerializer):
    chief = UserSerializer(read_only=True)
    members = ExpeditionMemberSerializer(source="memberships", many=True, read_only=True)

    class Meta:
        model = Expedition
        fields = [
            "id",
            "title",
            "description",
            "status",
            "start_at",
            "end_at",
            "capacity",
            "chief",
            "members",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "status", "end_at", "chief", "members", "created_at", "updated_at"]

    def create(self, validated_data):
        return create_expedition(self.context["request"].user, validated_data)


class InviteSerializer(serializers.Serializer):
    user_id = serializers.IntegerField(min_value=1)


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[
            (ExpeditionStatus.READY, ExpeditionStatus.READY.label),
            (ExpeditionStatus.ACTIVE, ExpeditionStatus.ACTIVE.label),
            (ExpeditionStatus.FINISHED, ExpeditionStatus.FINISHED.label),
        ]
    )
