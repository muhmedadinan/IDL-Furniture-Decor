import hashlib
import os
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import TestCase
from django.utils import timezone

from apps.addresses.models import Address
from apps.auth.models import User
from apps.category.models import Category
from apps.invoices.services import get_or_issue_invoice_for_customer
from apps.orders.models import CommerceConfiguration
from apps.orders.services import create_cod_order_with_items
from apps.products.models import Product
from apps.settings.models import StoreConfiguration


PREFIX = "idl-furniture/store-images/"
CMD_MODULE = "apps.settings.management.commands.reconcile_cloudinary_store_orphans"
VALID_GSTIN = "29ABCDE1234F1Z5"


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


class ReconcileCloudinaryStoreOrphansCommandTests(TestCase):
    def setUp(self):
        env_patcher = patch.dict(os.environ, {
            "CLOUDINARY_CLOUD_NAME": "test-cloud",
            "CLOUDINARY_API_KEY": "test-key",
            "CLOUDINARY_API_SECRET": "test-secret",
        })
        env_patcher.start()
        self.addCleanup(env_patcher.stop)

        self.old_ts = _iso(timezone.now() - timedelta(hours=48))
        self.recent_ts = _iso(timezone.now() - timedelta(hours=2))

    def _create_store_config(self, logo_name=""):
        config = StoreConfiguration(
            pk=StoreConfiguration.SINGLETON_PK,
            store_name="IDL Furniture & Decor",
            address_line_1="100 Feet Road",
            city="Bengaluru",
            state="Karnataka",
            postal_code="560038",
            country="India",
            phone="9876543210",
            email="billing@idlfurniture.example",
            gstin=VALID_GSTIN,
            invoice_prefix="IDL",
        )
        if logo_name:
            config.store_logo.name = logo_name
            config.store_logo._committed = True
        config.save()
        return config

    def _issue_invoice(self, suffix="1"):
        customer = User.objects.create_user(
            username=f"store-rec-customer-{suffix}",
            email=f"store-rec-{suffix}@example.com",
            password="SecurePassword123!",
            role="customer",
        )
        CommerceConfiguration.objects.get_or_create(
            pk=CommerceConfiguration.SINGLETON_PK,
            defaults={"shipping_amount_inclusive": Decimal("100.00")},
        )
        category, _ = Category.objects.get_or_create(name="Store Rec Category")
        product = Product.objects.create(
            name=f"Store Rec Chair {suffix}",
            price=Decimal("1000.00"),
            category=category,
            stock_quantity=5,
            maximum_quantity_per_customer=5,
            is_published=True,
        )
        address = Address.objects.create(
            user=customer,
            full_name="Store Buyer",
            phone_number="9876543210",
            address_line_1="10 Archive Street",
            city="Bengaluru",
            state="Karnataka",
            postal_code="560001",
            country="India",
        )
        order = create_cod_order_with_items(
            customer=customer,
            delivery_address=address,
            items=[{"product": product, "quantity": 1}],
            shipping_amount_inclusive=Decimal("100.00"),
        )
        return get_or_issue_invoice_for_customer(order_id=order.pk, customer=customer)

    def _run(self, *args, **kwargs):
        stdout = StringIO()
        call_command("reconcile_cloudinary_store_orphans", *args, stdout=stdout, **kwargs)
        return stdout.getvalue()

    def test_dry_run_default_never_calls_destroy(self):
        orphan = f"{PREFIX}logo_orphan_a"
        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [_resource(orphan, self.old_ts)]},
            ) as resources_mock,
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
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
        kept_stem = "logo_" + ("a" * 32)
        self._create_store_config(f"store/{kept_stem}.png")
        kept_pid = f"{PREFIX}{kept_stem}"
        orphan_pid = f"{PREFIX}logo_" + ("b" * 32)

        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(kept_pid, self.old_ts),
                    _resource(orphan_pid, self.old_ts),
                ]},
            ),
            patch(
                f"{CMD_MODULE}.cloudinary.uploader.destroy",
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

    def test_loads_all_store_configuration_rows_without_singleton_assumption(self):
        logo1 = "store/logo_row_one.png"
        logo2 = "store/logo_row_two.webp"
        qs_mock = MagicMock()
        qs_mock.exclude.return_value = qs_mock
        qs_mock.values_list.return_value = qs_mock
        qs_mock.iterator.return_value = iter([logo1, logo2])

        with (
            patch(f"{CMD_MODULE}.StoreConfiguration.objects.exclude", return_value=qs_mock),
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(f"{PREFIX}logo_row_one", self.old_ts),
                    _resource(f"{PREFIX}logo_row_two", self.old_ts),
                ]},
            ),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("referenced=2", output)
        self.assertIn("candidates=0", output)

    def test_historical_invoice_snapshot_protects_archived_logo_after_clear(self):
        archived_stem = "logo_" + ("c" * 32)
        config = self._create_store_config(f"store/{archived_stem}.png")
        invoice = self._issue_invoice("archived")
        self.assertEqual(invoice.seller_snapshot["store_logo_name"], f"store/{archived_stem}.png")

        # Clear current logo; archived asset remains referenced only by OrderInvoice.
        config.store_logo = None
        config.save()

        archived_pid = f"{PREFIX}{archived_stem}"
        orphan_pid = f"{PREFIX}logo_truly_orphan"
        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(archived_pid, self.old_ts),
                    _resource(orphan_pid, self.old_ts),
                ]},
            ),
            patch(
                f"{CMD_MODULE}.cloudinary.uploader.destroy",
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

    def test_flat_legacy_and_nested_valid_store_paths_normalize_correctly(self):
        uuid_stem = "logo_" + ("1" * 32)
        legacy_stem = "brand-logo"
        nested_stem = "brand/primary_logo"
        qs_mock = MagicMock()
        qs_mock.exclude.return_value = qs_mock
        qs_mock.values_list.return_value = qs_mock
        qs_mock.iterator.return_value = iter([
            f"store/{uuid_stem}.webp",
            f"store/{legacy_stem}.png",
            f"store/{nested_stem}.jpg",
        ])
        orphan_flat = f"{PREFIX}logo_" + ("2" * 32)
        orphan_nested = f"{PREFIX}brand/orphan_logo"

        with (
            patch(f"{CMD_MODULE}.StoreConfiguration.objects.exclude", return_value=qs_mock),
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(f"{PREFIX}{uuid_stem}", self.old_ts),
                    _resource(f"{PREFIX}{legacy_stem}", self.old_ts),
                    _resource(f"{PREFIX}{nested_stem}", self.old_ts),
                    _resource(orphan_flat, self.old_ts),
                    _resource(orphan_nested, self.old_ts),
                ]},
            ),
            patch(
                f"{CMD_MODULE}.cloudinary.uploader.destroy",
                return_value={"result": "ok"},
            ) as destroy_mock,
        ):
            output = self._run("--delete")

        self.assertEqual([c.args[0] for c in destroy_mock.call_args_list], [orphan_flat, orphan_nested])
        self.assertIn("referenced=3", output)
        self.assertIn("candidates=2", output)
        self.assertIn("deleted=2", output)

    def test_recent_missing_malformed_and_naive_timestamps_are_skipped(self):
        resources = [
            _resource(f"{PREFIX}logo_recent", self.recent_ts),
            {"public_id": f"{PREFIX}logo_missing_ts", "resource_type": "image", "type": "upload"},
            _resource(f"{PREFIX}logo_bad_ts", "not-a-timestamp"),
            _resource(f"{PREFIX}logo_naive_ts", "2020-01-01T00:00:00"),
        ]
        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", return_value={"resources": resources}),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete", "--min-age-hours", "24")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_recent=1", output)
        self.assertIn("skipped_unknown_age=3", output)
        self.assertIn("candidates=0", output)

    def test_unparseable_and_wrong_folder_store_config_references_abort(self):
        for bad_name in ("unexpected/legacy_logo.png", "product_images/product_1/abc.jpg"):
            StoreConfiguration.objects.all().delete()
            self._create_store_config(bad_name)
            with (
                self.subTest(bad_name=bad_name),
                patch(f"{CMD_MODULE}.cloudinary.api.resources") as resources_mock,
                patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
            ):
                with self.assertRaises(CommandError):
                    self._run("--delete")
                resources_mock.assert_not_called()
                destroy_mock.assert_not_called()

    def test_malformed_invoice_snapshots_abort_before_cloudinary_access(self):
        bad_snapshots = [
            None,
            ["not-a-dict"],
            {"store_logo_name": 12345},
            {"store_logo_name": "unexpected/logo.png"},
            {"store_logo_name": "profile_images/profile_abc.jpg"},
        ]
        for snapshot in bad_snapshots:
            qs_mock = MagicMock()
            qs_mock.iterator.return_value = iter([snapshot])
            with (
                self.subTest(snapshot=snapshot),
                patch(f"{CMD_MODULE}.OrderInvoice.objects.values_list", return_value=qs_mock),
                patch(f"{CMD_MODULE}.cloudinary.api.resources") as resources_mock,
                patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
            ):
                with self.assertRaises(CommandError):
                    self._run("--delete")
                resources_mock.assert_not_called()
                destroy_mock.assert_not_called()

        # Missing, None, and empty store_logo_name values are allowed.
        ok_qs = MagicMock()
        ok_qs.iterator.return_value = iter([{}, {"store_logo_name": None}, {"store_logo_name": ""}])
        with (
            patch(f"{CMD_MODULE}.OrderInvoice.objects.values_list", return_value=ok_qs),
            patch(f"{CMD_MODULE}.cloudinary.api.resources", return_value={"resources": []}),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")
        destroy_mock.assert_not_called()
        self.assertIn("scanned=0", output)

    def test_multi_page_pagination_follows_next_cursor(self):
        pid1 = f"{PREFIX}logo_page1"
        pid2 = f"{PREFIX}logo_page2"
        pages = [
            {"resources": [_resource(pid1, self.old_ts)], "next_cursor": "cursor-2"},
            {"resources": [_resource(pid2, self.old_ts)]},
        ]
        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", side_effect=pages) as resources_mock,
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy", return_value={"result": "ok"}) as destroy_mock,
        ):
            output = self._run("--delete", "--batch-size", "1")

        self.assertEqual(resources_mock.call_count, 2)
        self.assertEqual(resources_mock.call_args_list[1].kwargs["next_cursor"], "cursor-2")
        self.assertEqual([c.args[0] for c in destroy_mock.call_args_list], [pid1, pid2])
        self.assertIn("pages=2", output)
        self.assertIn("deleted=2", output)

    def test_repeated_invalid_cursor_and_api_errors_fail_closed(self):
        pid1 = f"{PREFIX}logo_loop"
        cases = [
            [
                {"resources": [_resource(pid1, self.old_ts)], "next_cursor": "loop"},
                {"resources": [_resource(pid1, self.old_ts)], "next_cursor": "loop"},
            ],
            [{"resources": [_resource(pid1, self.old_ts)], "next_cursor": ""}],
            [{"resources": "not-a-list"}],
            RuntimeError("cloudinary-secret-detail"),
        ]
        for side_effect in cases:
            with (
                self.subTest(side_effect=type(side_effect).__name__),
                patch(f"{CMD_MODULE}.cloudinary.api.resources", side_effect=side_effect if isinstance(side_effect, list) else [side_effect]),
                patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
            ):
                stdout = StringIO()
                with self.assertRaises(CommandError):
                    call_command("reconcile_cloudinary_store_orphans", "--delete", stdout=stdout)
                destroy_mock.assert_not_called()
                self.assertIn("truncated_by_error=True", stdout.getvalue())

    def test_max_deletes_counts_both_success_and_failure_attempts(self):
        pids = [f"{PREFIX}logo_orphan_{i}" for i in range(4)]

        def destroy_side_effect(public_id, **kwargs):
            if public_id == pids[0]:
                raise RuntimeError("secret-destroy-error")
            return {"result": "ok"}

        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [_resource(p, self.old_ts) for p in pids]},
            ),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy", side_effect=destroy_side_effect) as destroy_mock,
            self.assertLogs(CMD_MODULE, level="WARNING") as logs,
        ):
            output = self._run("--delete", "--max-deletes", "2")

        self.assertEqual([c.args[0] for c in destroy_mock.call_args_list], pids[:2])
        self.assertIn("candidates=4", output)
        self.assertIn("deleted=1", output)
        self.assertIn("failed=1", output)
        self.assertIn("stopped_at_limit=True", output)
        expected_label = hashlib.sha256(pids[0].encode("utf-8")).hexdigest()[:12]
        combined = " ".join(logs.output)
        self.assertIn(expected_label, combined)
        self.assertIn("RuntimeError", combined)
        self.assertNotIn("secret-destroy-error", combined)
        self.assertNotIn(pids[0], combined)

    def test_new_config_or_invoice_reference_before_delete_skips_destroy(self):
        # Case 1: New StoreConfiguration reference created during scan.
        stem1 = "logo_race_config"
        pid1 = f"{PREFIX}{stem1}"

        def create_config_during_scan(**kwargs):
            self._create_store_config(f"store/{stem1}.png")
            return {"resources": [_resource(pid1, self.old_ts)]}

        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", side_effect=create_config_during_scan),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output1 = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_recheck=1", output1)
        self.assertIn("deleted=0", output1)

        # Case 2: New OrderInvoice snapshot created during scan.
        stem2 = "logo_race_invoice"
        pid2 = f"{PREFIX}{stem2}"

        def create_invoice_during_scan(**kwargs):
            config = StoreConfiguration.objects.get(pk=StoreConfiguration.SINGLETON_PK)
            config.store_logo.name = f"store/{stem2}.png"
            config.store_logo._committed = True
            config.save()
            self._issue_invoice("race")
            config.store_logo = None
            config.save()
            return {"resources": [_resource(pid2, self.old_ts)]}

        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", side_effect=create_invoice_during_scan),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output2 = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_recheck=1", output2)
        self.assertIn("deleted=0", output2)

    def test_recheck_db_error_fails_closed_and_logs_sanitized(self):
        pid = f"{PREFIX}logo_recheck_fail"
        expected_label = hashlib.sha256(pid.encode("utf-8")).hexdigest()[:12]

        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [_resource(pid, self.old_ts)]},
            ),
            patch(f"{CMD_MODULE}.OrderInvoice.objects.filter", side_effect=DatabaseError("db-secret-detail")),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
            self.assertLogs(CMD_MODULE, level="WARNING") as logs,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_recheck=1", output)
        self.assertIn("deleted=0", output)
        combined = " ".join(logs.output)
        self.assertIn(expected_label, combined)
        self.assertIn("DatabaseError", combined)
        self.assertNotIn("db-secret-detail", combined)
        self.assertNotIn(pid, combined)

    def test_unexpected_destroy_result_counts_as_failed_and_continues(self):
        pid1 = f"{PREFIX}logo_weird"
        pid2 = f"{PREFIX}logo_ok"

        def destroy_side_effect(public_id, **kwargs):
            if public_id == pid1:
                return {"result": "denied"}
            return {"result": "ok"}

        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [_resource(pid1, self.old_ts), _resource(pid2, self.old_ts)]},
            ),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy", side_effect=destroy_side_effect) as destroy_mock,
            self.assertLogs(CMD_MODULE, level="WARNING") as logs,
        ):
            output = self._run("--delete")

        self.assertEqual([c.args[0] for c in destroy_mock.call_args_list], [pid1, pid2])
        self.assertIn("deleted=1", output)
        self.assertIn("failed=1", output)
        self.assertNotIn(pid1, " ".join(logs.output))

    def test_invalid_arguments_rejected_before_db_or_cloudinary_access(self):
        invalid_invocations = [
            ("--min-age-hours", "0"),
            ("--batch-size", "0"),
            ("--batch-size", "501"),
            ("--max-deletes", "0"),
            ("--timeout", "0"),
        ]
        with (
            patch(f"{CMD_MODULE}.StoreConfiguration.objects.exclude") as cfg_mock,
            patch(f"{CMD_MODULE}.OrderInvoice.objects.values_list") as inv_mock,
            patch(f"{CMD_MODULE}.cloudinary.api.resources") as resources_mock,
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            for args in invalid_invocations:
                with self.subTest(args=args), self.assertRaises(CommandError):
                    self._run(*args)

        cfg_mock.assert_not_called()
        inv_mock.assert_not_called()
        resources_mock.assert_not_called()
        destroy_mock.assert_not_called()

    def test_malformed_metadata_and_unsafe_public_ids_fail_closed(self):
        resources = [
            "not-a-dict",
            {"resource_type": "image", "type": "upload", "created_at": self.old_ts},
            _resource("idl-furniture/product-images/product_1/wrong_folder", self.old_ts),
            _resource("idl-furniture/profile-images/profile_wrong_folder", self.old_ts),
            _resource(f"{PREFIX}wrong_rtype", self.old_ts, resource_type="raw"),
            _resource(f"{PREFIX}wrong_dtype", self.old_ts, delivery_type="authenticated"),
            _resource(f"{PREFIX}missing_dtype", self.old_ts, delivery_type=None),
            {"public_id": f"{PREFIX}none_dtype", "resource_type": "image", "type": None, "created_at": self.old_ts},
            _resource(f"{PREFIX}empty_dtype", self.old_ts, delivery_type=""),
            _resource(f"{PREFIX}../product-images/foo", self.old_ts),
            _resource(f"{PREFIX}./abc", self.old_ts),
            _resource(f"{PREFIX}dir\\bad", self.old_ts),
            _resource(f"{PREFIX}dir//abc", self.old_ts),
            _resource(f"{PREFIX}trailing/", self.old_ts),
            _resource(PREFIX, self.old_ts),
            _resource("", self.old_ts),
        ]
        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", return_value={"resources": resources}),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn(f"skipped_unknown_age={len(resources)}", output)
        self.assertIn("candidates=0", output)

    def test_delete_recheck_skips_unsafe_public_id(self):
        unsafe_ids = [
            f"{PREFIX}../product-images/foo",
            f"{PREFIX}dir\\bad",
            "idl-furniture/profile-images/profile_abc",
            PREFIX,
        ]
        with (
            patch(f"{CMD_MODULE}.Command._scan_resources", return_value=unsafe_ids),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_unknown_age=4", output)
        self.assertIn("deleted=0", output)
