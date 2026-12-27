"""Cloudinary storage for profile and product images.

Django selects this backend as the default ImageField storage. Static files
continue to use the separately configured staticfiles storage backend.
"""

import logging
import os
from io import BytesIO
from pathlib import PurePosixPath
from urllib.request import urlopen

import cloudinary
import cloudinary.api
import cloudinary.uploader
import cloudinary.utils
from cloudinary.exceptions import NotFound
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, SuspiciousFileOperation
from django.core.files import File
from django.core.files.storage import Storage
from django.utils.dateparse import parse_datetime


logger = logging.getLogger(__name__)


class CloudinaryStorageError(OSError):
    """Sanitized storage error that never includes SDK response details."""


class CloudinaryImageStorage(Storage):
    """Store images under stable Cloudinary public IDs.

    Logical Django names retain the current upload_to paths, such as
    ``profile_images/avatar.webp`` and
    ``product_images/product_12/uuid.webp``. These map to dedicated Cloudinary
    folders while preserving a reversible relationship for URLs and deletes.
    """

    profile_folder = "idl-furniture/profile-images"
    product_folder = "idl-furniture/product-images"
    store_folder = "idl-furniture/store-images"
    request_timeout_seconds = 15
    upload_timeout_seconds = 30

    def _credentials(self):
        environment_names = {
            "cloud_name": "CLOUDINARY_CLOUD_NAME",
            "api_key": "CLOUDINARY_API_KEY",
            "api_secret": "CLOUDINARY_API_SECRET",
        }
        values = {
            "cloud_name": os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip(),
            "api_key": os.environ.get("CLOUDINARY_API_KEY", "").strip(),
            "api_secret": os.environ.get("CLOUDINARY_API_SECRET", "").strip(),
        }
        missing = [
            environment_names[name]
            for name, value in values.items()
            if not value
        ]
        if missing:
            raise ImproperlyConfigured(
                "Cloudinary storage requires configuration for: "
                + ", ".join(missing)
                + "."
            )

        # Django settings loads backend/.env through python-dotenv. Configure
        # the official SDK only when this storage is actually used.
        cloudinary.config(**values, secure=True)
        return values

    @staticmethod
    def _log_remote_failure(operation, exc=None):
        # SDK response text can contain account-specific details. Keep useful
        # diagnostics without logging response bodies, URLs, or credentials.
        status_code = getattr(exc, "http_code", None) if exc is not None else None
        if not isinstance(status_code, int):
            status_code = None
        logger.error(
            "Cloudinary storage %s failed (exception=%s, http_status=%s).",
            operation,
            type(exc).__name__ if exc is not None else "UnexpectedResponse",
            status_code,
        )

    @staticmethod
    def _parts(name):
        normalized = str(name).replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not normalized
            or normalized.startswith("/")
            or path.is_absolute()
            or ":" in path.parts[0]
            or any(part in ("", ".", "..") for part in path.parts)
            or not path.name
        ):
            raise SuspiciousFileOperation("Invalid Cloudinary storage name.")

        parts = path.parts
        suffix = path.suffix.lstrip(".").lower()
        if parts[0] == "profile_images" and len(parts) >= 2:
            folder = CloudinaryImageStorage.profile_folder
            public_id_path = PurePosixPath(*parts[1:]).with_suffix("").as_posix()
        elif parts[0] == "product_images" and len(parts) >= 3:
            folder = CloudinaryImageStorage.product_folder
            public_id_path = PurePosixPath(*parts[1:]).with_suffix("").as_posix()
        elif parts[0] == "store" and len(parts) >= 2:
            folder = CloudinaryImageStorage.store_folder
            public_id_path = PurePosixPath(*parts[1:]).with_suffix("").as_posix()
        else:
            raise SuspiciousFileOperation(
                "Cloudinary storage only accepts profile, product, and store image names."
            )

        return normalized, folder, public_id_path, suffix

    def _asset(self, name):
        normalized, folder, relative_id, image_format = self._parts(name)
        public_id = f"{folder}/{relative_id}"
        return normalized, folder, relative_id, public_id, image_format

    def _open(self, name, mode="rb"):
        if mode not in ("rb", "r"):
            raise ValueError("Cloudinary images can only be opened for reading.")
        self._credentials()
        normalized, _, _, public_id, image_format = self._asset(name)
        try:
            url, _ = cloudinary.utils.cloudinary_url(
                public_id,
                format=image_format or None,
                secure=True,
            )
            with urlopen(url, timeout=self.request_timeout_seconds) as response:
                content = BytesIO(response.read())
            return File(content, name=normalized)
        except Exception as exc:
            self._log_remote_failure("open", exc)
            raise CloudinaryStorageError(
                "The Cloudinary image could not be opened."
            ) from None

    def _save(self, name, content):
        self._credentials()
        normalized, folder, relative_id, _, image_format = self._asset(name)
        try:
            if hasattr(content, "seek"):
                content.seek(0)
            result = cloudinary.uploader.upload(
                content,
                folder=folder,
                public_id=relative_id,
                resource_type="image",
                overwrite=False,
                unique_filename=False,
                use_filename=False,
                timeout=self.upload_timeout_seconds,
                **({"format": image_format} if image_format else {}),
            )
            expected_public_id = f"{folder}/{relative_id}"
            if (
                not isinstance(result, dict)
                or result.get("public_id") != expected_public_id
            ):
                self._log_remote_failure("upload")
                raise CloudinaryStorageError(
                    "Cloudinary returned an unexpected image identifier."
                )
            return normalized
        except CloudinaryStorageError:
            raise
        except Exception as exc:
            self._log_remote_failure("upload", exc)
            raise CloudinaryStorageError(
                "The image could not be saved to Cloudinary."
            ) from None

    def exists(self, name):
        self._credentials()
        _, _, _, public_id, _ = self._asset(name)
        try:
            cloudinary.api.resource(
                public_id,
                resource_type="image",
                type="upload",
                timeout=self.request_timeout_seconds,
            )
            return True
        except NotFound:
            return False
        except Exception as exc:
            self._log_remote_failure("exists", exc)
            raise CloudinaryStorageError(
                "Cloudinary could not check whether the image exists."
            ) from None

    def delete(self, name):
        self._credentials()
        _, _, _, public_id, _ = self._asset(name)
        try:
            result = cloudinary.uploader.destroy(
                public_id,
                resource_type="image",
                type="upload",
                invalidate=True,
                timeout=self.request_timeout_seconds,
            )
            if result.get("result") not in ("ok", "not found"):
                self._log_remote_failure("delete")
                raise CloudinaryStorageError(
                    "Cloudinary could not delete the image."
                )
        except CloudinaryStorageError:
            raise
        except Exception as exc:
            self._log_remote_failure("delete", exc)
            raise CloudinaryStorageError(
                "Cloudinary could not delete the image."
            ) from None

    def url(self, name):
        self._credentials()
        _, _, _, public_id, image_format = self._asset(name)
        try:
            url, _ = cloudinary.utils.cloudinary_url(
                public_id,
                format=image_format or None,
                secure=True,
            )
            return url
        except Exception as exc:
            self._log_remote_failure("url", exc)
            raise CloudinaryStorageError(
                "Cloudinary could not generate the image URL."
            ) from None

    def size(self, name):
        resource = self._resource(name)
        try:
            return int(resource["bytes"])
        except (KeyError, TypeError, ValueError):
            raise CloudinaryStorageError(
                "Cloudinary did not return the image size."
            ) from None

    def get_created_time(self, name):
        return self._resource_time(name)

    def get_modified_time(self, name):
        return self._resource_time(name)

    def get_accessed_time(self, name):
        return self._resource_time(name)

    def listdir(self, path):
        raise NotImplementedError("Directory listing is not supported by this storage.")

    def path(self, name):
        raise NotImplementedError("Cloudinary images do not have local filesystem paths.")

    def _resource(self, name):
        self._credentials()
        _, _, _, public_id, _ = self._asset(name)
        try:
            return cloudinary.api.resource(
                public_id,
                resource_type="image",
                type="upload",
                timeout=self.request_timeout_seconds,
            )
        except Exception as exc:
            self._log_remote_failure("resource", exc)
            raise CloudinaryStorageError(
                "Cloudinary could not retrieve image information."
            ) from None

    def _resource_time(self, name):
        resource = self._resource(name)
        value = resource.get("created_at")
        parsed = parse_datetime(value) if value else None
        if parsed is None:
            raise CloudinaryStorageError(
                "Cloudinary did not return the image timestamp."
            )
        if settings.USE_TZ and parsed.tzinfo is None:
            from django.utils import timezone

            parsed = timezone.make_aware(parsed)
        return parsed
