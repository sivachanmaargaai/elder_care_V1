"""Validate and normalize optional, private patient profile photos."""

import base64
import binascii
from io import BytesIO

from fastapi import HTTPException
from PIL import Image, ImageOps


MAX_PHOTO_BYTES = 1024 * 1024
MAX_PHOTO_BASE64 = ((MAX_PHOTO_BYTES + 2) // 3) * 4


def normalize_profile_photo(encoded: str | None) -> bytes | None:
    if encoded is None:
        return None
    if len(encoded) > MAX_PHOTO_BASE64:
        raise HTTPException(413, "Profile photo must be smaller than 1 MB.")
    try:
        content = base64.b64decode(encoded, validate=True)
        if len(content) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "Profile photo must be smaller than 1 MB.")
        with Image.open(BytesIO(content)) as source:
            if source.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("Unsupported image format.")
            if source.width * source.height > 20_000_000:
                raise ValueError("Image dimensions are too large.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((512, 512), Image.Resampling.LANCZOS)
            output = BytesIO()
            # Re-encode only pixels. GPS, EXIF and other metadata are discarded.
            image.save(output, "JPEG", quality=82, optimize=True)
            return output.getvalue()
    except (binascii.Error, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Choose a valid JPG, PNG or WEBP profile photo.") from exc
