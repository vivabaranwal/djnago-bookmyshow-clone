from django.db import migrations


class Migration(migrations.Migration):
    """auth.User belongs to Django, so its index is added here with plain SQL."""

    dependencies = [("analytics", "0001_initial"), ("auth", "0012_alter_user_first_name_max_length")]

    operations = [
        migrations.RunSQL(
            "CREATE INDEX IF NOT EXISTS user_date_joined_idx ON auth_user (date_joined)",
            "DROP INDEX IF EXISTS user_date_joined_idx",
        )
    ]
