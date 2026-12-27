"""Copy existing local images with resumable Cloudinary verification."""

import hashlib
import logging
from pathlib import Path, PurePosixPath

import cloudinary.api
import cloudinary.uploader
from cloudinary.exceptions import AlreadyExists, NotFound
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.auth.models import User
from apps.products.models import ProductImage
from common.storage import CloudinaryImageStorage


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Copy referenced local profile and product images to Cloudinary."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Inspect local references without contacting or changing Cloudinary.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="Database iterator chunk size (default: 100).",
        )

    def _iter_referenced_names(self, batch_size):
        yield from (
            User.objects.exclude(profile_image__isnull=True)
            .exclude(profile_image="")
            .values_list("profile_image", flat=True)
            .iterator(chunk_size=batch_size)
        )
        # Deliberately include images whose products are soft-deleted.
        yield from (
            ProductImage.objects.exclude(image__isnull=True)
            .exclude(image="")
            .values_list("image", flat=True)
            .iterator(chunk_size=batch_size)
        )

    @staticmethod
    def _asset_label(name):
        return hashlib.sha256(name.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _local_file(name):
        media_root = Path(settings.MEDIA_ROOT).resolve()
        relative_path = PurePosixPath(name)
        if relative_path.is_absolute() or any(
            part in ("", ".", "..") for part in relative_path.parts
        ):
            raise ValueError("The stored image name is not a safe relative path.")

        local_path = (media_root / Path(*relative_path.parts)).resolve(strict=True)
        try:
            local_path.relative_to(media_root)
        except ValueError as exc:
            raise ValueError("The stored image path is outside MEDIA_ROOT.") from exc
        if not local_path.is_file():
            raise FileNotFoundError("The referenced local image is not a file.")
        return local_path

    @staticmethod
    def _verify_resource(resource, public_id):
        return (
            isinstance(resource, dict)
            and resource.get("public_id") == public_id
            and resource.get("resource_type") == "image"
        )

    @staticmethod
    def _log_failure(operation, exc=None):
        # Never include SDK response text, URLs, filenames, or credentials in logs.
        logger.error(
            "Cloudinary image migration %s failed (exception=%s).",
            operation,
            type(exc).__name__ if exc is not None else "UnexpectedResponse",
        )

    def _get_remote_resource(self, public_id):
        return cloudinary.api.resource(
            public_id,
            resource_type="image",
            type="upload",
        )

    def _verify_remote_resource(self, public_id):
        resource = self._get_remote_resource(public_id)
        if not self._verify_resource(resource, public_id):
            raise ValueError("Remote resource metadata did not match the image.")
        return resource

    def handle(self, *args, **options):
        batch_size = options["batch_size"]
        if batch_size < 1:
            raise CommandError("--batch-size must be a positive integer.")

        referenced_names = [
            str(name)
            for name in self._iter_referenced_names(batch_size)
            if name
        ]
        unique_names = sorted(set(referenced_names))
        duplicates = len(referenced_names) - len(unique_names)
        stats = {
            "uploaded": 0,
            "skipped": 0,
            "would_upload": 0,
            "missing": 0,
            "failed": 0,
        }
        storage = CloudinaryImageStorage()
        dry_run = options["dry_run"]

        self.stdout.write(
            f"Image references: {len(referenced_names)}; "
            f"unique storage names: {len(unique_names)}; duplicates: {duplicates}."
        )

        for name in unique_names:
            label = self._asset_label(name)
            try:
                _, folder, relative_id, public_id, image_format = storage._asset(name)
                local_path = self._local_file(name)
                local_size = local_path.stat().st_size
            except FileNotFoundError:
                stats["missing"] += 1
                stats["failed"] += 1
                self.stderr.write(f"Missing local image (asset {label}).")
                continue
            except Exception as exc:
                stats["failed"] += 1
                self._log_failure("local-path inspection", exc)
                self.stderr.write(f"Invalid local image reference (asset {label}).")
                continue

            if dry_run:
                stats["would_upload"] += 1
                self.stdout.write(
                    f"Would upload asset {label}: {public_id} ({local_size} bytes)."
                )
                continue

            try:
                storage._credentials()
                try:
                    remote = self._get_remote_resource(public_id)
                except NotFound:
                    remote = None
                except Exception as exc:
                    stats["failed"] += 1
                    self._log_failure("remote existence check", exc)
                    self.stderr.write(
                        f"Could not check remote asset {label}; local file retained."
                    )
                    continue

                if remote is not None:
                    if self._verify_resource(remote, public_id):
                        stats["skipped"] += 1
                        self.stdout.write(f"Verified remote asset {label}; skipped upload.")
                    else:
                        stats["failed"] += 1
                        self._log_failure("existing-resource verification")
                        self.stderr.write(
                            f"Remote asset verification failed for {label}; local file retained."
                        )
                    continue

                try:
                    with local_path.open("rb") as image_file:
                        upload_result = cloudinary.uploader.upload(
                            image_file,
                            folder=folder,
                            public_id=relative_id,
                            resource_type="image",
                            overwrite=False,
                            unique_filename=False,
                            use_filename=False,
                            **({"format": image_format} if image_format else {}),
                        )
                except AlreadyExists:
                    # A concurrent run may have uploaded after the initial
                    # NotFound. Only skip if the resulting asset verifies.
                    try:
                        self._verify_remote_resource(public_id)
                    except Exception as exc:
                        stats["failed"] += 1
                        self._log_failure("post-conflict verification", exc)
                        self.stderr.write(
                            f"Conflicting remote asset {label} could not be verified; "
                            "local file retained."
                        )
                    else:
                        stats["skipped"] += 1
                        self.stdout.write(f"Verified concurrent upload {label}; skipped.")
                    continue
                except Exception as exc:
                    stats["failed"] += 1
                    self._log_failure("upload", exc)
                    self.stderr.write(f"Upload failed for asset {label}; local file retained.")
                    continue

                if not self._verify_resource(upload_result, public_id):
                    stats["failed"] += 1
                    self._log_failure("upload-response verification")
                    self.stderr.write(
                        f"Upload response verification failed for {label}; "
                        "local file retained."
                    )
                    continue

                try:
                    self._verify_remote_resource(public_id)
                except Exception as exc:
                    stats["failed"] += 1
                    self._log_failure("post-upload verification", exc)
                    self.stderr.write(
                        f"Remote verification failed for {label}; local file retained."
                    )
                    continue

                stats["uploaded"] += 1
                self.stdout.write(f"Uploaded and verified asset {label}.")
            except Exception as exc:
                stats["failed"] += 1
                self._log_failure("processing", exc)
                self.stderr.write(f"Could not process asset {label}; local file retained.")

        self.stdout.write(
            "Summary: "
            f"uploaded={stats['uploaded']}, skipped={stats['skipped']}, "
            f"would_upload={stats['would_upload']}, missing={stats['missing']}, "
            f"failed={stats['failed']}."
        )
        if dry_run:
            self.stdout.write(
                "Dry run did not contact Cloudinary; remote asset existence was not checked."
            )
        if stats["failed"]:
            raise CommandError(
                f"Image migration completed with {stats['failed']} failure(s). "
                "Local originals were retained."
            )
