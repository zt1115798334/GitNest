import random
from io import BytesIO

import pytest
from PIL import Image

from gitnest.image_cache import create_local_thumbnail, save_remote_image


def test_local_thumbnail_is_cached_for_unchanged_source(tmp_path):
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (1200, 800), "red").save(source)

    first = create_local_thumbnail(source, tmp_path / "cache")
    second = create_local_thumbnail(source, tmp_path / "cache")

    assert first == second
    assert first.is_file()
    with Image.open(first) as thumbnail:
        assert thumbnail.width <= 480
        assert thumbnail.height <= 360


def _truncated_jpeg(size=(1200, 800)):
    """A JPEG missing its trailing bytes, like the files reported by users."""
    stream = BytesIO()
    Image.new("RGB", size, "blue").save(stream, format="JPEG", quality=95)
    return stream.getvalue()[:-16]


def test_local_thumbnail_tolerates_truncated_jpeg(tmp_path):
    source = tmp_path / "LLP_1700.jpg"
    source.write_bytes(_truncated_jpeg())

    thumbnail = create_local_thumbnail(source, tmp_path / "cache")

    assert thumbnail.is_file()
    with Image.open(thumbnail) as image:
        image.load()
        assert image.width <= 480
        assert image.height <= 360


def test_remote_thumbnail_tolerates_truncated_jpeg(tmp_path):
    original, thumbnail = save_remote_image(
        _truncated_jpeg(), "images/LLP_1700.jpg", tmp_path / "cache"
    )

    assert original.is_file()
    assert thumbnail.is_file()
    with Image.open(thumbnail) as image:
        image.load()
        assert image.width <= 480


def test_local_thumbnail_reports_severe_truncation(tmp_path):
    # A high-entropy JPEG cut off after its header: almost no scan data decoded.
    random.seed(42)
    image = Image.new("RGB", (1600, 1200))
    image.putdata(
        [(random.randrange(256), random.randrange(256), random.randrange(256))
         for _ in range(1600 * 1200)]
    )
    stream = BytesIO()
    image.save(stream, format="JPEG", quality=90)
    source = tmp_path / "broken.jpg"
    source.write_bytes(stream.getvalue()[:3000])

    with pytest.raises(ValueError, match="严重不完整"):
        create_local_thumbnail(source, tmp_path / "cache")


def test_local_thumbnail_cache_changes_when_source_changes(tmp_path):
    source = tmp_path / "photo.png"
    cache = tmp_path / "cache"
    Image.new("RGBA", (80, 60), (255, 0, 0, 128)).save(source)

    first = create_local_thumbnail(source, cache)
    Image.new("RGBA", (80, 60), (0, 0, 255, 128)).save(source)
    # Ensure the cache identity changes even on filesystems with coarse mtime resolution.
    source.touch()
    second = create_local_thumbnail(source, cache)

    assert first != second
    assert second.is_file()
