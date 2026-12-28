import hashlib
import os
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import TestCase
from django.utils import timezone


User = get_user_model()
PREFIX = "idl-furniture/profile-images/"
CMD_MODULE = "apps.profile.management.commands.reconcile_cloudinary_profile_orphans"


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


class ReconcileCloudinaryProfileOrphansCommandTests(TestCase):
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
        self.user_counter = 0

    def _create_user(self, *, image_name=None, is_active=True, is_blocked=False, role="customer", is_superuser=False):
        self.user_counter += 1
        idx = self.user_counter
        user = User.objects.create_user(
            username=f"profile-rec-user-{idx}",
            email=f"profile-rec-{idx}@example.com",
            password="SecurePassword123!",
            is_active=is_active,
            is_blocked=is_blocked,
            role=role,
            is_superuser=is_superuser,
            is_staff=is_superuser,
        )
        if image_name:
            user.profile_image.name = image_name
            user.profile_image._committed = True
            user.save(update_fields=["profile_image"])
        return user

    def _run(self, *args, **kwargs):
        stdout = StringIO()
        call_command("reconcile_cloudinary_profile_orphans", *args, stdout=stdout, **kwargs)
        return stdout.getvalue()

    def test_dry_run_default_never_calls_destroy(self):
        orphan = f"{PREFIX}profile_orphan_a"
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
        kept_stem = "profile_" + ("a" * 32)
        self._create_user(image_name=f"profile_images/{kept_stem}.jpg")
        kept_pid = f"{PREFIX}{kept_stem}"
        orphan_pid = f"{PREFIX}profile_" + ("b" * 32)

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

    def test_all_account_types_are_protected(self):
        inactive_stem = "profile_inactive"
        blocked_stem = "profile_blocked"
        admin_stem = "profile_admin"
        superuser_stem = "profile_superuser"
        self._create_user(image_name=f"profile_images/{inactive_stem}.jpg", is_active=False)
        self._create_user(image_name=f"profile_images/{blocked_stem}.png", is_blocked=True)
        self._create_user(image_name=f"profile_images/{admin_stem}.webp", role="admin")
        self._create_user(image_name=f"profile_images/{superuser_stem}.jpg", role="admin", is_superuser=True)

        resources = [
            _resource(f"{PREFIX}{inactive_stem}", self.old_ts),
            _resource(f"{PREFIX}{blocked_stem}", self.old_ts),
            _resource(f"{PREFIX}{admin_stem}", self.old_ts),
            _resource(f"{PREFIX}{superuser_stem}", self.old_ts),
        ]
        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", return_value={"resources": resources}),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("referenced=4", output)
        self.assertIn("candidates=0", output)

    def test_flat_and_nested_valid_profile_paths_normalize_correctly(self):
        flat_stem = "profile_" + ("1" * 32)
        nested_stem = "legacy/avatar_2"
        self._create_user(image_name=f"profile_images/{flat_stem}.webp")
        self._create_user(image_name=f"profile_images/{nested_stem}.png")
        orphan_flat = f"{PREFIX}profile_" + ("2" * 32)
        orphan_nested = f"{PREFIX}legacy/orphan_3"

        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [
                    _resource(f"{PREFIX}{flat_stem}", self.old_ts),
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
        self.assertIn("referenced=2", output)
        self.assertIn("candidates=2", output)
        self.assertIn("deleted=2", output)

    def test_recent_assets_are_skipped(self):
        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [_resource(f"{PREFIX}profile_recent", self.recent_ts)]},
            ),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete", "--min-age-hours", "24")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_recent=1", output)
        self.assertIn("candidates=0", output)

    def test_missing_malformed_and_naive_created_at_are_skipped(self):
        resources = [
            {"public_id": f"{PREFIX}profile_missing_ts", "resource_type": "image", "type": "upload"},
            _resource(f"{PREFIX}profile_bad_ts", "not-a-timestamp"),
            _resource(f"{PREFIX}profile_naive_ts", "2020-01-01T00:00:00"),
        ]
        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", return_value={"resources": resources}),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("skipped_unknown_age=3", output)
        self.assertIn("candidates=0", output)

    def test_unparseable_and_wrong_folder_db_references_abort_before_cloudinary(self):
        for bad_name in ("unexpected/legacy_avatar.jpg", "product_images/product_1/abc.jpg"):
            User.objects.all().delete()
            self._create_user(image_name=bad_name)
            with (
                self.subTest(bad_name=bad_name),
                patch(f"{CMD_MODULE}.cloudinary.api.resources") as resources_mock,
                patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
            ):
                with self.assertRaises(CommandError):
                    self._run("--delete")
                resources_mock.assert_not_called()
                destroy_mock.assert_not_called()

    def test_multi_page_pagination_follows_next_cursor(self):
        pid1 = f"{PREFIX}profile_page1"
        pid2 = f"{PREFIX}profile_page2"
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
        pid1 = f"{PREFIX}profile_loop"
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
                    call_command("reconcile_cloudinary_profile_orphans", "--delete", stdout=stdout)
                destroy_mock.assert_not_called()
                self.assertIn("truncated_by_error=True", stdout.getvalue())

    def test_max_deletes_counts_both_success_and_failure_attempts(self):
        pids = [f"{PREFIX}profile_orphan_{i}" for i in range(4)]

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

    def test_new_db_reference_before_delete_skips_destroy(self):
        stem = "profile_race_asset"
        pid = f"{PREFIX}{stem}"

        def create_during_scan(**kwargs):
            self._create_user(image_name=f"profile_images/{stem}.jpg")
            return {"resources": [_resource(pid, self.old_ts)]}

        with (
            patch(f"{CMD_MODULE}.cloudinary.api.resources", side_effect=create_during_scan),
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            output = self._run("--delete")

        destroy_mock.assert_not_called()
        self.assertIn("candidates=1", output)
        self.assertIn("skipped_recheck=1", output)
        self.assertIn("deleted=0", output)

    def test_recheck_db_error_fails_closed_and_logs_sanitized(self):
        pid = f"{PREFIX}profile_recheck_fail"
        expected_label = hashlib.sha256(pid.encode("utf-8")).hexdigest()[:12]

        with (
            patch(
                f"{CMD_MODULE}.cloudinary.api.resources",
                return_value={"resources": [_resource(pid, self.old_ts)]},
            ),
            patch(f"{CMD_MODULE}.User.objects.filter", side_effect=DatabaseError("db-secret-detail")),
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
        pid1 = f"{PREFIX}profile_weird"
        pid2 = f"{PREFIX}profile_ok"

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
            patch(f"{CMD_MODULE}.User.objects.exclude") as db_mock,
            patch(f"{CMD_MODULE}.cloudinary.api.resources") as resources_mock,
            patch(f"{CMD_MODULE}.cloudinary.uploader.destroy") as destroy_mock,
        ):
            for args in invalid_invocations:
                with self.subTest(args=args), self.assertRaises(CommandError):
                    self._run(*args)

        db_mock.assert_not_called()
        resources_mock.assert_not_called()
        destroy_mock.assert_not_called()

    def test_malformed_metadata_and_unsafe_public_ids_fail_closed(self):
        resources = [
            "not-a-dict",
            {"resource_type": "image", "type": "upload", "created_at": self.old_ts},
            _resource("idl-furniture/product-images/product_1/wrong_folder", self.old_ts),
            _resource("idl-furniture/store-images/logo_wrong_folder", self.old_ts),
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
            "idl-furniture/store-images/logo_abc",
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
