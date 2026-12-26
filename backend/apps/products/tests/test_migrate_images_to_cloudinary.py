import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from cloudinary.exceptions import AuthorizationRequired, NotFound
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from apps.products.management.commands.migrate_images_to_cloudinary import Command


class MigrateImagesToCloudinaryCommandTests(SimpleTestCase):
    def setUp(self):
        self.temp_media = tempfile.TemporaryDirectory()
        media_override = override_settings(MEDIA_ROOT=self.temp_media.name)
        media_override.enable()
        self.addCleanup(media_override.disable)
        self.addCleanup(self.temp_media.cleanup)
        self.media_root = Path(self.temp_media.name)
        self.credentials = patch(
            "common.storage.CloudinaryImageStorage._credentials"
        )
        self.credentials.start()
        self.addCleanup(self.credentials.stop)

    def write_local_file(self, storage_name):
        path = self.media_root.joinpath(*Path(storage_name).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"safe test image bytes")
        return path

    @staticmethod
    def remote_resource(public_id):
        return {
            "public_id": public_id,
            "resource_type": "image",
            "format": "jpg",
            "bytes": 21,
        }

    def execute(self, names=None, dry_run=False):
        command = Command()
        command.stdout = StringIO()
        command.stderr = StringIO()
        if names is not None:
            command._iter_referenced_names = Mock(return_value=iter(names))
        command.handle(dry_run=dry_run, batch_size=25)
        return command, command.stdout.getvalue(), command.stderr.getvalue()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.destroy")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_dry_run_inspects_local_and_never_contacts_cloudinary(
        self, resource, upload, destroy
    ):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)

        _, output, _ = self.execute([name], dry_run=True)

        self.assertIn("would_upload=1", output)
        self.assertIn("remote asset existence was not checked", output)
        resource.assert_not_called()
        upload.assert_not_called()
        destroy.assert_not_called()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_upload_uses_existing_product_mapping_and_verifies_after_upload(
        self, resource, upload
    ):
        name = "product_images/product_42/image-a.webp"
        public_id = "idl-furniture/product-images/product_42/image-a"
        self.write_local_file(name)
        resource.side_effect = [NotFound("missing"), self.remote_resource(public_id)]
        upload.return_value = self.remote_resource(public_id)

        _, output, _ = self.execute([name])

        self.assertIn("uploaded=1", output)
        self.assertEqual(resource.call_count, 2)
        self.assertEqual(upload.call_count, 1)
        self.assertEqual(upload.call_args.kwargs["folder"], "idl-furniture/product-images")
        self.assertEqual(upload.call_args.kwargs["public_id"], "product_42/image-a")
        self.assertEqual(upload.call_args.kwargs["resource_type"], "image")
        self.assertEqual(upload.call_args.kwargs["format"], "webp")

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.destroy")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_duplicate_storage_names_are_processed_once(
        self, resource, upload, destroy
    ):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        public_id = "idl-furniture/profile-images/profile_abcd"
        resource.return_value = self.remote_resource(public_id)

        _, output, _ = self.execute([name, name])

        self.assertIn("duplicates: 1", output)
        self.assertIn("skipped=1", output)
        resource.assert_called_once_with(
            "idl-furniture/profile-images/profile_abcd",
            resource_type="image",
            type="upload",
        )
        upload.assert_not_called()
        destroy.assert_not_called()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_existing_verified_remote_asset_is_skipped(self, resource, upload):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        resource.return_value = self.remote_resource(
            "idl-furniture/profile-images/profile_abcd"
        )

        _, output, _ = self.execute([name])

        self.assertIn("skipped=1", output)
        upload.assert_not_called()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_only_confirmed_not_found_allows_upload(self, resource, upload):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        resource.side_effect = AuthorizationRequired("credentials detail")

        with self.assertRaises(CommandError):
            self.execute([name])

        upload.assert_not_called()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_network_and_api_errors_are_not_treated_as_missing(self, resource):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)

        for error in (AuthorizationRequired("auth detail"), OSError("network detail")):
            with self.subTest(error=type(error).__name__):
                resource.side_effect = error
                with patch(
                    "apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload"
                ) as upload, self.assertLogs(
                    "apps.products.management.commands.migrate_images_to_cloudinary",
                    level="ERROR",
                ) as logs:
                    with self.assertRaises(CommandError):
                        self.execute([name])
                    upload.assert_not_called()
                self.assertNotIn("auth detail", " ".join(logs.output))
                self.assertNotIn("network detail", " ".join(logs.output))

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_upload_response_public_id_must_match(self, resource, upload):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        resource.side_effect = NotFound("missing")
        upload.return_value = self.remote_resource("wrong/public-id")

        with self.assertRaises(CommandError):
            self.execute([name])

        self.assertEqual(resource.call_count, 1)

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_upload_response_resource_type_must_be_image(self, resource, upload):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        resource.side_effect = NotFound("missing")
        upload.return_value = {
            **self.remote_resource("idl-furniture/profile-images/profile_abcd"),
            "resource_type": "video",
        }

        with self.assertRaises(CommandError):
            self.execute([name])

        self.assertEqual(resource.call_count, 1)

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_post_upload_verification_failure_is_reported(self, resource, upload):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        public_id = "idl-furniture/profile-images/profile_abcd"
        resource.side_effect = [NotFound("missing"), self.remote_resource("wrong/id")]
        upload.return_value = self.remote_resource(public_id)

        with self.assertRaises(CommandError):
            self.execute([name])

        self.assertEqual(resource.call_count, 2)
        upload.assert_called_once()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload", side_effect=OSError("network detail"))
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_failed_upload_is_reported_without_sdk_details(self, resource, upload):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        resource.side_effect = NotFound("missing")
        command = Command()
        command.stdout = StringIO()
        command.stderr = StringIO()
        command._iter_referenced_names = Mock(return_value=iter([name]))

        with self.assertRaises(CommandError):
            command.handle(dry_run=False, batch_size=10)

        self.assertIn("local file retained", command.stderr.getvalue())
        self.assertNotIn("network detail", command.stderr.getvalue())
        self.assertTrue((self.media_root / name).exists())
        upload.assert_called_once()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.destroy")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload")
    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_rerun_skips_asset_uploaded_and_verified_on_first_run(
        self, resource, upload, destroy
    ):
        name = "profile_images/profile_abcd.jpg"
        self.write_local_file(name)
        public_id = "idl-furniture/profile-images/profile_abcd"
        resource.side_effect = [NotFound("missing"), self.remote_resource(public_id), self.remote_resource(public_id)]
        upload.return_value = self.remote_resource(public_id)

        first = self.execute([name])[1]
        second = self.execute([name])[1]

        self.assertIn("uploaded=1", first)
        self.assertIn("skipped=1", second)
        upload.assert_called_once()
        destroy.assert_not_called()
        self.assertTrue((self.media_root / name).exists())

    def test_missing_local_file_is_reported_and_never_uploaded(self):
        command = Command()
        command.stdout = StringIO()
        command.stderr = StringIO()
        command._iter_referenced_names = Mock(
            return_value=iter(["profile_images/missing.jpg"])
        )

        with patch(
            "apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.uploader.upload"
        ) as upload:
            with self.assertRaises(CommandError):
                command.handle(dry_run=False, batch_size=10)

        self.assertIn("missing=1", command.stdout.getvalue())
        upload.assert_not_called()

    @patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource")
    def test_dry_run_reports_missing_and_present_files_without_remote_checks(self, resource):
        name = "product_images/product_42/image-a.webp"
        self.write_local_file(name)
        command = Command()
        command.stdout = StringIO()
        command.stderr = StringIO()
        command._iter_referenced_names = Mock(
            return_value=iter([name, "product_images/product_42/missing.webp"])
        )

        with self.assertRaises(CommandError):
            command.handle(dry_run=True, batch_size=25)

        self.assertIn("would_upload=1", command.stdout.getvalue())
        self.assertIn("missing=1", command.stdout.getvalue())
        self.assertIn("Missing local image", command.stderr.getvalue())
        resource.assert_not_called()

    def test_database_references_are_read_only_and_local_files_are_preserved(self):
        profile_name = "profile_images/profile_abcd.jpg"
        product_name = "product_images/product_42/image-a.webp"
        self.write_local_file(profile_name)
        self.write_local_file(product_name)

        with (
            patch("apps.products.management.commands.migrate_images_to_cloudinary.User") as user_model,
            patch("apps.products.management.commands.migrate_images_to_cloudinary.ProductImage") as image_model,
        ):
            user_query = user_model.objects.exclude.return_value
            user_query.values_list.return_value.iterator.return_value = iter([profile_name])
            image_query = image_model.objects.exclude.return_value
            image_query.values_list.return_value.iterator.return_value = iter([product_name])
            command = Command()
            command.stdout = StringIO()
            command.stderr = StringIO()

            with patch("apps.products.management.commands.migrate_images_to_cloudinary.cloudinary.api.resource") as resource:
                command.handle(dry_run=True, batch_size=10)

            self.assertTrue((self.media_root / profile_name).exists())
            self.assertTrue((self.media_root / product_name).exists())
            user_model.objects.update.assert_not_called()
            image_model.objects.update.assert_not_called()
            user_model.objects.save.assert_not_called()
            image_model.objects.save.assert_not_called()
            user_model.objects.delete.assert_not_called()
            image_model.objects.delete.assert_not_called()
            resource.assert_not_called()

