"""Isolated SQLite settings for tests that use the new Order models.

Catalog's existing migrations do not yet create the Order tables. In this
test-only configuration Django syncs the current catalog models directly into
the temporary in-memory database while other apps continue to use migrations.
"""

from .cart_sqlite_test_settings import *  # noqa: F401,F403


MIGRATION_MODULES = {
    **globals().get('MIGRATION_MODULES', {}),
    'catalog': None,
}
