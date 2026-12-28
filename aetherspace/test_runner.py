"""
Fail-closed Django test runner for AetherSpace.

Ensures outbound SMTP TCP/TLS connections are blocked across the entire test
process — including tests that override EMAIL_BACKEND to SMTP or run multiple
threads — while preserving mocked SMTP behavior and production delivery.
"""
from django.test.runner import DiscoverRunner

from notifications.email_backend import (
    install_smtp_network_guard,
    uninstall_smtp_network_guard,
)


class FailClosedEmailTestRunner(DiscoverRunner):
    """DiscoverRunner with fail-closed outbound SMTP network isolation."""

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        install_smtp_network_guard()

    def teardown_test_environment(self, **kwargs):
        try:
            uninstall_smtp_network_guard()
        finally:
            super().teardown_test_environment(**kwargs)
