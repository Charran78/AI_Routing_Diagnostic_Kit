from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from enterprise.adapters import KeyringSecretVault
from enterprise.models import AuditEvent
from enterprise.vault import SecretVaultService


class InMemoryVault:
    def __init__(self):
        self.secrets: dict[tuple[str, str], str] = {}

    def get_secret(self, service: str, alias: str) -> str | None:
        return self.secrets.get((service, alias))

    def set_secret(self, service: str, alias: str, secret: str) -> None:
        self.secrets[(service, alias)] = secret

    def delete_secret(self, service: str, alias: str) -> bool:
        return self.secrets.pop((service, alias), None) is not None


class UnsupportedBackend:
    priority = 1

    def get_password(self, service: str, username: str) -> str | None:
        return None

    def set_password(self, service: str, username: str, password: str) -> None:
        raise AssertionError("An untrusted backend must not be called.")

    def delete_password(self, service: str, username: str) -> None:
        raise AssertionError("An untrusted backend must not be called.")


class SecretVaultWebTests(TestCase):
    def setUp(self):
        self.vault = InMemoryVault()
        self.user = get_user_model().objects.create_user(
            username="vault-operator",
            password="test-password-strong",
        )
        permission = Permission.objects.get(
            content_type__app_label="enterprise",
            codename="manage_secret_vault",
        )
        self.user.user_permissions.add(permission)
        self.client.force_login(self.user)
        self.url = reverse("boveda")

    def assert_secret_not_persisted(self, secret: str) -> None:
        with connection.cursor() as cursor:
            tables = connection.introspection.table_names(cursor)
            quote_name = connection.ops.quote_name
            for table in tables:
                cursor.execute(f"SELECT * FROM {quote_name(table)}")
                with self.subTest(table=table):
                    self.assertNotIn(secret, repr(cursor.fetchall()))

    def test_vault_redirects_anonymous_users_and_forbids_users_without_permission(self):
        self.client.logout()
        anonymous_response = self.client.get(self.url)
        self.assertRedirects(
            anonymous_response,
            f"{reverse('login')}?next={self.url}",
        )

        unprivileged = get_user_model().objects.create_user(
            username="read-only",
            password="test-password-strong",
        )
        self.client.force_login(unprivileged)

        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_save_status_and_delete_never_leak_secret(self):
        secret = "credential-value-that-must-not-leak-91f6"
        factory = patch(
            "enterprise.views.get_secret_vault",
            return_value=SecretVaultService(self.vault),
        )

        with factory:
            saved = self.client.post(
                self.url,
                {
                    "action": "save",
                    "service": "openai",
                    "alias": "production",
                    "secret": secret,
                },
            )
            self.assertRedirects(saved, self.url)
            self.assertNotIn(secret.encode(), saved.content)
            self.assertEqual(
                self.vault.secrets[("openai", "production")],
                secret,
            )
            save_events = list(
                AuditEvent.objects.filter(object_type="boveda").order_by("created_at", "id")
            )
            self.assertEqual(len(save_events), 2)
            self.assertEqual(save_events[0].action, "guardado_iniciado")
            self.assertEqual(save_events[1].action, "guardado_completado")
            self.assertEqual(save_events[1].snapshot["secret_service"], "openai")
            self.assertEqual(
                len(save_events[1].snapshot["configuration_fingerprint"]),
                64,
            )
            self.assertNotIn("production", str(save_events))
            self.assertNotIn(secret, str(save_events))
            self.assertTrue(all(event.actor == f"user:{self.user.pk}" for event in save_events))
            self.assert_secret_not_persisted(secret)

            page = self.client.get(self.url)
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, "Bóveda de secretos")
            self.assertNotContains(page, secret)
            self.assertContains(page, 'autocomplete="new-password"')
            self.assertContains(page, "name=\"csrfmiddlewaretoken\"")
            self.assertIn("no-store", page.headers["Cache-Control"])

            checked = self.client.post(
                self.url,
                {"action": "check", "service": "openai", "alias": "production"},
                follow=True,
            )
            self.assertContains(checked, "Credencial configurada.")
            self.assertNotContains(checked, secret)
            check_events = list(
                AuditEvent.objects.filter(object_type="boveda")
                .order_by("created_at", "id")[2:]
            )
            self.assertEqual([event.action for event in check_events], [
                "consulta_iniciada",
                "consulta_completada",
            ])
            self.assertTrue(check_events[-1].snapshot["configured"])

            removed = self.client.post(
                self.url,
                {
                    "action": "delete",
                    "service": "openai",
                    "alias": "production",
                    "confirm": "on",
                },
                follow=True,
            )
            self.assertContains(removed, "Credencial eliminada.")
            self.assertFalse(self.vault.secrets)
            self.assertEqual(AuditEvent.objects.filter(object_type="boveda").count(), 6)
            self.assertNotIn(secret, str(list(AuditEvent.objects.values())))

    def test_csrf_rejects_vault_mutation_without_touching_backend(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        client.get(self.url)
        csrf_token = client.cookies["csrftoken"].value
        form_data = {
            "action": "save",
            "service": "openai",
            "alias": "production",
            "secret": "csrf-protected-secret",
        }

        with patch(
            "enterprise.views.get_secret_vault",
            return_value=SecretVaultService(self.vault),
        ):
            self.assertEqual(client.post(self.url, form_data).status_code, 403)
            self.assertEqual(self.vault.secrets, {})
            response = client.post(
                self.url,
                form_data,
                HTTP_X_CSRFTOKEN=csrf_token,
            )

        self.assertRedirects(response, self.url)
        self.assertEqual(self.vault.secrets[("openai", "production")], "csrf-protected-secret")
        self.assertEqual(AuditEvent.objects.filter(object_type="boveda").count(), 2)

    def test_unsafe_backend_fails_closed_with_sanitized_error(self):
        secret = "never-echo-this-value"
        service = SecretVaultService(KeyringSecretVault(UnsupportedBackend()))

        with patch("enterprise.views.get_secret_vault", return_value=service):
            response = self.client.post(
                self.url,
                {
                    "action": "save",
                    "service": "openai",
                    "alias": "production",
                    "secret": secret,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "El almacén seguro del sistema no está disponible.")
        self.assertNotContains(response, secret)
        events = list(AuditEvent.objects.filter(object_type="boveda").order_by("id"))
        self.assertEqual([event.action for event in events], [
            "guardado_iniciado",
            "guardado_fallido",
        ])
        self.assertNotIn(secret, str(events))

    @override_settings(DEBUG=True)
    def test_technical_error_page_filters_sensitive_post_field(self):
        secret = "secret-hidden-from-django-debug-report"

        client = Client(raise_request_exception=False)
        client.force_login(self.user)
        with self.assertLogs("django.request", level="ERROR") as captured_logs:
            with patch(
                "enterprise.views.get_secret_vault",
                side_effect=RuntimeError("Vault initialization failed."),
            ):
                response = client.post(
                    self.url,
                    {
                        "action": "save",
                        "service": "openai",
                        "alias": "production",
                        "secret": secret,
                    },
                )

        self.assertEqual(response.status_code, 500)
        self.assertNotIn(secret.encode(), response.content)
        self.assertNotIn(secret, "\n".join(captured_logs.output))
        self.assertNotIn(secret, str(list(AuditEvent.objects.values())))

    def test_invalid_reference_and_secret_are_not_saved_or_echoed(self):
        secret = "unpersisted-secret-4be1"
        cases = (
            {"service": "unsupported", "alias": "prod", "secret": secret},
            {"service": "openai", "alias": "../prod", "secret": secret},
            {"service": "openai", "alias": "prod", "secret": ""},
            {"service": "openai", "alias": "prod", "secret": "x" * 4097},
        )

        with patch(
            "enterprise.views.get_secret_vault",
            return_value=SecretVaultService(self.vault),
        ):
            for data in cases:
                with self.subTest(data={key: value for key, value in data.items() if key != "secret"}):
                    response = self.client.post(
                        self.url,
                        {"action": "save", **data},
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertNotContains(response, secret)

        self.assertEqual(self.vault.secrets, {})
        self.assertEqual(AuditEvent.objects.count(), 0)
