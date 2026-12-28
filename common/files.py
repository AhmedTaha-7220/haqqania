"""Upload validation, private downloads and safe deletion."""

import io
import zipfile
from pathlib import PurePosixPath

import magic
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.urls import reverse
from PIL import Image, ImageOps

from .exceptions import ApiError

IMAGE_EXTENSIONS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}
FILE_TYPES = {
    "pdf": "pdf",
    "xlsx": "excel",
    "xls": "excel",
    "csv": "excel",
    "pptx": "powerpoint",
    "ppt": "powerpoint",
    **dict.fromkeys(IMAGE_EXTENSIONS, "image"),
}
SUBJECT_EXTENSIONS = frozenset(FILE_TYPES)
PROFILE_EXTENSIONS = frozenset({"pdf", *IMAGE_EXTENSIONS})
MIME_TYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ppt": "application/vnd.ms-powerpoint",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
DOWNLOAD_SALT = "private-download"


def _not_allowed():
    message = "This file type is not allowed."
    return ApiError("file_type_not_allowed", message, fields={"file": [message]})


def too_large(limit):
    message = f"The file is larger than {limit // settings.MB} MB."
    return ApiError("file_too_large", message, 413, fields={"file": [message]})


def reject_oversized_body(request, limit):
    """Refuse an oversized upload before reading it from the network."""
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    if length > limit + settings.MB:  # Allowance for the other form fields.
        raise too_large(limit)


def _is_image(upload, extension):
    try:
        with Image.open(upload) as image:
            if image.format != IMAGE_EXTENSIONS[extension]:
                return False
            image.verify()
        return True
    except Exception:  # Pillow raises many types for damaged files.
        return False


def _is_ooxml(upload, main_part):
    try:
        with zipfile.ZipFile(upload) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        return False
    has_macros = any(name.lower().endswith("vbaproject.bin") for name in names)
    return "[Content_Types].xml" in names and main_part in names and not has_macros


def _is_ole(upload, streams):
    content = upload.read()
    return content.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") and any(
        name.encode("utf-16-le") in content for name in streams
    )


def _is_csv(upload, mime):
    if not (mime.startswith("text/") and mime != "text/html"):
        return False
    content = upload.read()
    if b"\x00" in content:
        return False
    for encoding in ("utf-8-sig", "cp1256"):  # Excel saves Arabic CSV as cp1256.
        try:
            content.decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False


def _content_matches(upload, extension):
    head = upload.read(4096)
    upload.seek(0)
    mime = magic.from_buffer(head, mime=True)
    if extension == "pdf":
        return mime == "application/pdf"
    if extension in IMAGE_EXTENSIONS:
        return mime == MIME_TYPES[extension] and _is_image(upload, extension)
    if extension == "xlsx":
        return _is_ooxml(upload, "xl/workbook.xml")
    if extension == "pptx":
        return _is_ooxml(upload, "ppt/presentation.xml")
    if extension == "xls":
        return _is_ole(upload, ("Workbook", "Book"))
    if extension == "ppt":
        return _is_ole(upload, ("PowerPoint Document",))
    return _is_csv(upload, mime)


def validate_upload(upload, extensions, limit):
    """Check extension, size and real content. Returns server-set metadata."""
    extension = PurePosixPath(upload.name.replace("\\", "/")).suffix.lower().lstrip(".")
    if extension not in extensions:
        raise _not_allowed()
    if upload.size > limit:
        raise too_large(limit)
    try:
        matches = upload.size > 0 and _content_matches(upload, extension)
    finally:
        upload.seek(0)
    if not matches:
        raise _not_allowed()
    return {
        "original_name": PurePosixPath(upload.name.replace("\\", "/")).name[-255:],
        "mime_type": MIME_TYPES[extension],
        "size_bytes": upload.size,
    }


def clean_image(upload):
    """Validate an avatar or cover and drop its metadata (EXIF may hold a location)."""
    validate_upload(upload, IMAGE_EXTENSIONS, settings.MAX_IMAGE_SIZE)
    with Image.open(upload) as image:
        if image.width * image.height > 50_000_000:
            raise _not_allowed()
        kind = image.format
        image = ImageOps.exif_transpose(image)
        image.thumbnail((1600, 1600))
        output = io.BytesIO()
        image.save(output, kind)
    output.seek(0)
    output.name = upload.name
    return output


def public_url(field, request=None):
    if not field:
        return None
    url = field.url
    if url.startswith("/"):
        if settings.PUBLIC_API_URL:
            return settings.PUBLIC_API_URL + url
        if request is not None:
            return request.build_absolute_uri(url)
    return url


def download_link(field, original_name, request):
    """A short-lived link to a private file. Callers must check permission first."""
    seconds = settings.DOWNLOAD_LINK_SECONDS
    if settings.USE_S3:
        from django.utils.http import content_disposition_header

        url = field.storage.url(
            field.name,
            parameters={"ResponseContentDisposition": content_disposition_header(True, original_name)},
            expire=seconds,
        )
    else:
        token = signing.dumps({"path": field.name, "name": original_name}, salt=DOWNLOAD_SALT)
        path = f"{reverse('signed-download')}?token={token}"
        url = (settings.PUBLIC_API_URL + path) if settings.PUBLIC_API_URL else request.build_absolute_uri(path)
    return {"url": url, "expires_in": seconds}


def delete_after_commit(*fields):
    """Remove stored objects only once the database change is permanent."""
    for field in fields:
        if field:
            transaction.on_commit(lambda storage=field.storage, name=field.name: storage.delete(name))
