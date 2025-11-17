import os
from django.core.exceptions import ValidationError

# allowed file extensions for avatar uploads
ALLOWED_EXTENSIONS = [
    "bmp", "dib", "gif", "jif", "jpe", "jpg", "jpeg",
    "pbm", "pgm", "ppm", "pnm", "pfm", "png", "apng",
    "tif", "tiff", "avif", "avifs", "webp","heic"
]

def validate_file_extension(value):
    ext = os.path.splitext(value.name)[1].lower().replace(".", "")
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"File extension “{ext}” is not allowed. "
            f"Allowed extensions are: {', '.join(ALLOWED_EXTENSIONS)}"
        )