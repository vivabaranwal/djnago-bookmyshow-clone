from django.db import migrations
from django.db.models import CharField, Value
from django.db.models.functions import Cast, Concat


def fix_loadtest_refunds(apps, schema_editor):
    """Seeded refunds without a provider id were retried against Razorpay on every reconcile."""
    Refund = apps.get_model("payments", "Refund")
    Refund.objects.filter(
        provider_refund_id__isnull=True, payment__provider_payment_id__startswith="pay_lt_"
    ).update(
        provider_refund_id=Concat(Value("rfnd_lt_"), Cast("payment_id", CharField())),
        status="PENDING",
        error="",
    )


class Migration(migrations.Migration):
    dependencies = [("payments", "0001_initial")]

    operations = [migrations.RunPython(fix_loadtest_refunds, migrations.RunPython.noop)]
