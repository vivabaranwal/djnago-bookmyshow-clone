from django.db import migrations, models

GROUP_NAME = "Analytics Admin"


def create_group(apps, schema_editor):
    # Django adds permissions only after all migrations run, so create this one here.
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    content_type, _ = ContentType.objects.get_or_create(app_label="analytics", model="dashboard")
    permission, _ = Permission.objects.get_or_create(
        codename="view_dashboard",
        content_type=content_type,
        defaults={"name": "Can view the analytics dashboard"},
    )
    group, _ = Group.objects.get_or_create(name=GROUP_NAME)
    group.permissions.add(permission)


def remove_group(apps, schema_editor):
    apps.get_model("auth", "Group").objects.filter(name=GROUP_NAME).delete()


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.CreateModel(
            name="Dashboard",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
            ],
            options={
                "permissions": [("view_dashboard", "Can view the analytics dashboard")],
                "managed": False,
                "default_permissions": (),
            },
        ),
        migrations.RunPython(create_group, remove_group),
    ]
