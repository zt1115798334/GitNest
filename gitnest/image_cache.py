"""Local cache helpers for remote image previews and thumbnails."""
from __future__ import annotations

import hashlib
import warnings
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

# Pillow refuses to decode an image whose trailing bytes are missing, even when
# the compressed scan data is complete and the picture renders fine in other
# viewers. That is a common real-world JPEG defect (an interrupted copy or
# transfer) and previously produced "预览失败" cards for otherwise usable
# pictures. Decode what is available for previews; upload validation in
# images.validate_image still verifies the file before it is uploaded.
ImageFile.LOAD_TRUNCATED_IMAGES = True


def cache_key(remote_path: str) -> str:
    return hashlib.sha256(remote_path.encode("utf-8")).hexdigest()


def _mostly_undecoded(image: Image.Image) -> bool:
    """Detect a JPEG whose scan data was cut off very early.

    Pillow fills JPEG blocks it could not decode with mid-gray (128, 128, 128).
    A preview made almost entirely of that fill colour would be misleading.
    """
    probe = image.convert("RGB")
    probe.thumbnail((160, 160))
    pixels = list(probe.getdata())
    if not pixels:
        return False
    fill = sum(
        1 for r, g, b in pixels
        if abs(r - 128) <= 2 and abs(g - 128) <= 2 and abs(b - 128) <= 2
    )
    return fill / len(pixels) > 0.98


def _write_thumbnail(
    source: Image.Image, target: Path, quality: int, *, check_truncation: bool = False
) -> None:
    """Create a display-sized JPEG, tolerating a few missing trailing bytes."""
    with warnings.catch_warnings():
        # Older Pillow releases warn on every truncated load; the recovered
        # preview is still usable and the warning would only clutter the UI.
        warnings.filterwarnings(
            "ignore", message="image file is truncated", category=UserWarning
        )
        image = ImageOps.exif_transpose(source)
        image.thumbnail((480, 360), Image.Resampling.LANCZOS)
        if check_truncation and source.format == "JPEG" and _mostly_undecoded(image):
            raise ValueError("图片数据严重不完整，请重新下载或复制该文件")
        if image.mode in ("RGBA", "LA") or "transparency" in image.info:
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            image = background
        else:
            image = image.convert("RGB")
        image.save(target, format="JPEG", quality=quality, optimize=True)


def cached_remote_image(remote_path: str, cache_root: str | Path) -> tuple[Path, Path] | None:
    """Return cached (original, thumbnail) paths without downloading anything."""
    root = Path(cache_root).expanduser().resolve()
    key = cache_key(remote_path)
    suffix = Path(remote_path).suffix.lower() or ".img"
    original = root / "original" / f"{key}{suffix}"
    thumbnail = root / "thumbs" / f"{key}.jpg"
    if thumbnail.is_file():
        return original, thumbnail
    return None


def save_remote_image(content: bytes, remote_path: str, cache_root: str | Path) -> tuple[Path, Path]:
    """Persist the original and a display-sized JPEG thumbnail.

    The cache key is based on the full repository path, so same-named files in
    different folders never overwrite each other.
    """
    root = Path(cache_root).expanduser().resolve()
    key = cache_key(remote_path)
    suffix = Path(remote_path).suffix.lower() or ".img"
    original = root / "original" / f"{key}{suffix}"
    thumbnail = root / "thumbs" / f"{key}.jpg"
    original.parent.mkdir(parents=True, exist_ok=True)
    thumbnail.parent.mkdir(parents=True, exist_ok=True)

    if not original.exists() or original.read_bytes() != content:
        original.write_bytes(content)
    try:
        with Image.open(BytesIO(content)) as source:
            _write_thumbnail(
                source, thumbnail, quality=84,
                check_truncation=not content.endswith(b"\xff\xd9"),
            )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"无法生成图片缩略图：{remote_path}（{exc}）") from exc
    return original, thumbnail


def create_local_thumbnail(path: str | Path, cache_root: str | Path) -> Path:
    """Create or reuse a small local preview without loading the original into memory."""
    source_path = Path(path).expanduser().resolve()
    stat = source_path.stat()
    identity = f"{source_path}\\0{stat.st_size}\\0{stat.st_mtime_ns}"
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    root = Path(cache_root).expanduser().resolve() / "local-thumbs"
    root.mkdir(parents=True, exist_ok=True)
    thumbnail = root / f"{key}.jpg"
    if thumbnail.is_file():
        return thumbnail

    try:
        with source_path.open("rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 2))
            missing_eoi = handle.read(2) != b"\xff\xd9"
        with Image.open(source_path) as source:
            _write_thumbnail(
                source, thumbnail, quality=82, check_truncation=missing_eoi
            )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"无法生成图片缩略图：{source_path.name}（{exc}）") from exc
    return thumbnail
