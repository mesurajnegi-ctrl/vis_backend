from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("bookings", "0001_initial")]

    operations = [
        migrations.AddField(model_name="booking", name="reminder_5d_sent_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="booking", name="reminder_1d_sent_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="booking", name="reminder_3h_sent_at", field=models.DateTimeField(blank=True, null=True)),
    ]