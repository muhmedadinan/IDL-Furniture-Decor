"""Isolated settings for the Cart model tests.

This module deliberately replaces the project's PostgreSQL database with a
temporary in-memory SQLite database. It is only intended for the focused cart
model test command and does not affect normal project settings.
"""

from .settings import *  # noqa: F401,F403


DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    },
}

# Do not permit an inherited/custom router to direct test queries elsewhere.
DATABASE_ROUTERS = []

# Cart model tests do not need remote image storage. Keep ImageField storage
# local and retain the existing static-files backend.
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage',
    },
}
