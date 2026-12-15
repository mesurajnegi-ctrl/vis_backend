from django.conf import settings
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models


class ImagePlan(models.Model):
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=80)
    max_images = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    daily_commission = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    monthly_fixed = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["monthly_fixed", "code"]

    def __str__(self):
        return self.name


class Property(models.Model):
    MODERATION_STATUS_CHOICES = [
        ("approved", "Approved"),
        ("suspended", "Suspended"),
    ]
    PROPERTY_TYPE_CHOICES = [
        ("apartment", "Apartment"),
        ("independent_house", "Independent House"),
        ("hostel", "Hostel"),
        ("pg", "PG"),
        ("building", "Building"),
    ]
    PAYMENT_METHOD_CHOICES = [
        ("bank_transfer", "Bank transfer"),
    ]

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="properties",
        on_delete=models.CASCADE,
    )
    moderation_status = models.CharField(
        max_length=20,
        choices=MODERATION_STATUS_CHOICES,
        default="approved",
    )
    moderation_note = models.CharField(max_length=500, blank=True, default="")
    moderated_at = models.DateTimeField(null=True, blank=True)
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="moderated_properties",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    house_name = models.CharField(max_length=255)
    property_type = models.CharField(max_length=30, choices=PROPERTY_TYPE_CHOICES, default="apartment")
    preferred_payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default="bank_transfer")
    house_number = models.CharField(max_length=100, null=True, blank=True, unique=True)
    total_floors = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    total_rooms = models.PositiveIntegerField(null=True, blank=True)
    house_image = models.URLField(blank=True, null=True, help_text="Cloudflare R2 URL for property cover image")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(total_floors__gte=1),
                name="property_total_floors_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(preferred_payment_method="bank_transfer"),
                name="property_payment_method_bank_transfer_only",
            ),
        ]

    def __str__(self):
        return f"{self.house_name} ({self.house_number})"


class PropertyLocation(models.Model):
    CITY_CHOICES = [
        ("Srinagar Garhwal", "Srinagar Garhwal"),
        ("Tehri Garhwal / Kirtinagar side", "Tehri Garhwal / Kirtinagar side"),
        ("Pauri", "Pauri"),
    ]
    STATE_CHOICES = [("Uttarakhand", "Uttarakhand")]

    property = models.OneToOneField(
        Property,
        related_name="location",
        on_delete=models.CASCADE,
    )
    address = models.TextField()
    landmark = models.CharField(max_length=1000, blank=True, default="")
    area = models.CharField(max_length=255)
    city = models.CharField(max_length=100, choices=CITY_CHOICES)
    state = models.CharField(max_length=100, choices=STATE_CHOICES, default="Uttarakhand")
    pincode = models.CharField(max_length=20)
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Optional latitude coordinate",
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        help_text="Optional longitude coordinate",
    )

    def __str__(self):
        return f"Location for {self.property}"


class PropertyContact(models.Model):
    property = models.OneToOneField(
        Property,
        related_name="contact",
        on_delete=models.CASCADE,
    )
    owner_name = models.CharField(max_length=150, blank=True, default="")
    phone = models.CharField(max_length=15)
    email = models.EmailField(blank=True, default="")
    alternate_phone = models.CharField(max_length=15, blank=True, null=True)

    def __str__(self):
        return f"Contact for {self.property}"


class PaymentDetail(models.Model):
    ifsc_validator = RegexValidator(
        regex=r"^[A-Z]{4}0[A-Z0-9]{6}$",
        message="Enter a valid IFSC code.",
    )

    property = models.OneToOneField(
        Property,
        related_name="payment",
        on_delete=models.CASCADE,
    )
    bank_name = models.CharField(max_length=150, blank=True, default="")
    branch_name = models.CharField(max_length=150, blank=True, default="")
    account_holder = models.CharField(max_length=150)
    account_number = models.CharField(max_length=50, blank=True, default="")
    ifsc_code = models.CharField(max_length=11, blank=True, default="", validators=[ifsc_validator])
    upi_id = models.CharField(max_length=150, blank=True, null=True)
    is_verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(account_holder=""),
                name="payment_account_holder_nonempty",
            ),
        ]

    def __str__(self):
        return f"Payment Detail for {self.property}"
