from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import Expedition, ExpeditionMember, User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Profile", {"fields": ("name", "role")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "name", "role", "password1", "password2")}),
    )
    list_display = ("email", "name", "role", "is_staff")
    list_filter = ("role", "is_staff", "is_superuser", "is_active")
    search_fields = ("email", "name")
    ordering = ("email",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(Expedition)
class ExpeditionAdmin(admin.ModelAdmin):
    list_display = ("title", "status", "chief", "start_at", "capacity")
    list_filter = ("status",)
    search_fields = ("title", "chief__email")
    readonly_fields = ("status", "end_at", "created_at", "updated_at")


@admin.register(ExpeditionMember)
class ExpeditionMemberAdmin(admin.ModelAdmin):
    list_display = ("expedition", "user", "state", "invited_at", "confirmed_at")
    list_filter = ("state",)
    search_fields = ("expedition__title", "user__email")
    readonly_fields = ("state", "invited_at", "confirmed_at")
