from django.db.models import Q
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Expedition
from .serializers import (
    ExpeditionMemberSerializer,
    ExpeditionSerializer,
    InviteSerializer,
    RegisterSerializer,
    StatusSerializer,
    UserSerializer,
)
from .services import confirm_membership, invite_member, set_status


class RegisterViewSet(mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        refresh = RefreshToken.for_user(user)
        data = {
            "user": UserSerializer(user).data,
            "refresh": str(refresh),
            "access": str(refresh.access_token),
        }
        return Response(data, status=status.HTTP_201_CREATED)


class MeView(generics.RetrieveAPIView):
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user


class ExpeditionViewSet(viewsets.ModelViewSet):
    serializer_class = ExpeditionSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        user = self.request.user
        return (
            Expedition.objects.select_related("chief")
            .prefetch_related("memberships__user")
            .filter(Q(chief=user) | Q(memberships__user=user))
            .distinct()
            .order_by("-created_at")
        )

    @action(detail=True, methods=["post"], url_path="invite")
    def invite(self, request, pk=None):
        expedition = self.get_object()
        serializer = InviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = invite_member(request.user, expedition, serializer.validated_data["user_id"])
        return Response(ExpeditionMemberSerializer(membership).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="confirm")
    def confirm(self, request, pk=None):
        expedition = self.get_object()
        membership = confirm_membership(request.user, expedition)
        return Response(ExpeditionMemberSerializer(membership).data)

    @action(detail=True, methods=["post"], url_path="status")
    def change_status(self, request, pk=None):
        expedition = self.get_object()
        serializer = StatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        expedition = set_status(request.user, expedition, serializer.validated_data["status"])
        return Response(ExpeditionSerializer(expedition, context={"request": request}).data)
