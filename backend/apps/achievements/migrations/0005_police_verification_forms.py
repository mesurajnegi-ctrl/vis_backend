from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("achievements", "0004_unlock_leaderboards"),
        ("properties", "0035_alter_propertylocation_city"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="policeverification",
            name="tenant_data",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.CreateModel(
            name="PoliceVerificationOwnerProfile",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("form_data", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "owner",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="police_verification_owner_profiles",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "property",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="police_verification_owner_profile",
                        to="properties.property",
                    ),
                ),
            ],
            options={
                "ordering": ["property_id"],
            },
        ),
    ]
