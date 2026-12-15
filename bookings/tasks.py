from celery import shared_task

from .services.seat_service import release_expired_holds


@shared_task
def release_expired_holds_task():
    return release_expired_holds()
