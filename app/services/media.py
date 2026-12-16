from io import BytesIO
from pathlib import Path
import re
import uuid

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from app.config import get_settings

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def _sanitize_filename(filename: str) -> str:
    stem = Path(filename).stem
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        ext = ".png"
    safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_") or "image"
    return f"{safe_stem[:60]}_{uuid.uuid4().hex[:8]}{ext}"


async def save_image_upload(
    upload: UploadFile | None,
    subdir: str,
    old_relative_path: str | None = None,
) -> str | None:
    """Validate and save an uploaded image under MEDIA_ROOT/<subdir>.

    Returns the new POSIX relative path (e.g. 'userprofile/avatar_1234abcd.png'),
    or None if no file was provided. Deletes `old_relative_path` if replaced.
    """
    if upload is None or not upload.filename:
        return None

    data = await upload.read()
    if not data:
        return None

    # Validate actual image bytes via Pillow
    try:
        with Image.open(BytesIO(data)) as img:
            img.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("Uploaded file must be a valid image.") from exc

    settings = get_settings()
    target_dir = settings.media_root / subdir
    target_dir.mkdir(parents=True, exist_ok=True)

    filename = _sanitize_filename(upload.filename)
    full_path = target_dir / filename
    full_path.write_bytes(data)

    new_rel = f"{subdir.strip('/')}/{filename}"
    if old_relative_path and old_relative_path != new_rel:
        delete_media_file(old_relative_path)
    return new_rel


def delete_media_file(relative_path: str | None) -> bool:
    """Safely delete a file under MEDIA_ROOT if it exists."""
    if not relative_path:
        return False
    settings = get_settings()
    media_root = settings.media_root.resolve()
    candidate = (media_root / relative_path).resolve()
    try:
        candidate.relative_to(media_root)
    except ValueError:
        return False
    if candidate.is_file():
        candidate.unlink(missing_ok=True)
        return True
    return False
