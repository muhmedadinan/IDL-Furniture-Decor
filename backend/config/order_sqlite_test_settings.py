"""Isolated SQLite settings for tests that exercise Order models and migrations."""

from .cart_sqlite_test_settings import *  # noqa: F401,F403

STORAGES = {
    'default': {
        'BACKEND': 'common.storage.CloudinaryImageStorage',
    },
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}
