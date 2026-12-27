import os
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase
from django.urls import reverse

from .settings import (
    CACHES,
    DATABASES,
    EMAIL_HOST,
    EMAIL_PORT,
    EMAIL_TIMEOUT,
    EMAIL_USE_SSL,
    EMAIL_USE_TLS,
    LOGGING,
    REST_FRAMEWORK,
    SIMPLE_JWT,
    _cache_configuration,
    _database_options,
    _environment_bool,
    _logging_configuration,
    _trusted_proxy_ssl_header,
    _validate_port,
    _validate_production_configuration,
    _validate_production_service_env,
)


class RedisCacheConfigurationTests(SimpleTestCase):
    def test_development_defaults_to_local_memory_cache(self):
        self.assertEqual(
            _cache_configuration('development', None),
            {
                'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                'LOCATION': 'idl-furniture-decor-local',
                'TIMEOUT': 300,
            },
        )

    def test_development_can_use_redis_when_explicitly_configured(self):
        config = _cache_configuration('development', 'redis://localhost:6379/2')
        self.assertEqual(
            config['BACKEND'],
            'django.core.cache.backends.redis.RedisCache',
        )
        self.assertEqual(config['LOCATION'], 'redis://localhost:6379/2')

    def test_production_requires_redis_url(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'REDIS_URL'):
            _cache_configuration('production', '')

    def test_production_accepts_authenticated_tls_redis_url(self):
        url = 'rediss://cache-user:secret-password@cache.example:6380/0'
        config = _cache_configuration('production', url)
        self.assertEqual(
            config['BACKEND'],
            'django.core.cache.backends.redis.RedisCache',
        )
        self.assertEqual(config['LOCATION'], url)
        self.assertEqual(config['OPTIONS']['socket_connect_timeout'], 5)
        self.assertEqual(config['OPTIONS']['socket_timeout'], 5)
        self.assertEqual(config['KEY_PREFIX'], 'idl_furniture_decor')

    def test_invalid_urls_are_rejected_without_echoing_credentials(self):
        for url in (
            'http://user:do-not-leak@cache.example:6379/0',
            'redis://user:do-not-leak@/0',
            'redis://cache.example:not-a-port/0',
            'redis://cache.example/not-a-database',
            'redis://cache.example:6379/0?socket_timeout=0',
        ):
            with self.subTest(url=url):
                with self.assertRaises(ImproperlyConfigured) as error:
                    _cache_configuration('production', url)
                self.assertNotIn('do-not-leak', str(error.exception))

    def test_active_cache_settings_match_environment_default(self):
        self.assertEqual(
            CACHES['default'],
            _cache_configuration(
                os.getenv('DJANGO_ENV', 'development').strip().lower(),
                os.getenv('REDIS_URL'),
            ),
        )

    def test_authentication_throttle_scopes_and_rates_are_unchanged(self):
        self.assertEqual(
            REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'],
            {
                'customer_login': '10/minute',
                'admin_login': '5/minute',
                'registration': '5/hour',
                'otp_verify': '10/minute',
                'otp_resend': '5/minute',
                'forgot_password': '5/hour',
                'password_reset': '5/hour',
                'google_auth': '10/minute',
                'google_linking': '5/minute',
                'razorpay_order_create': '10/minute',
                'razorpay_payment_verify': '20/minute',
                'razorpay_refund_submit': '10/minute',
            },
        )

    def test_jwt_lifetimes_and_rotation_policy(self):
        self.assertEqual(SIMPLE_JWT['ACCESS_TOKEN_LIFETIME'].total_seconds(), 900)
        self.assertEqual(SIMPLE_JWT['REFRESH_TOKEN_LIFETIME'].total_seconds(), 604800)
        self.assertTrue(SIMPLE_JWT['ROTATE_REFRESH_TOKENS'])
        self.assertTrue(SIMPLE_JWT['BLACKLIST_AFTER_ROTATION'])


