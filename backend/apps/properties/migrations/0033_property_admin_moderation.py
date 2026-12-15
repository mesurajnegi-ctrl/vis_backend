from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("properties", "0032_review_owner_reply_and_moderation"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="property",
            name="moderation_status",
            field=models.CharField(
                choices=[("approved", "Approved"), ("suspended", "Suspended")],
                default="approved",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="property",
            name="moderation_note",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
        migrations.AddField(
            model_name="property",
            name="moderated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="property",
            name="moderated_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="moderated_properties",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
