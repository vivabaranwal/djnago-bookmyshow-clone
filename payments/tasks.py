from celery import shared_task

from . import services


@shared_task
def reconcile_payments_task():
    return services.reconcile_payments()


@shared_task
def expire_pending_bookings_task():
    return services.expire_pending_bookings()
