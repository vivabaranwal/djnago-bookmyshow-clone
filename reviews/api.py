from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions, serializers

from movies.models import Movie

from . import services
from .models import Review, ReviewReport


class ReviewSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.username", read_only=True)
    rating = serializers.IntegerField(min_value=1, max_value=5)

    class Meta:
        model = Review
        fields = [
            "id",
            "user",
            "rating",
            "title",
            "body",
            "is_verified",
            "is_edited",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["is_verified", "is_edited"]

    def validate(self, attrs):
        movie = self.context.get("movie")
        if self.instance is None and movie is not None:
            if services.qualifying_booking(self.context["request"].user, movie) is None:
                raise serializers.ValidationError(services.NOT_ELIGIBLE)
        return attrs


class ReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReviewReport
        fields = ["id", "reason", "details", "status", "created_at"]
        read_only_fields = ["status"]


class MovieReviewList(generics.ListCreateAPIView):
    serializer_class = ReviewSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]

    def get_movie(self):
        return get_object_or_404(Movie, slug=self.kwargs["slug"], is_active=True)

    def get_queryset(self):
        return Review.objects.filter(
            movie__slug=self.kwargs["slug"], is_hidden=False
        ).select_related("user")

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "movie": self.get_movie()}

    def perform_create(self, serializer):
        try:
            serializer.instance = services.create_review(
                self.request.user, serializer.context["movie"], **serializer.validated_data
            )
        except services.ReviewError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc


class ReviewDetail(generics.RetrieveUpdateAPIView):
    serializer_class = ReviewSerializer
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ["get", "patch", "put"]

    def get_queryset(self):
        return Review.objects.filter(user=self.request.user).select_related("user")

    def perform_update(self, serializer):
        review = serializer.instance
        data = {
            "rating": serializer.validated_data.get("rating", review.rating),
            "title": serializer.validated_data.get("title", review.title),
            "body": serializer.validated_data.get("body", review.body),
        }
        serializer.instance = services.update_review(review, self.request.user, **data)


class ReviewReportCreate(generics.CreateAPIView):
    serializer_class = ReportSerializer
    permission_classes = [permissions.IsAuthenticated]

    def perform_create(self, serializer):
        review = get_object_or_404(Review, pk=self.kwargs["pk"], is_hidden=False)
        try:
            serializer.instance = services.report_review(
                review, self.request.user, **serializer.validated_data
            )
        except services.ReviewError as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc
