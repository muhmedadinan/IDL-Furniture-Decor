import os
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from apps.category.models import Category
from apps.products.models import Product, ProductImage


PREFIX = "idl-furniture/product-images/"


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _resource(public_id, created_at, *, resource_type="image", delivery_type="upload"):
    data = {
        "public_id": public_id,
        "resource_type": resource_type,
        "created_at": created_at,
    }
    if delivery_type is not None:
        data["type"] = delivery_type
    return data


class ReconcileCloudinaryOrphansCommandTests(TestCase):
    def setUp(self):
        env_patcher = patch.dict(os.environ, {
            "CLOUDINARY_CLOUD_NAME": "test-cloud",
            "CLOUDINARY_API_KEY": "test-key",
            "CLOUDINARY_API_SECRET": "test-secret",
        })
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

        self.category = Category.objects.create(name="Reconcile Category")
        self.product = Product.objects.create(
            name="Reconcile Table",
            price=Decimal("100.00"),
            category=self.category,
        )
        self.old_ts = _iso(timezone.now() - timedelta(hours=48))
        self.recent_ts = _iso(timezone.now() - timedelta(hours=2))

    def _create_image_row(self, logical_name, *, product=None, sort_order=0):
        image = ProductImage(product=product or self.product, sort_order=sort_order)
        image.image.name = logical_name
        image.image._committed = True
        image.save(force_insert=True)
        return image

    def _run(self, *args, **kwargs):
        stdout = StringIO()
        call_command("reconcile_cloudinary_orphans", *args, stdout=stdout, **kwargs)
        return stdout.getvalue()

    def test_dry_run_default_never_calls_destroy(self):
        orphan = f"{PREFIX}product_1/orphan_a"
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": [_resource(orphan, self.old_ts)]},
            ) as resources_mock,
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run()

        destroy_mock.assert_not_called()
        resources_mock.assert_called_once_with(
            resource_type="image",
            type="upload",
            prefix=PREFIX,
            max_results=100,
            timeout=15,
        )
        self.assertIn("(DRY-RUN)", output)
        self.assertIn("candidates=1", output)
        self.assertIn("deleted=0", output)

    def test_delete_removes_only_old_unreferenced_assets(self):
        kept_name = f"product_images/product_{self.product.pk}/kept_img.webp"
        self._create_image_row(kept_name)
        kept_pid = f"{PREFIX}product_{self.product.pk}/kept_img"
        orphan_pid = f"{PREFIX}product_{self.product.pk}/orphan_img"

        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(kept_pid, self.old_ts),
                    _resource(orphan_pid, self.old_ts),
                ]},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
                return_value={"result": "ok"},
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_called_once_with(
            orphan_pid,
            resource_type="image",
            type="upload",
            invalidate=True,
            timeout=15,
        )
        self.assertIn("referenced=1", output)
        self.assertIn("candidates=1", output)
        self.assertIn("deleted=1", output)

    def test_soft_deleted_product_references_are_preserved(self):
        self._create_image_row(f"product_images/product_{self.product.pk}/deleted_prod.jpg")
        self.product.delete()
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_deleted)

        kept_pid = f"{PREFIX}product_{self.product.pk}/deleted_prod"
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": [_resource(kept_pid, self.old_ts)]},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("referenced=1", output)
        self.assertIn("candidates=0", output)

    def test_phase1_and_phase2_storage_paths_normalize_correctly(self):
        batch_id = "a" * 32
        img1 = "b" * 32
        img2 = "c" * 32
        self._create_image_row(f"product_images/batch_{batch_id}/{img1}.jpg", sort_order=0)
        self._create_image_row(f"product_images/product_{self.product.pk}/{img2}.png", sort_order=1)

        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(f"{PREFIX}batch_{batch_id}/{img1}", self.old_ts),
                    _resource(f"{PREFIX}product_{self.product.pk}/{img2}", self.old_ts),
                ]},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("referenced=2", output)
        self.assertIn("candidates=0", output)

    def test_recent_assets_are_skipped(self):
        recent_pid = f"{PREFIX}product_1/recent_orphan"
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": [_resource(recent_pid, self.recent_ts)]},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete", "--min-age-hours", "24")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_recent=1", output)
        self.assertIn("candidates=0", output)

    def test_missing_and_malformed_created_at_are_skipped(self):
        resources = [
            {"public_id": f"{PREFIX}product_1/missing_ts", "resource_type": "image", "type": "upload"},
            _resource(f"{PREFIX}product_1/bad_ts", "not-a-timestamp"),
            _resource(f"{PREFIX}product_1/naive_ts", "2020-01-01T00:00:00"),
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": resources},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_unknown_age=3", output)
        self.assertIn("candidates=0", output)

    def test_unparseable_db_reference_aborts_before_deletion(self):
        self._create_image_row("unexpected/legacy_file.jpg")
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
            ) as resources_mock,
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            with self.assertRaises(CommandError):
                self._run("--delete")

        resources_mock.assert_not_called()
        destroy_mock.assert_not_called()

    def test_multi_page_pagination_follows_next_cursor(self):
        pid1 = f"{PREFIX}product_1/page1_orphan"
        pid2 = f"{PREFIX}product_1/page2_orphan"
        pages = [
            {"resources": [_resource(pid1, self.old_ts)], "next_cursor": "cursor-2"},
            {"resources": [_resource(pid2, self.old_ts)]},
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                side_effect=pages,
            ) as resources_mock,
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
                return_value={"result": "ok"},
            ) as destroy_mock,
        ):
            output = self._run("--delete", "--batch-size", "1")

        self.assertEqual(resources_mock.call_count, 2)
        self.assertEqual(resources_mock.call_args_list[1].kwargs["next_cursor"], "cursor-2")
        self.assertEqual([c.args[0] for c in destroy_mock.call_args_list], [pid1, pid2])
        self.assertIn("pages=2", output)
        self.assertIn("deleted=2", output)

    def test_repeated_cursor_detection_fails_safely_without_deleting(self):
        pid1 = f"{PREFIX}product_1/loop_orphan"
        pages = [
            {"resources": [_resource(pid1, self.old_ts)], "next_cursor": "cursor-loop"},
            {"resources": [_resource(pid1, self.old_ts)], "next_cursor": "cursor-loop"},
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                side_effect=pages,
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            with self.assertRaises(CommandError):
                self._run("--delete")

        destroy_mock.assert_not_called()

    def test_max_deletes_limit_is_enforced(self):
        resources = [
            _resource(f"{PREFIX}product_1/orphan_{i}", self.old_ts)
            for i in range(4)
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": resources},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
                return_value={"result": "ok"},
            ) as destroy_mock,
        ):
            output = self._run("--delete", "--max-deletes", "2")

        self.assertEqual(destroy_mock.call_count, 2)
        self.assertIn("candidates=4", output)
        self.assertIn("deleted=2", output)
        self.assertIn("stopped_at_limit=True", output)

    def test_new_db_reference_before_deletion_skips_destroy(self):
        pid = f"{PREFIX}product_{self.product.pk}/race_asset"

        def create_row_during_scan(**kwargs):
            self._create_image_row(f"product_images/product_{self.product.pk}/race_asset.jpg")
            return {"resources": [_resource(pid, self.old_ts)]}

        # Populate the initial reference set BEFORE the new row is inserted
        # by returning it on the scan call after initial load completes.
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                side_effect=create_row_during_scan,
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("candidates=1", output)
        self.assertIn("skipped_recheck=1", output)
        self.assertIn("deleted=0", output)

    def test_single_destroy_failure_does_not_stop_subsequent_candidates(self):
        pid1 = f"{PREFIX}product_1/fail_first"
        pid2 = f"{PREFIX}product_1/succeed_second"

        def destroy_side_effect(public_id, **kwargs):
            if public_id == pid1:
                raise RuntimeError("secret-sdk-failure-detail")
            return {"result": "ok"}

        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(pid1, self.old_ts),
                    _resource(pid2, self.old_ts),
                ]},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
                side_effect=destroy_side_effect,
            ) as destroy_mock,
            self.assertLogs(
                "apps.products.management.commands.reconcile_cloudinary_orphans",
                level="WARNING",
            ) as logs,
        ):
            output = self._run("--delete")

        self.assertEqual([c.args[0] for c in destroy_mock.call_args_list], [pid1, pid2])
        self.assertIn("deleted=1", output)
        self.assertIn("failed=1", output)
        combined = " ".join(logs.output)
        self.assertIn("RuntimeError", combined)
        self.assertNotIn("secret-sdk-failure-detail", combined)

    def test_invalid_arguments_rejected_before_cloudinary_access(self):
        invalid_invocations = [
            ("--min-age-hours", "0"),
            ("--batch-size", "0"),
            ("--batch-size", "501"),
            ("--max-deletes", "0"),
            ("--timeout", "0"),
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
            ) as resources_mock,
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            for args in invalid_invocations:
                with self.subTest(args=args), self.assertRaises(CommandError):
                    self._run(*args)

        resources_mock.assert_not_called()
        destroy_mock.assert_not_called()

    def test_malformed_cloudinary_resource_metadata_fails_closed(self):
        resources = [
            "not-a-dict",
            {"resource_type": "image", "type": "upload", "created_at": self.old_ts},
            _resource("idl-furniture/profile-images/wrong_folder", self.old_ts),
            _resource("idl-furniture/store-images/wrong_folder", self.old_ts),
            _resource(f"{PREFIX}product_1/wrong_rtype", self.old_ts, resource_type="raw"),
            _resource(f"{PREFIX}product_1/wrong_dtype", self.old_ts, delivery_type="authenticated"),
            _resource(f"{PREFIX}product_1/missing_dtype", self.old_ts, delivery_type=None),
            {
                "public_id": f"{PREFIX}product_1/none_dtype",
                "resource_type": "image",
                "type": None,
                "created_at": self.old_ts,
            },
            _resource(f"{PREFIX}product_1/empty_dtype", self.old_ts, delivery_type=""),
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": resources},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_unknown_age=9", output)
        self.assertIn("candidates=0", output)

    def test_unsafe_public_id_paths_are_rejected(self):
        resources = [
            _resource(f"{PREFIX}../profile-images/foo", self.old_ts),
            _resource(f"{PREFIX}product_1/./abc", self.old_ts),
            _resource(f"{PREFIX}product_1\\bad", self.old_ts),
            _resource(f"{PREFIX}product_1//abc", self.old_ts),
            _resource(f"{PREFIX}product_1/", self.old_ts),
            _resource(PREFIX, self.old_ts),
            _resource(f"{PREFIX}only_one_segment", self.old_ts),
            _resource("", self.old_ts),
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.api.resources",
                return_value={"resources": resources},
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_unknown_age=8", output)
        self.assertIn("candidates=0", output)

    def test_delete_recheck_skips_unsafe_public_id(self):
        unsafe_ids = [
            f"{PREFIX}../profile-images/foo",
            f"{PREFIX}product_1\\bad",
            f"{PREFIX}only_one_segment",
        ]
        with (
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.Command._scan_resources",
                return_value=unsafe_ids,
            ),
            patch(
                "apps.products.management.commands.reconcile_cloudinary_orphans.cloudinary.uploader.destroy",
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_unknown_age=3", output)
        self.assertIn("deleted=0", output)