class ProductionSecuritySettingsTests(SimpleTestCase):
    def valid_production_configuration(self):
        return {
            'debug': False,
            'secret_key': 'random-test-secret-' + ('x7aQ' * 20),
            'allowed_hosts': ['localhost'],
            'cors_allowed_origins': ['https://localhost'],
            'csrf_trusted_origins': ['https://localhost'],
            'ssl_redirect': True,
            'session_cookie_secure': True,
            'csrf_cookie_secure': True,
            'hsts_seconds': 31_536_000,
            'hsts_include_subdomains': False,
            'hsts_preload': False,
        }

    def test_valid_production_configuration_is_accepted(self):
        with patch.dict(os.environ, {'DEBUG': 'False'}):
            _validate_production_configuration(
                **self.valid_production_configuration()
            )

    def test_production_requires_explicit_debug_false(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesMessage(
                ImproperlyConfigured,
                'DEBUG must be explicitly set to False in production.',
            ):
                _validate_production_configuration(
                    **self.valid_production_configuration()
                )

        with patch.dict(os.environ, {'DEBUG': 'True'}):
            config = self.valid_production_configuration()
            config['debug'] = True
            with self.assertRaisesMessage(ImproperlyConfigured, 'DEBUG must be False'):
                _validate_production_configuration(**config)

    def test_production_rejects_missing_or_weak_secret(self):
        config = self.valid_production_configuration()
        config['secret_key'] = 'replace-with-secret'
        with patch.dict(os.environ, {'DEBUG': 'False'}):
            with self.assertRaisesMessage(ImproperlyConfigured, 'Production SECRET_KEY'):
                _validate_production_configuration(**config)

    def test_production_requires_hosts_https_origins_and_secure_transport(self):
        config = self.valid_production_configuration()
        config['allowed_hosts'] = []
        with patch.dict(os.environ, {'DEBUG': 'False'}):
            with self.assertRaisesMessage(ImproperlyConfigured, 'ALLOWED_HOSTS'):
                _validate_production_configuration(**config)

        config = self.valid_production_configuration()
        config['cors_allowed_origins'] = ['http://localhost']
        with patch.dict(os.environ, {'DEBUG': 'False'}):
            with self.assertRaisesMessage(ImproperlyConfigured, 'HTTPS origins'):
                _validate_production_configuration(**config)

        for setting in ('ssl_redirect', 'session_cookie_secure', 'csrf_cookie_secure'):
            config = self.valid_production_configuration()
            config[setting] = False
            with self.subTest(setting=setting), patch.dict(os.environ, {'DEBUG': 'False'}):
                with self.assertRaises(ImproperlyConfigured):
                    _validate_production_configuration(**config)

    def test_hsts_preload_requires_subdomains_and_one_year(self):
        config = self.valid_production_configuration()
        config['hsts_preload'] = True
        with patch.dict(os.environ, {'DEBUG': 'False'}):
            with self.assertRaisesMessage(ImproperlyConfigured, 'HSTS preload'):
                _validate_production_configuration(**config)

    def test_invalid_boolean_and_proxy_header_are_rejected(self):
        with patch.dict(os.environ, {'SECURITY_SWITCH': 'sometimes'}):
            with self.assertRaisesMessage(ImproperlyConfigured, 'SECURITY_SWITCH'):
                _environment_bool('SECURITY_SWITCH', strict=True)
            self.assertFalse(_environment_bool('SECURITY_SWITCH'))

        with patch.dict(
            os.environ,
            {'TRUSTED_PROXY_SSL_HEADER': 'HTTP_X_FORWARDED_PROTO=https'},
        ):
            self.assertEqual(
                _trusted_proxy_ssl_header(),
                ('HTTP_X_FORWARDED_PROTO', 'https'),
            )

        with patch.dict(
            os.environ,
            {'TRUSTED_PROXY_SSL_HEADER': 'HTTP_HOST=https'},
        ):
            with self.assertRaisesMessage(ImproperlyConfigured, 'HTTP_X_FORWARDED_PROTO'):
                _trusted_proxy_ssl_header()


class ProductionHardeningTests(SimpleTestCase):
    def _valid_service_env(self):
        return {
            'DB_NAME': 'idl_prod',
            'DB_USER': 'idl_app',
            'DB_PASSWORD': 'do-not-leak-db-password',
            'DB_HOST': '127.0.0.1',
            'DB_PORT': '5432',
            'CLOUDINARY_CLOUD_NAME': 'test-cloud',
            'CLOUDINARY_API_KEY': 'test-key',
            'CLOUDINARY_API_SECRET': 'do-not-leak-cloudinary-secret',
            'RAZORPAY_MODE': 'test',
            'RAZORPAY_KEY_ID': 'rzp_test_placeholder123',
            'RAZORPAY_KEY_SECRET': 'do-not-leak-rzp-secret',
            'RAZORPAY_WEBHOOK_SECRET': 'do-not-leak-webhook-secret',
            'EMAIL_HOST_USER': 'sender@example.com',
            'EMAIL_HOST_PASSWORD': 'do-not-leak-email-password',
        }

    def test_logging_configuration_uses_console_handler_and_validates_level(self):
        self.assertIn('console', LOGGING['handlers'])
        self.assertEqual(LOGGING['root']['handlers'], ['console'])
        self.assertEqual(_logging_configuration('warning')['root']['level'], 'WARNING')
        self.assertEqual(_logging_configuration(None)['root']['level'], 'INFO')
        with self.assertRaisesMessage(ImproperlyConfigured, 'DJANGO_LOG_LEVEL'):
            _logging_configuration('VERBOSE')

    def test_database_options_configure_timeout_and_sslmode(self):
        self.assertEqual(
            _database_options(connect_timeout=10, sslmode=''),
            {'connect_timeout': 10},
        )
        self.assertEqual(
            _database_options(connect_timeout=15, sslmode='REQUIRE'),
            {'connect_timeout': 15, 'sslmode': 'require'},
        )
        self.assertIn('connect_timeout', DATABASES['default']['OPTIONS'])
        with self.assertRaisesMessage(ImproperlyConfigured, 'DB_CONNECT_TIMEOUT'):
            _database_options(connect_timeout=0, sslmode='')
        with self.assertRaisesMessage(ImproperlyConfigured, 'DB_SSLMODE'):
            _database_options(connect_timeout=10, sslmode='insecure')

    def test_email_defaults_and_port_validation(self):
        self.assertTrue(EMAIL_HOST)
        self.assertTrue(1 <= EMAIL_PORT <= 65535)
        self.assertFalse(EMAIL_USE_TLS and EMAIL_USE_SSL)
        self.assertGreater(EMAIL_TIMEOUT, 0)
        with self.assertRaisesMessage(ImproperlyConfigured, 'DB_PORT'):
            _validate_port('DB_PORT', 70000)
        with self.assertRaisesMessage(ImproperlyConfigured, 'EMAIL_PORT'):
            _validate_port('EMAIL_PORT', 0)

    def test_production_service_env_accepts_valid_test_mode_config(self):
        _validate_production_service_env(self._valid_service_env())

    def test_production_service_env_rejects_missing_or_live_razorpay_without_leaking(self):
        missing_env = self._valid_service_env()
        missing_env['CLOUDINARY_API_SECRET'] = ''
        with self.assertRaisesMessage(ImproperlyConfigured, 'CLOUDINARY_API_SECRET') as ctx:
            _validate_production_service_env(missing_env)
        self.assertNotIn('do-not-leak', str(ctx.exception))

        live_mode_env = self._valid_service_env()
        live_mode_env['RAZORPAY_MODE'] = 'live'
        with self.assertRaisesMessage(ImproperlyConfigured, 'RAZORPAY_MODE') as ctx:
            _validate_production_service_env(live_mode_env)
        self.assertNotIn('do-not-leak', str(ctx.exception))

        live_key_env = self._valid_service_env()
        live_key_env['RAZORPAY_KEY_ID'] = 'rzp_live_shouldnotwork'
        with self.assertRaisesMessage(ImproperlyConfigured, 'RAZORPAY_KEY_ID') as ctx:
            _validate_production_service_env(live_key_env)
        self.assertNotIn('rzp_live_shouldnotwork', str(ctx.exception))

        bad_port_env = self._valid_service_env()
        bad_port_env['DB_PORT'] = 'not-a-port'
        with self.assertRaisesMessage(ImproperlyConfigured, 'DB_PORT'):
            _validate_production_service_env(bad_port_env)

    def test_health_endpoint_returns_minimal_ok_without_auth(self):
        url = reverse('health-check')
        self.assertEqual(url, '/api/health/')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})
        post_response = self.client.post(url)
        self.assertEqual(post_response.status_code, 405)
