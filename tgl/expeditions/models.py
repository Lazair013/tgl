from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class UserRole(models.TextChoices):
    CHIEF = "chief", "Chief"
    MEMBER = "member", "Member"


class ExpeditionStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    READY = "ready", "Ready"
    ACTIVE = "active", "Active"
    FINISHED = "finished", "Finished"


class ExpeditionMemberState(models.TextChoices):
    INVITED = "invited", "Invited"
    CONFIRMED = "confirmed", "Confirmed"


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email is required")
        user = self.model(email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("role", UserRole.CHIEF)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True")

        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=255)
    role = models.CharField(max_length=16, choices=UserRole.choices)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["name", "role"]

    def clean(self):
        super().clean()
        self.email = BaseUserManager.normalize_email(self.email)

    def save(self, *args, **kwargs):
        if not kwargs.pop("skip_validation", False):
            self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.email


class Expedition(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=ExpeditionStatus.choices, default=ExpeditionStatus.DRAFT)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField(null=True, blank=True)
    capacity = models.PositiveIntegerField()
    chief = models.ForeignKey(User, on_delete=models.CASCADE, related_name="owned_expeditions")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(capacity__gte=1), name="expedition_capacity_positive"),
            models.CheckConstraint(
                condition=(
                    models.Q(status=ExpeditionStatus.FINISHED, end_at__isnull=False)
                    | (~models.Q(status=ExpeditionStatus.FINISHED) & models.Q(end_at__isnull=True))
                ),
                name="expedition_end_at_matches_status",
            ),
        ]

    def clean(self):
        if self.chief_id and self.chief.role != UserRole.CHIEF:
            raise ValidationError({"chief": "Only chief users can own expeditions"})
        if self.capacity < 1:
            raise ValidationError({"capacity": "Capacity must be positive"})
        if self._state.adding and self.status != ExpeditionStatus.DRAFT:
            raise ValidationError({"status": "New expeditions must start as draft"})
        if self.status == ExpeditionStatus.FINISHED and self.end_at is None:
            raise ValidationError({"end_at": "Finished expeditions must have end_at"})
        if self.status != ExpeditionStatus.FINISHED and self.end_at is not None:
            raise ValidationError({"end_at": "Only finished expeditions can have end_at"})
        self._validate_status_transition()

    def _validate_status_transition(self):
        if self._state.adding or not self.pk:
            return
        old_status = Expedition.objects.filter(pk=self.pk).values_list("status", flat=True).first()
        if old_status in (None, self.status):
            return
        allowed = {
            ExpeditionStatus.DRAFT: {ExpeditionStatus.READY},
            ExpeditionStatus.READY: {ExpeditionStatus.ACTIVE},
            ExpeditionStatus.ACTIVE: {ExpeditionStatus.FINISHED},
            ExpeditionStatus.FINISHED: set(),
        }
        if self.status not in allowed.get(old_status, set()):
            raise ValidationError({"status": f"Transition {old_status} -> {self.status} is not allowed"})

    def save(self, *args, **kwargs):
        if not kwargs.pop("skip_validation", False):
            self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class ExpeditionMember(models.Model):
    expedition = models.ForeignKey(Expedition, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="expedition_memberships")
    state = models.CharField(max_length=16, choices=ExpeditionMemberState.choices, default=ExpeditionMemberState.INVITED)
    invited_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["expedition", "user"], name="unique_expedition_member"),
            models.CheckConstraint(
                condition=(
                    models.Q(state=ExpeditionMemberState.CONFIRMED, confirmed_at__isnull=False)
                    | (models.Q(state=ExpeditionMemberState.INVITED) & models.Q(confirmed_at__isnull=True))
                ),
                name="membership_confirmed_at_matches_state",
            ),
        ]

    def clean(self):
        if self.user_id and self.user.role != UserRole.MEMBER:
            raise ValidationError({"user": "Only member users can be invited"})
        if self.state == ExpeditionMemberState.CONFIRMED and self.confirmed_at is None:
            raise ValidationError({"confirmed_at": "Confirmed memberships must have confirmed_at"})
        if self.state == ExpeditionMemberState.INVITED and self.confirmed_at is not None:
            raise ValidationError({"confirmed_at": "Invited memberships cannot have confirmed_at"})

    def save(self, *args, **kwargs):
        if not kwargs.pop("skip_validation", False):
            self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.expedition_id}:{self.user_id}:{self.state}"


class ActiveExpeditionMember(models.Model):
    expedition = models.ForeignKey(Expedition, on_delete=models.CASCADE, related_name="active_member_locks")
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="active_expedition_lock")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["expedition"], name="active_member_expedition_idx"),
        ]

    def clean(self):
        if self.user_id and self.user.role != UserRole.MEMBER:
            raise ValidationError({"user": "Only member users can be active expedition members"})

    def save(self, *args, **kwargs):
        if not kwargs.pop("skip_validation", False):
            self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.expedition_id}:{self.user_id}"
