from django.core.management.base import BaseCommand

from payments.services import reconcile_payments


class Command(BaseCommand):
    help = "Check unfinished payments with Razorpay and retry failed refunds."

    def add_arguments(self, parser):
        parser.add_argument("--min-age", type=int, default=10, help="Minutes since creation")

    def handle(self, *args, **options):
        result = reconcile_payments(min_age_minutes=options["min_age"])
        self.stdout.write(", ".join(f"{key}: {value}" for key, value in result.items()))
