from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_client_user_staffaccount_and_emailverification_purpose"),
    ]

    operations = [
        migrations.DeleteModel(name="AdminToken"),
    ]