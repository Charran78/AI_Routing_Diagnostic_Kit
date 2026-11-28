import unittest

from enterprise.adapters import KeyringSecretVault
from enterprise.vault import (
    InvalidSecretReference,
    SecretVaultService,
    VaultUnavailableError,
)


class InMemoryVault:
    def __init__(self):
        self.secrets: dict[tuple[str, str], str] = {}

    def get_secret(self, service: str, alias: str) -> str | None:
        return self.secrets.get((service, alias))

    def set_secret(self, service: str, alias: str, secret: str) -> None:
        self.secrets[(service, alias)] = secret

    def delete_secret(self, service: str, alias: str) -> bool:
        return self.secrets.pop((service, alias), None) is not None


class NativeMemoryKeyring:
    priority = 1

    def __init__(self):
        self.secrets: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.secrets.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.secrets[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.secrets[(service, username)]


NativeMemoryKeyring.__module__ = "keyring.backends.Windows"
NativeMemoryKeyring.__name__ = "WinVaultKeyring"


class PlaintextKeyring:
    priority = 1


class FileKeyring:
    priority = 1


class NullKeyring:
    priority = 0


class SecretVaultServiceTests(unittest.TestCase):
    def setUp(self):
        self.backend = InMemoryVault()
        self.vault = SecretVaultService(self.backend)

    def test_crud_returns_only_configured_status(self):
        secret = "private-api-key-value"

        self.assertFalse(self.vault.is_configured("openai", "production"))
        self.vault.set_secret("openai", "production", secret)
        self.assertTrue(self.vault.is_configured("openai", "production"))
        self.assertEqual(self.backend.secrets[("openai", "production")], secret)
        self.assertTrue(self.vault.delete_secret("openai", "production"))
        self.assertFalse(self.vault.is_configured("openai", "production"))
        self.assertFalse(self.vault.delete_secret("openai", "production"))

    def test_invalid_service_alias_empty_and_oversized_values_are_rejected(self):
        invalid_calls = (
            lambda: self.vault.set_secret("unsupported", "prod", "value"),
            lambda: self.vault.set_secret("openai", "../prod", "value"),
            lambda: self.vault.set_secret("openai", "x" * 65, "value"),
            lambda: self.vault.set_secret("openai", "prod", ""),
            lambda: self.vault.set_secret("openai", "prod", " \t\n"),
            lambda: self.vault.set_secret("openai", "prod", "x" * 4097),
        )

        for operation in invalid_calls:
            with self.subTest(operation=operation), self.assertRaises(InvalidSecretReference):
                operation()
        self.assertEqual(self.backend.secrets, {})

    def test_maximum_secret_length_is_allowed_without_returning_value(self):
        secret = "s" * 4096

        self.vault.set_secret("enterprise_service", "account-1", secret)

        self.assertTrue(self.vault.is_configured("enterprise_service", "account-1"))
        self.assertNotIn(secret, repr(self.vault))


class KeyringAdapterTests(unittest.TestCase):
    def test_native_adapter_supports_secret_lifecycle(self):
        backend = NativeMemoryKeyring()
        adapter = KeyringSecretVault(backend)

        adapter.set_secret("openai", "prod", "secret-value")
        self.assertEqual(adapter.get_secret("openai", "prod"), "secret-value")
        self.assertTrue(adapter.delete_secret("openai", "prod"))
        self.assertFalse(adapter.delete_secret("openai", "prod"))

    def test_rejects_unknown_null_plaintext_and_file_backends_before_access(self):
        class UnknownBackend:
            priority = 1

        for backend in (
            UnknownBackend(),
            PlaintextKeyring(),
            FileKeyring(),
            NullKeyring(),
        ):
            with self.subTest(backend=type(backend).__name__):
                adapter = KeyringSecretVault(backend)
                with self.assertRaises(VaultUnavailableError):
                    adapter.set_secret("openai", "prod", "secret-value")

    def test_backend_error_is_sanitized_and_not_logged(self):
        secret = "sensitive backend failure"

        class FailingNativeKeyring(NativeMemoryKeyring):
            def get_password(self, service: str, username: str) -> str | None:
                raise RuntimeError(secret)

        FailingNativeKeyring.__module__ = "keyring.backends.Windows"
        FailingNativeKeyring.__name__ = "WinVaultKeyring"
        adapter = KeyringSecretVault(FailingNativeKeyring())

        with self.assertNoLogs():
            with self.assertRaises(VaultUnavailableError) as error:
                adapter.get_secret("openai", "prod")

        self.assertNotIn(secret, str(error.exception))
        self.assertIsNone(error.exception.__cause__)


if __name__ == "__main__":
    unittest.main()
