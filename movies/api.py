from django.conf import settings
from rest_framework import generics, serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny

from .discovery import PAGE_SIZES, MovieFilter
from .models import Movie


class MovieSerializer(serializers.ModelSerializer):
    url = serializers.CharField(source="get_absolute_url")
    genres = serializers.SlugRelatedField(many=True, read_only=True, slug_field="name")
    languages = serializers.SlugRelatedField(many=True, read_only=True, slug_field="name")
    poster = serializers.SerializerMethodField()
    min_price = serializers.DecimalField(max_digits=8, decimal_places=2, allow_null=True)
    popularity = serializers.IntegerField()

    class Meta:
        model = Movie
        fields = [
            "id",
            "title",
            "slug",
            "url",
            "release_date",
            "duration_minutes",
            "age_certification",
            "average_rating",
            "rating_count",
            "genres",
            "languages",
            "poster",
            "min_price",
            "popularity",
        ]

    def get_poster(self, movie):
        return f"{settings.MEDIA_URL}{movie.primary_poster}" if movie.primary_poster else None


class MoviePagination(PageNumberPagination):
    page_size = PAGE_SIZES[0]
    page_size_query_param = "page_size"
    max_page_size = PAGE_SIZES[-1]


class MovieList(generics.ListAPIView):
    """GET /api/movies/ with the same search, filter and sort parameters as /movies/."""

    permission_classes = [AllowAny]
    serializer_class = MovieSerializer
    filterset_class = MovieFilter
    pagination_class = MoviePagination
    queryset = Movie.objects.prefetch_related("genres", "languages")
