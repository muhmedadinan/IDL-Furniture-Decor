import os
import warnings
from io import BytesIO
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

from .constants import (
    MAX_PRODUCT_IMAGE_DIMENSION,
    MAX_PRODUCT_IMAGE_SIZE,
    MIN_PRODUCT_IMAGE_DIMENSION,
    PRODUCT_IMAGE_ALLOWED_EXTENSIONS,
    PRODUCT_IMAGE_FORMAT_EXTENSIONS,
)


def validate_product_image(uploaded_file):
    """Validate product image content without normalizing or storing it."""
    if uploaded_file.size > MAX_PRODUCT_IMAGE_SIZE:
        raise ValidationError('Image size cannot exceed 5 MB.')

    try:
        uploaded_file.seek(0)

        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)

            with Image.open(uploaded_file) as image:
                image_format = image.format
                if image_format not in PRODUCT_IMAGE_FORMAT_EXTENSIONS:
                    raise ValidationError('Only JPG, PNG and WEBP images are allowed.')

                extension = os.path.splitext(uploaded_file.name)[1].lower()
                if extension not in PRODUCT_IMAGE_ALLOWED_EXTENSIONS[image_format]:
                    raise ValidationError('File extension does not match image format.')

                if getattr(image, 'is_animated', False) or getattr(image, 'n_frames', 1) > 1:
                    raise ValidationError('Animated images are not allowed.')

                width, height = image.size
                if width < MIN_PRODUCT_IMAGE_DIMENSION or height < MIN_PRODUCT_IMAGE_DIMENSION:
                    raise ValidationError('Image dimensions must be at least 100x100 pixels.')
                if width > MAX_PRODUCT_IMAGE_DIMENSION or height > MAX_PRODUCT_IMAGE_DIMENSION:
                    raise ValidationError('Image dimensions cannot exceed 4000x4000 pixels.')

                image.verify()
        return image_format
    except ValidationError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        ValueError,
        SyntaxError,
    ) as exc:
        raise ValidationError('Invalid, corrupted or unsafe image file.') from exc


def process_product_image(uploaded_file):
    """Validate, normalize, and re-encode an uploaded product image."""
    image_format = validate_product_image(uploaded_file)
    expected_extension = PRODUCT_IMAGE_FORMAT_EXTENSIONS[image_format]

    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as image:
            image.load()
            image = ImageOps.exif_transpose(image)
            output = BytesIO()

            if image_format == 'JPEG':
                image = image.convert('RGB')
                image.save(output, format='JPEG', quality=90, optimize=True)
            elif image_format == 'PNG':
                if image.mode not in ('RGB', 'RGBA', 'L', 'LA'):
                    image = image.convert('RGBA')
                image.save(output, format='PNG', optimize=True)
            else:
                if image.mode not in ('RGB', 'RGBA'):
                    image = image.convert('RGBA')
                image.save(output, format='WEBP', quality=90, method=6)

        return ContentFile(output.getvalue(), name=f'{uuid4().hex}{expected_extension}')
    except ValidationError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        ValueError,
        SyntaxError,
    ) as exc:
        raise ValidationError('Invalid, corrupted or unsafe image file.') from exc
