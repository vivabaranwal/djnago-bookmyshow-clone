import re
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import ValidationError

YOUTUBE_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_EXTENSIONS = ["jpg", "jpeg", "png", "webp"]


def youtube_video_id(url):
    """Return the video ID of a watch, youtu.be, shorts or embed URL, else None."""
    if not isinstance(url, str) or len(url) > 200:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or port or "@" in parts.netloc:
        return None

    host = (parts.hostname or "").lower()
    candidate = None
    if host == "youtu.be":
        candidate = parts.path[1:]
    elif host in YOUTUBE_HOSTS:
        if parts.path == "/watch":
            values = parse_qs(parts.query).get("v", [])
            candidate = values[0] if len(values) == 1 else None
        else:
            match = re.fullmatch(r"/(?:embed|shorts)/([^/]+)/?", parts.path)
            candidate = match.group(1) if match else None

    if candidate and YOUTUBE_ID_RE.fullmatch(candidate):
        return candidate
    return None


def validate_youtube_url(value):
    if not youtube_video_id(value):
        raise ValidationError(
            "Enter a YouTube link (watch, youtu.be, shorts or embed).", code="invalid_youtube"
        )


def validate_image_size(file):
    if file.size > MAX_IMAGE_BYTES:
        raise ValidationError("Image must be 5 MB or smaller.", code="image_too_large")
