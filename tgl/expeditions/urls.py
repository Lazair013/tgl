from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .views import ExpeditionViewSet, MeView, RegisterViewSet


router = DefaultRouter()
router.register("auth/register", RegisterViewSet, basename="register")
router.register("expeditions", ExpeditionViewSet, basename="expedition")

urlpatterns = [
    path("users/me/", MeView.as_view(), name="me"),
    path("", include(router.urls)),
    path("auth/token/", TokenObtainPairView.as_view(), name="token_obtain_pair"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="token_refresh"),
]
