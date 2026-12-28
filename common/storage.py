"""Storage helpers used by models. Keep free of REST framework imports."""

import uuid
from pathlib import PurePosixPath

from django.core.files.storage import storages


def random_name(folder, original):
    extension = PurePosixPath(original).suffix.lower()
    return f"{folder}/{uuid.uuid4()}{extension}"


def public_storage():
    return storages["public"]
