from django.db import migrations, models
import django.db.models.deletion


def make_existing_albums_permanent(apps, schema_editor):
    Gallery = apps.get_model("galleries", "Gallery")
    for gallery in Gallery.objects.filter(client__isnull=True, appointment__isnull=False).iterator():
        gallery.client_id = gallery.appointment.client_id
        gallery.save(update_fields=["client"])
    Gallery.objects.update(expires_at=None, status="ACTIVA")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0008_client_notification_preferences_updated_at"),
        ("galleries", "0005_gallery_client_alter_gallery_appointment_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="gallery",
            name="title",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
        migrations.RunPython(make_existing_albums_permanent, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="gallery",
            name="client",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="galleries",
                to="accounts.client",
            ),
        ),
        migrations.AlterField(
            model_name="gallery",
            name="expires_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
    ]