from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase

from movies.models import MoviePoster
from movies.validators import MAX_IMAGE_BYTES, validate_image_size, youtube_video_id

from .factories import make_movie

VIDEO_ID = "uYPbbksJxIg"


class YoutubeValidatorTests(SimpleTestCase):
    def test_accepted_forms(self):
        urls = [
            f"https://www.youtube.com/watch?v={VIDEO_ID}",
            f"https://youtube.com/watch?v={VIDEO_ID}&t=42s",
            f"http://m.youtube.com/watch?v={VIDEO_ID}",
            f"https://youtu.be/{VIDEO_ID}",
            f"https://youtu.be/{VIDEO_ID}?si=abc",
            f"https://www.youtube.com/shorts/{VIDEO_ID}",
            f"https://www.youtube.com/embed/{VIDEO_ID}",
            f"https://www.youtube-nocookie.com/embed/{VIDEO_ID}",
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(youtube_video_id(url), VIDEO_ID)

    def test_rejected_urls(self):
        urls = [
            "",
            None,
            "javascript:alert(1)",
            f"javascript://youtube.com/watch?v={VIDEO_ID}",
            f"https://evil.com/watch?v={VIDEO_ID}",
            f"https://youtube.com.evil.com/watch?v={VIDEO_ID}",
            f"https://www.youtube.com@evil.com/watch?v={VIDEO_ID}",
            f"https://www.youtube.com:8080/watch?v={VIDEO_ID}",
            "https://www.youtube.com/watch?v=short",
            f"https://www.youtube.com/watch?v={VIDEO_ID}x",
            f'https://www.youtube.com/watch?v={VIDEO_ID[:10]}"',
            'https://www.youtube.com/embed/"><script>alert(1)</script>',
            f"https://www.youtube.com/watch?v={VIDEO_ID}&v=aaaaaaaaaaa",
            f"https://www.youtube.com/channel/{VIDEO_ID}",
            f"ftp://youtu.be/{VIDEO_ID}",
            f'<iframe src="https://www.youtube.com/embed/{VIDEO_ID}"></iframe>',
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertIsNone(youtube_video_id(url))


class TrailerFieldTests(TestCase):
    def test_full_clean_rejects_non_youtube(self):
        movie = make_movie()
        movie.trailer_url = "https://vimeo.com/123456"
        with self.assertRaises(ValidationError) as ctx:
            movie.full_clean()
        self.assertIn("trailer_url", ctx.exception.message_dict)

    def test_save_normalises_to_watch_url(self):
        movie = make_movie(trailer_url=f"https://youtu.be/{VIDEO_ID}?si=tracking")
        self.assertEqual(movie.trailer_url, f"https://www.youtube.com/watch?v={VIDEO_ID}")
        self.assertEqual(movie.trailer_id, VIDEO_ID)

    def test_detail_page_embeds_nocookie_iframe_only(self):
        movie = make_movie(trailer_url=f"https://www.youtube.com/shorts/{VIDEO_ID}")
        html = self.client.get(movie.get_absolute_url()).content.decode()
        self.assertIn(f'src="https://www.youtube-nocookie.com/embed/{VIDEO_ID}"', html)
        self.assertIn('referrerpolicy="strict-origin-when-cross-origin"', html)
        self.assertNotIn("youtube.com/shorts", html)


class ImageValidatorTests(TestCase):
    def test_size_limit(self):
        big = SimpleUploadedFile("big.jpg", b"0" * (MAX_IMAGE_BYTES + 1))
        with self.assertRaises(ValidationError):
            validate_image_size(big)
        validate_image_size(SimpleUploadedFile("ok.jpg", b"0" * 100))

    def test_poster_extension_must_be_image_type(self):
        poster = MoviePoster(movie=make_movie(), image=SimpleUploadedFile("poster.gif", b"GIF89a"))
        with self.assertRaises(ValidationError) as ctx:
            poster.full_clean()
        self.assertIn("image", ctx.exception.message_dict)
