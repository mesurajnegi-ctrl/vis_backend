from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("payments", "0009_owner_charge_invoices"),
    ]

    operations = [
        migrations.CreateModel(
            name="OwnerMonthlyBonus",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("month", models.DateField()),
                ("bonus_amount", models.DecimalField(decimal_places=2, default=0, max_digits=12)),
                ("admin_note", models.CharField(blank=True, default="", max_length=500)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="monthly_bonuses", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="updated_owner_bonuses", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-month", "owner_id"],
            },
        ),
        migrations.AddConstraint(
            model_name="ownermonthlybonus",
            constraint=models.UniqueConstraint(fields=("owner", "month"), name="unique_owner_monthly_bonus"),
        ),
    ]
