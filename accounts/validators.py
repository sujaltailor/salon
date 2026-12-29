from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError


MAX_PROFILE_IMAGE_SIZE = 5 * 1024 * 1024


def validate_profile_image(image):
    if image.size > MAX_PROFILE_IMAGE_SIZE:
        raise ValidationError("Profile images must be 5 MB or smaller.")

    try:
        image.seek(0)
        with Image.open(image) as uploaded_image:
            if uploaded_image.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValidationError("Use a JPEG, PNG, or WebP profile image.")
            uploaded_image.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError("The uploaded profile image is invalid.") from exc
    finally:
        image.seek(0)
