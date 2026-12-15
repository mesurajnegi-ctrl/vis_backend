"""Shared identity and verification models for user roles."""

from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin


class UserManager(BaseUserManager):

    def create_user(self, name, email, phone, password):
        if not email:
            raise ValueError("Email is required")

        if not phone:
            raise ValueError("Phone is required")

        email = self.normalize_email(email)

        user = self.model(
            name=name,
            email=email,
            phone=phone,
        )

        user.set_password(password)
        user.save(using=self._db)

        return user

    def create_superuser(self, name, email, phone, password):
        user = self.create_user(name, email, phone, password)

        user.is_staff = True
        user.is_superuser = True
        user.role = "admin"
        user.save(using=self._db)

        return user


class User(AbstractBaseUser, PermissionsMixin):

    id = models.AutoField(primary_key=True)

    name = models.CharField(max_length=100, blank=True, null=True)  # ✅ added

    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=10, unique=True)

    role = models.CharField(
        max_length=10,
        choices=[("user", "User"), ("owner", "Owner"), ("admin", "Admin")],
        default="user"
    )

    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    suspension_reason = models.CharField(max_length=500, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    name_changed_at = models.DateTimeField(null=True, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["phone"]

    objects = UserManager()

    def __str__(self):
        return self.email


class KYC(models.Model):
    """Owner identity verification record."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("verified", "Verified"),
        ("failed", "Failed"),
    ]
    user = models.OneToOneField(
        "users.User",
        related_name="owner_kyc",
        on_delete=models.CASCADE,
    )
    aadhaar_file = models.URLField(blank=True, null=True)
    pan_file = models.URLField(blank=True, null=True)
    selfie_file = models.URLField(blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
    )
    rejection_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "users_owner_kyc"

    def __str__(self):
        return f"Owner KYC for {self.user.email} ({self.status})"


class UserKYC(models.Model):
    """Renter identity verification record."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("verified", "Verified"),
        ("failed", "Failed"),
    ]
    user = models.OneToOneField(
        "users.User",
        related_name="user_kyc",
        on_delete=models.CASCADE,
    )
    aadhaar_file = models.URLField(blank=True, null=True)
    pan_file = models.URLField(blank=True, null=True)
    selfie_file = models.URLField(blank=True, null=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
    )
    rejection_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "users_renter_kyc"

    def __str__(self):
        return f"Renter KYC for {self.user.email} ({self.status})"