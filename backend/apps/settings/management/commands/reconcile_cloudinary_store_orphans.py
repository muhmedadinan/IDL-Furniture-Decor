"""Safely detect and optionally remove orphaned Cloudinary store logo assets.

Concurrency limitation:
    A database reference check followed by a Cloudinary destroy call is NOT
    atomic. UUID-based immutable asset paths and the required minimum grace
    period substantially reduce race risk, but cannot mathematically eliminate
    every concurrent timing window. Always run in default dry-run mode first.
"""

import hashlib
import logging
from datetime import timedelta
from io import StringIO

import cloudinary.api
import cloudinary.uploader
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.invoices.models import OrderInvoice
from apps.settings.models import StoreConfiguration
from common.storage import CloudinaryImageStorage


logger = logging.getLogger(__name__)

STORE_IMAGES_PREFIX = f"{CloudinaryImageStorage.store_folder}/"
MAX_CLOUDINARY_PAGE_SIZE = 500
DEFAULT_MIN_AGE_HOURS = 24
DEFAULT_BATCH_SIZE = 100
DEFAULT_MAX_DELETES = 50
DEFAULT_TIMEOUT_SECONDS = 15


class Command(BaseCommand):
    help = (
        "Scan idl-furniture/store-images/ for orphaned Cloudinary assets "
        "(dry-run by default; pass --delete to remove eligible orphans). "
        "Protects all StoreConfiguration.store_logo rows and every historical "
        "OrderInvoice.seller_snapshot['store_logo_name'] reference. "
        "Note: DB recheck followed by remote deletion is not atomic; UUID asset "
        "paths and the minimum grace period reduce, but cannot eliminate, race risk. "
        "In the summary output, skipped_unknown_age also counts malformed or "
        "out-of-scope Cloudinary resources rejected during scanning."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--delete",
            action="store_true",
            help="Explicitly delete eligible orphaned store logo images (dry-run when omitted).",
        )
        parser.add_argument(
            "--min-age-hours",
            type=int,
            default=DEFAULT_MIN_AGE_HOURS,
            help="Minimum asset age in hours before deletion eligibility (default: 24, minimum: 1).",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=DEFAULT_BATCH_SIZE,
            help="Cloudinary Admin API page size (default: 100, range: 1-500).",
        )
        parser.add_argument(
            "--max-deletes",
            type=int,
            default=DEFAULT_MAX_DELETES,
            help="Maximum number of deletion attempts per --delete run (default: 50).",
        )
        parser.add_argument(
            "--timeout",
            type=int,
            default=DEFAULT_TIMEOUT_SECONDS,
            help="Timeout in seconds for Cloudinary API calls (default: 15).",
        )

    @staticmethod
    def _asset_label(public_id):
        return hashlib.sha256(str(public_id).encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _validate_options(options):
        if options["min_age_hours"] < 1:
            raise CommandError("--min-age-hours must be at least 1.")
        if options["batch_size"] < 1 or options["batch_size"] > MAX_CLOUDINARY_PAGE_SIZE:
            raise CommandError(
                f"--batch-size must be between 1 and {MAX_CLOUDINARY_PAGE_SIZE}."
            )
        if options["max_deletes"] < 1:
            raise CommandError("--max-deletes must be a positive integer.")
        if options["timeout"] < 1:
            raise CommandError("--timeout must be a positive integer.")

    @staticmethod
    def _is_safe_store_public_id(public_id):
        if not isinstance(public_id, str) or not public_id:
            return False
        if not public_id.startswith(STORE_IMAGES_PREFIX):
            return False
        if "\\" in public_id:
            return False
        relative = public_id[len(STORE_IMAGES_PREFIX):]
        parts = relative.split("/")
        # Store logos allow flat paths (store/<file>) as well as nested paths.
        if len(parts) < 1:
            return False
        if any(part in ("", ".", "..") for part in parts):
            return False
        return True

    def _normalize_db_reference(self, storage, raw_name, *, source):
        name = str(raw_name)
        try:
            public_id = storage._asset(name)[3]
        except Exception as exc:
            label = self._asset_label(name)
            logger.error(
                "Store orphan reconciliation aborted: unparseable DB logo reference "
                "(source=%s, asset=%s, exception=%s).",
                source,
                label,
                type(exc).__name__,
            )
            raise CommandError(
                f"Aborted before contacting Cloudinary: found an unparseable "
                f"{source} reference (asset {label})."
            ) from None
        if not self._is_safe_store_public_id(public_id):
            label = self._asset_label(name)
            logger.error(
                "Store orphan reconciliation aborted: DB logo reference outside store prefix "
                "(source=%s, asset=%s).",
                source,
                label,
            )
            raise CommandError(
                f"Aborted before contacting Cloudinary: found a {source} "
                f"reference outside {STORE_IMAGES_PREFIX} (asset {label})."
            )
        return public_id

    def _load_referenced_public_ids(self, storage, batch_size):
        """Return normalized Cloudinary public IDs for ALL store logo references.

        Loads all StoreConfiguration.store_logo rows (without singleton assumptions)
        and all OrderInvoice.seller_snapshot['store_logo_name'] historical snapshots.
        Fails closed (raises CommandError) if any stored reference or snapshot is
        malformed or outside STORE_IMAGES_PREFIX.
        """
        referenced = set()

        config_logos = (
            StoreConfiguration.objects.exclude(store_logo__isnull=True)
            .exclude(store_logo="")
            .values_list("store_logo", flat=True)
            .iterator(chunk_size=batch_size)
        )
        for raw_name in config_logos:
            referenced.add(
                self._normalize_db_reference(
                    storage,
                    raw_name,
                    source="StoreConfiguration.store_logo",
                )
            )

        invoice_snapshots = (
            OrderInvoice.objects.values_list("seller_snapshot", flat=True)
            .iterator(chunk_size=batch_size)
        )
        for snapshot in invoice_snapshots:
            if not isinstance(snapshot, dict):
                logger.error(
                    "Store orphan reconciliation aborted: malformed OrderInvoice.seller_snapshot "
                    "(type=%s).",
                    type(snapshot).__name__,
                )
                raise CommandError(
                    "Aborted before contacting Cloudinary: found a malformed "
                    "OrderInvoice.seller_snapshot value."
                )
            if "store_logo_name" not in snapshot:
                continue
            raw_logo_name = snapshot.get("store_logo_name")
            if raw_logo_name is None or raw_logo_name == "":
                continue
            if not isinstance(raw_logo_name, str):
                logger.error(
                    "Store orphan reconciliation aborted: non-string "
                    "OrderInvoice.seller_snapshot['store_logo_name'] (type=%s).",
                    type(raw_logo_name).__name__,
                )
                raise CommandError(
                    "Aborted before contacting Cloudinary: found a non-string "
                    "OrderInvoice.seller_snapshot['store_logo_name'] value."
                )
            referenced.add(
                self._normalize_db_reference(
                    storage,
                    raw_logo_name,
                    source="OrderInvoice.seller_snapshot['store_logo_name']",
                )
            )

        return referenced

    @classmethod
    def _is_still_referenced(cls, storage, public_id):
        """Recheck both current config and historical invoice snapshots before destroy.

        Not atomic with the remote Cloudinary destroy call; UUID paths and the
        grace period reduce the remaining race window. Fails closed on error.
        """
        relative = public_id[len(STORE_IMAGES_PREFIX):]
        logical_base = f"store/{relative}"
        try:
            config_matches = list(
                StoreConfiguration.objects.filter(
                    Q(store_logo=logical_base)
                    | Q(store_logo__startswith=f"{logical_base}.")
                ).values_list("store_logo", flat=True)
            )
            invoice_snapshots = list(
                OrderInvoice.objects.filter(
                    Q(seller_snapshot__store_logo_name=logical_base)
                    | Q(seller_snapshot__store_logo_name__startswith=f"{logical_base}.")
                ).values_list("seller_snapshot", flat=True)
            )
        except Exception as exc:
            logger.warning(
                "Store orphan reconciliation skipped asset due to DB recheck error "
                "(asset=%s, exception=%s).",
                cls._asset_label(public_id),
                type(exc).__name__,
            )
            return True

        for raw_name in config_matches:
            try:
                normalized = storage._asset(str(raw_name))[3]
            except Exception:
                return True
            if normalized == public_id:
                return True

        for snapshot in invoice_snapshots:
            if not isinstance(snapshot, dict):
                return True
            raw_logo_name = snapshot.get("store_logo_name")
            if not isinstance(raw_logo_name, str):
                return True
            try:
                normalized = storage._asset(raw_logo_name)[3]
            except Exception:
                return True
            if normalized == public_id:
                return True

        return False

    @classmethod
    def _is_valid_store_resource(cls, resource):
        if not isinstance(resource, dict):
            return None
        public_id = resource.get("public_id")
        if not cls._is_safe_store_public_id(public_id):
            return None
        if resource.get("resource_type") != "image":
            return None
        if resource.get("type") != "upload":
            return None
        return public_id

    def _scan_resources(self, *, batch_size, timeout, cutoff, referenced, stats):
        """Scan all pages under STORE_IMAGES_PREFIX; fail closed on errors."""
        candidates = []
        seen_cursors = set()
        next_cursor = None

        while True:
            request_kwargs = {
                "resource_type": "image",
                "type": "upload",
                "prefix": STORE_IMAGES_PREFIX,
                "max_results": batch_size,
                "timeout": timeout,
            }
            if next_cursor is not None:
                request_kwargs["next_cursor"] = next_cursor

            try:
                response = cloudinary.api.resources(**request_kwargs)
            except Exception as exc:
                stats["truncated_by_error"] = True
                logger.error(
                    "Store orphan reconciliation scan failed during pagination "
                    "(page=%s, exception=%s).",
                    stats["pages"] + 1,
                    type(exc).__name__,
                )
                break

            stats["pages"] += 1
            if not isinstance(response, dict) or not isinstance(
                response.get("resources"), list
            ):
                stats["truncated_by_error"] = True
                logger.error(
                    "Store orphan reconciliation scan received malformed page response "
                    "(page=%s).",
                    stats["pages"],
                )
                break

            for resource in response["resources"]:
                stats["scanned"] += 1
                public_id = self._is_valid_store_resource(resource)
                if public_id is None:
                    stats["skipped_unknown_age"] += 1
                    continue

                if public_id in referenced:
                    stats["referenced"] += 1
                    continue

                raw_created_at = resource.get("created_at")
                created_at = (
                    parse_datetime(raw_created_at)
                    if isinstance(raw_created_at, str)
                    else None
                )
                if created_at is None or created_at.tzinfo is None:
                    stats["skipped_unknown_age"] += 1
                    continue

                if created_at >= cutoff:
                    stats["skipped_recent"] += 1
                    continue

                candidates.append(public_id)

            cursor = response.get("next_cursor")
            if cursor is None:
                break
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                stats["truncated_by_error"] = True
                logger.error(
                    "Store orphan reconciliation detected invalid or repeated pagination "
                    "cursor (page=%s).",
                    stats["pages"],
                )
                break
            seen_cursors.add(cursor)
            next_cursor = cursor

        unique_candidates = list(dict.fromkeys(candidates))
        stats["candidates"] = len(unique_candidates)
        return unique_candidates

    def _format_summary(self, stats, *, delete_mode):
        mode = "DELETE" if delete_mode else "DRY-RUN"
        buffer = StringIO()
        buffer.write(f"Cloudinary store orphan reconciliation ({mode}):\n")
        # Note: skipped_unknown_age also includes malformed or out-of-scope
        # Cloudinary resources rejected during scanning.
        for key in (
            "scanned",
            "referenced",
            "skipped_recent",
            "skipped_unknown_age",
            "candidates",
            "deleted",
            "skipped_recheck",
            "failed",
            "pages",
            "stopped_at_limit",
            "truncated_by_error",
        ):
            buffer.write(f"  {key}={stats[key]}\n")
        return buffer.getvalue().rstrip("\n")

    def handle(self, *args, **options):
        self._validate_options(options)

        delete_mode = options["delete"]
        batch_size = options["batch_size"]
        max_deletes = options["max_deletes"]
        timeout = options["timeout"]
        cutoff = timezone.now() - timedelta(hours=options["min_age_hours"])

        stats = {
            "scanned": 0,
            "referenced": 0,
            "skipped_recent": 0,
            "skipped_unknown_age": 0,
            "candidates": 0,
            "deleted": 0,
            "skipped_recheck": 0,
            "failed": 0,
            "pages": 0,
            "stopped_at_limit": False,
            "truncated_by_error": False,
        }

        storage = CloudinaryImageStorage()
        # Validate and normalize ALL DB references before touching Cloudinary.
        referenced = self._load_referenced_public_ids(storage, batch_size)
        storage._credentials()

        candidates = self._scan_resources(
            batch_size=batch_size,
            timeout=timeout,
            cutoff=cutoff,
            referenced=referenced,
            stats=stats,
        )

        if stats["truncated_by_error"]:
            self.stdout.write(self._format_summary(stats, delete_mode=delete_mode))
            raise CommandError(
                "Store orphan reconciliation scan was incomplete; no deletions were performed."
            )

        if delete_mode:
            attempts = 0
            for public_id in candidates:
                if attempts >= max_deletes:
                    stats["stopped_at_limit"] = True
                    break

                # Defense in depth: never delete unsafe or out-of-scope public IDs.
                if not self._is_safe_store_public_id(public_id):
                    stats["skipped_unknown_age"] += 1
                    continue

                if self._is_still_referenced(storage, public_id):
                    stats["skipped_recheck"] += 1
                    continue

                attempts += 1
                label = self._asset_label(public_id)
                try:
                    result = cloudinary.uploader.destroy(
                        public_id,
                        resource_type="image",
                        type="upload",
                        invalidate=True,
                        timeout=timeout,
                    )
                except Exception as exc:
                    stats["failed"] += 1
                    logger.warning(
                        "Store orphan reconciliation delete failed (asset=%s, exception=%s).",
                        label,
                        type(exc).__name__,
                    )
                    continue

                if not isinstance(result, dict) or result.get("result") not in (
                    "ok",
                    "not found",
                ):
                    stats["failed"] += 1
                    logger.warning(
                        "Store orphan reconciliation delete returned unexpected result "
                        "(asset=%s).",
                        label,
                    )
                    continue

                stats["deleted"] += 1
                logger.info("Store orphan reconciliation deleted asset (asset=%s).", label)

        self.stdout.write(self._format_summary(stats, delete_mode=delete_mode))
