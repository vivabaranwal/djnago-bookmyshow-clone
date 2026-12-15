import hashlib

from django.db.models import Count, Max
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from movies.models import Show

from .models import SeatHold, ShowSeat
from .services import seat_service


class HoldThrottle(UserRateThrottle):
    scope = "seat_hold"


def hold_payload(hold):
    summary = seat_service.hold_summary(hold)
    return {
        "id": str(hold.pk),
        "show_id": hold.show_id,
        "status": hold.status,
        "expires_at": hold.expires_at,
        "server_time": timezone.now(),
        **summary,
    }


def error_response(exc):
    body = {"error": str(exc)}
    if isinstance(exc, seat_service.SeatsUnavailable):
        body["unavailable"] = exc.labels
        return Response(body, status=status.HTTP_409_CONFLICT)
    if isinstance(exc, seat_service.SeatsBusy):
        return Response(body, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    if isinstance(exc, seat_service.HoldExpired):
        return Response(body, status=status.HTTP_410_GONE)
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


class ShowSeatsView(APIView):
    """Live seat availability for a show, with an ETag so unchanged maps cost little."""

    permission_classes = [permissions.AllowAny]

    def get(self, request, show_id):
        show = get_object_or_404(Show.objects.select_related("screen"), pk=show_id, is_active=True)
        seat_service.release_expired_holds(show)

        user = request.user if request.user.is_authenticated else None
        hold = (
            SeatHold.objects.filter(user=user, show=show, status=SeatHold.Status.ACTIVE).first()
            if user
            else None
        )
        state = ShowSeat.objects.filter(show=show).aggregate(n=Count("id"), last=Max("updated_at"))
        mine = f"{hold.pk}:{hold.expires_at}" if hold else ""
        etag_source = f"{state['n']}:{state['last']}:{mine}"
        etag = '"' + hashlib.sha1(etag_source.encode()).hexdigest() + '"'
        if request.headers.get("If-None-Match") == etag:
            return Response(status=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})

        rows = (
            ShowSeat.objects.filter(show=show)
            .select_related("seat")
            .order_by("seat__row_label", "seat__number")
        )
        seats = []
        for row in rows:
            seat_status = row.status.lower()
            if hold and row.hold_id == hold.pk and row.status == ShowSeat.Status.RESERVED:
                seat_status = "selected_by_me"
            row.show = show
            seats.append(
                {
                    "id": row.pk,
                    "row": row.seat.row_label,
                    "number": row.seat.number,
                    "label": row.seat.label,
                    "category": row.seat.get_category_display(),
                    "price": seat_service.seat_price(row),
                    "status": seat_status,
                }
            )
        data = {
            "show_id": show.pk,
            "server_time": timezone.now(),
            "my_hold": hold_payload(hold) if hold else None,
            "my_hold_expires_at": hold.expires_at if hold else None,
            "seats": seats,
        }
        return Response(data, headers={"ETag": etag, "Cache-Control": "no-cache"})


class HoldCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [HoldThrottle]

    def post(self, request, show_id):
        show = get_object_or_404(Show, pk=show_id, is_active=True)
        if show.start_time <= timezone.now():
            return Response({"error": "This show has already started."}, status=400)
        try:
            hold = seat_service.hold_seats(request.user, show, request.data.get("seat_ids", []))
        except seat_service.SeatError as exc:
            return error_response(exc)
        return Response(hold_payload(hold), status=status.HTTP_201_CREATED)


class HoldDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [HoldThrottle]

    def get_hold(self, request, hold_id):
        return get_object_or_404(SeatHold, pk=hold_id, user=request.user)

    def get(self, request, hold_id):
        hold = self.get_hold(request, hold_id)
        seat_service.release_expired_holds(hold.show)
        hold.refresh_from_db()
        return Response(hold_payload(hold))

    def put(self, request, hold_id):
        self.get_hold(request, hold_id)
        try:
            hold = seat_service.modify_hold(request.user, hold_id, request.data.get("seat_ids", []))
        except seat_service.SeatError as exc:
            return error_response(exc)
        return Response(hold_payload(hold))

    def delete(self, request, hold_id):
        self.get_hold(request, hold_id)
        seat_service.release_hold(request.user, hold_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
