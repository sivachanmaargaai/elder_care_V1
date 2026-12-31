import base64
from io import BytesIO

import pytest
from fastapi import HTTPException
from PIL import Image

from schemas.patient_profiles import PatientProfileUpdate
from services.profile_photo import MAX_PHOTO_BASE64, normalize_profile_photo


def test_profile_photo_is_resized_and_metadata_removed():
    source = BytesIO()
    image = Image.new("RGB", (900, 600), "blue")
    exif = Image.Exif()
    exif[270] = "Private profile information"
    image.save(source, "JPEG", exif=exif)
    encoded = base64.b64encode(source.getvalue()).decode()
    stored = normalize_profile_photo(encoded)
    assert stored is not None
    with Image.open(BytesIO(stored)) as result:
        assert result.format == "JPEG"
        assert max(result.size) == 512
        assert not result.getexif()


@pytest.mark.parametrize("encoded,status", [
    ("not base64!", 422),
    (base64.b64encode(b"%PDF-no photo").decode(), 422),
    ("A" * (MAX_PHOTO_BASE64 + 1), 413),
])
def test_invalid_profile_photos_are_rejected(encoded, status):
    with pytest.raises(HTTPException) as caught:
        normalize_profile_photo(encoded)
    assert caught.value.status_code == status


def test_edit_distinguishes_unchanged_photo_from_remove_photo():
    assert "photo_base64" not in PatientProfileUpdate(full_name="Test Name").model_dump(exclude_unset=True)
    assert PatientProfileUpdate(photo_base64=None).model_dump(exclude_unset=True) == {"photo_base64": None}
    assert normalize_profile_photo(None) is None
