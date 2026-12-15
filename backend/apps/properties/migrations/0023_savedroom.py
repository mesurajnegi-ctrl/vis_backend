from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("properties", "0022_property_preferred_payment_method_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name="SavedRoom",
                    fields=[
                        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                        ("created_at", models.DateTimeField(auto_now_add=True)),
                        ("room", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="saved_by_users", to="properties.room")),
                        ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="saved_room_entries", to=settings.AUTH_USER_MODEL)),
                    ],
                    options={
                        "ordering": ["-created_at"],
                        "constraints": [
                            models.UniqueConstraint(fields=("user", "room"), name="unique_user_saved_room"),
                        ],
                    },
                ),
            ],
        ),
    ]