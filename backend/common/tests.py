import os
from unittest.mock import patch

from cloudinary.exceptions import NotFound
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.contrib.staticfiles.storage import StaticFilesStorage
from django.test import SimpleTestCase
from django.core.files.storage import storages

from .storage import CloudinaryImageStorage, CloudinaryStorageError


class CloudinaryImageStorageTests(SimpleTestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {
            "CLOUDINARY_CLOUD_NAME": "test-cloud",
            "CLOUDINARY_API_KEY": "test-key",
            "CLOUDINARY_API_SECRET": "test-secret",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.storage = CloudinaryImageStorage()

    @patch("common.storage.cloudinary.uploader.upload")
    @patch.object(CloudinaryImageStorage, "exists", return_value=False)
    def test_upload_uses_stable_product_folder_and_returns_storage_name(
        self, _exists, upload
    ):
        upload.return_value = {
            "public_id": "idl-furniture/product-images/product_42/image-a",
            "secure_url": "https://res.cloudinary.com/test-cloud/image/upload/image-a.webp",
        }
        content = ContentFile(b"image-bytes", name="image-a.webp")

        stored_name = self.storage.save(
            "product_images/product_42/image-a.webp", content
        )

        self.assertEqual(stored_name, "product_images/product_42/image-a.webp")
        upload.assert_called_once()
        self.assertEqual(upload.call_args.kwargs["folder"], "idl-furniture/product-images")
        self.assertEqual(upload.call_args.kwargs["public_id"], "product_42/image-a")
        self.assertEqual(upload.call_args.kwargs["format"], "webp")
        self.assertFalse(upload.call_args.kwargs["overwrite"])
        self.assertEqual(upload.call_args.kwargs["timeout"], 30)

    @patch("common.storage.cloudinary.utils.cloudinary_url")
    def test_url_uses_dedicated_profile_folder(self, cloudinary_url):
        cloudinary_url.return_value = (
            "https://res.cloudinary.com/test-cloud/image/upload/idl-furniture/profile-images/avatar.png",
            {},
        )

        url = self.storage.url("profile_images/avatar.png")

        self.assertEqual(
            url,
            "https://res.cloudinary.com/test-cloud/image/upload/idl-furniture/profile-images/avatar.png",
        )
        cloudinary_url.assert_called_once_with(
            "idl-furniture/profile-images/avatar",
            format="png",
            secure=True,
        )

    def test_installed_sdk_generates_secure_versioned_image_url(self):
        url = self.storage.url("profile_images/avatar.webp")

        self.assertTrue(url.startswith("https://res.cloudinary.com/test-cloud/image/upload/"))
        self.assertTrue(url.endswith("/idl-furniture/profile-images/avatar.webp"))

    def test_project_default_storage_is_cloudinary_and_static_storage_is_unchanged(self):
        self.assertEqual(
            settings.STORAGES["default"]["BACKEND"],
            "common.storage.CloudinaryImageStorage",
        )
        self.assertEqual(
            settings.STORAGES["staticfiles"]["BACKEND"],
            "django.contrib.staticfiles.storage.StaticFilesStorage",
        )
        self.assertIsInstance(storages["default"], CloudinaryImageStorage)
        self.assertIsInstance(storages["staticfiles"], StaticFilesStorage)

    def test_existing_profile_and_product_names_keep_their_cloudinary_paths(self):
        profile_url = self.storage.url("profile_images/profile_abcd.jpg")
        product_url = self.storage.url(
            "product_images/product_42/image_abcd.webp"
        )

        self.assertIn(
            "/idl-furniture/profile-images/profile_abcd.jpg",
            profile_url,
        )
        self.assertIn(
            "/idl-furniture/product-images/product_42/image_abcd.webp",
            product_url,
        )

    @patch("common.storage.cloudinary.api.resource")
    def test_exists_checks_cloudinary_resource(self, resource):
        resource.return_value = {"public_id": "idl-furniture/profile-images/avatar"}

        self.assertTrue(self.storage.exists("profile_images/avatar.jpg"))
        resource.assert_called_once_with(
            "idl-furniture/profile-images/avatar",
            resource_type="image",
            type="upload",
            timeout=15,
        )

    @patch("common.storage.cloudinary.api.resource", side_effect=NotFound("not found"))
    def test_exists_returns_false_for_missing_cloudinary_asset(self, _resource):
        self.assertFalse(self.storage.exists("profile_images/missing.jpg"))

    @patch("common.storage.cloudinary.uploader.destroy")
    def test_delete_removes_cloudinary_asset(self, destroy):
        destroy.return_value = {"result": "ok"}

        self.storage.delete("product_images/product_42/image-a.webp")

        destroy.assert_called_once_with(
            "idl-furniture/product-images/product_42/image-a",
            resource_type="image",
            type="upload",
            invalidate=True,
            timeout=15,
        )

    @patch("common.storage.cloudinary.uploader.upload", side_effect=RuntimeError("secret detail"))
    def test_upload_failure_is_raised_without_sdk_details(self, upload):
        content = ContentFile(b"image-bytes", name="avatar.jpg")

        with self.assertLogs("common.storage", level="ERROR") as logs:
            with self.assertRaises(CloudinaryStorageError) as error:
                self.storage._save("profile_images/avatar.jpg", content)

        self.assertNotIn("secret detail", str(error.exception))
        self.assertIn("RuntimeError", " ".join(logs.output))
        self.assertNotIn("secret detail", " ".join(logs.output))
        upload.assert_called_once()

    @patch("common.storage.cloudinary.uploader.destroy", side_effect=RuntimeError("secret detail"))
    def test_delete_failure_is_raised_without_sdk_details(self, destroy):
        with self.assertLogs("common.storage", level="ERROR") as logs:
            with self.assertRaises(CloudinaryStorageError) as error:
                self.storage.delete("profile_images/avatar.jpg")

        self.assertNotIn("secret detail", str(error.exception))
        self.assertIn("RuntimeError", " ".join(logs.output))
        self.assertNotIn("secret detail", " ".join(logs.output))
        destroy.assert_called_once()

    def test_missing_configuration_fails_when_storage_is_used(self):
        with patch.dict(os.environ, {
            "CLOUDINARY_CLOUD_NAME": "",
            "CLOUDINARY_API_KEY": "",
            "CLOUDINARY_API_SECRET": "",
        }):
            with self.assertRaises(ImproperlyConfigured) as error:
                self.storage.url("profile_images/avatar.jpg")

        self.assertIn("CLOUDINARY_CLOUD_NAME", str(error.exception))
        self.assertNotIn("test-secret", str(error.exception))

    def test_implements_django_storage_api_without_local_paths(self):
        self.assertIsInstance(self.storage, Storage)
        for method in (
            "save", "open", "delete", "exists", "listdir", "size", "url",
            "get_accessed_time", "get_created_time", "get_modified_time",
        ):
            self.assertTrue(callable(getattr(self.storage, method)))

        with self.assertRaises(NotImplementedError):
            self.storage.path("profile_images/avatar.jpg")

    def test_unknown_or_unsafe_storage_names_are_rejected(self):
        for name in (
            "../../avatar.jpg",
            "unexpected/avatar.jpg",
            "product_images/product_1/../avatar.jpg",
            "store/",
            "store/../avatar.jpg",
            "store/sub/../logo.png",
            "/store/logo.png",
            "store\\..\\logo.png",
        ):
            with self.subTest(name=name):
                with self.assertRaises(SuspiciousFileOperation):
                    self.storage.url(name)

    @patch("common.storage.cloudinary.uploader.upload")
    @patch.object(CloudinaryImageStorage, "exists", return_value=False)
    def test_upload_uses_stable_store_folder_and_returns_storage_name(
        self, _exists, upload
    ):
        upload.return_value = {
            "public_id": "idl-furniture/store-images/logo",
            "secure_url": "https://res.cloudinary.com/test-cloud/image/upload/logo.png",
        }
        content = ContentFile(b"image-bytes", name="logo.png")

        stored_name = self.storage.save("store/logo.png", content)

        self.assertEqual(stored_name, "store/logo.png")
        upload.assert_called_once()
        self.assertEqual(upload.call_args.kwargs["folder"], "idl-furniture/store-images")
        self.assertEqual(upload.call_args.kwargs["public_id"], "logo")
        self.assertEqual(upload.call_args.kwargs["format"], "png")
        self.assertFalse(upload.call_args.kwargs["overwrite"])

    @patch("common.storage.cloudinary.utils.cloudinary_url")
    def test_url_uses_dedicated_store_folder(self, cloudinary_url):
        cloudinary_url.return_value = (
            "https://res.cloudinary.com/test-cloud/image/upload/idl-furniture/store-images/logo.png",
            {},
        )

        url = self.storage.url("store/logo.png")

        self.assertEqual(
            url,
            "https://res.cloudinary.com/test-cloud/image/upload/idl-furniture/store-images/logo.png",
        )
        cloudinary_url.assert_called_once_with(
            "idl-furniture/store-images/logo",
            format="png",
            secure=True,
        )

    def test_store_logo_name_generates_secure_cloudinary_url(self):
        url = self.storage.url("store/brand-logo.webp")

        self.assertTrue(url.startswith("https://res.cloudinary.com/test-cloud/image/upload/"))
        self.assertTrue(url.endswith("/idl-furniture/store-images/brand-logo.webp"))

    @patch("common.storage.cloudinary.uploader.destroy")
    def test_delete_removes_store_logo_cloudinary_asset(self, destroy):
        destroy.return_value = {"result": "ok"}

        self.storage.delete("store/logo.png")

        destroy.assert_called_once_with(
            "idl-furniture/store-images/logo",
            resource_type="image",
            type="upload",
            invalidate=True,
            timeout=15,
        )
