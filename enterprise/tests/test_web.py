from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.test import Client
from django.test import TestCase
from django.urls import reverse

from enterprise.forms import QueueForm, RuleForm
from enterprise.models import AuditEvent, Department, RoutingQueue, RoutingRule


class EnterpriseWebTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="local-admin",
            password="test-password-strong",
        )
        self.client.force_login(self.user)

    def test_configuration_pages_require_authentication(self):
        self.client.logout()
        response = self.client.get(reverse("inicio"))

        self.assertRedirects(response, f"{reverse('login')}?next={reverse('inicio')}")

    def test_department_creation_writes_audit_event(self):
        response = self.client.post(
            reverse("departamento_nuevo"),
            {
                "name": "Legal",
                "slug": "legal",
                "description": "Equipo legal",
                "active": "on",
            },
        )

        self.assertRedirects(response, reverse("departamentos"))
        event = AuditEvent.objects.get(object_type="departamento")
        self.assertEqual(event.actor, f"user:{self.user.pk}")
        self.assertEqual(event.action, "crear")
        self.assertEqual(len(event.snapshot["configuration_fingerprint"]), 64)
        self.assertNotIn("local-admin", event.actor)

    def test_configuration_post_requires_a_valid_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        url = reverse("departamento_nuevo")
        data = {
            "name": "Seguridad",
            "slug": "seguridad",
            "description": "",
            "active": "on",
        }

        self.assertEqual(client.get(url).status_code, 200)
        csrf_token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(url, data).status_code, 403)

        response = client.post(url, data, HTTP_X_CSRFTOKEN=csrf_token)

        self.assertRedirects(response, reverse("departamentos"))
        self.assertTrue(Department.objects.filter(slug="seguridad").exists())

    def test_forms_validate_destinations_and_rule_fields(self):
        department = Department.objects.get(slug="administracion")
        queue_data = {
            "name": "Cobros",
            "slug": "cobros",
            "department": department.pk,
            "email_destination": "not-an-email",
            "active": "on",
        }
        self.assertFalse(QueueForm(data=queue_data).is_valid())
        queue_data["email_destination"] = "billing@example.test"
        self.assertTrue(QueueForm(data=queue_data).is_valid())

        self.assertFalse(
            RuleForm(
                data={
                    "name": "Sin condición",
                    "match_field": "unsupported",
                    "match_value": "x",
                    "queue": RoutingQueue.objects.first().pk,
                    "priority": 1,
                    "active": "on",
                }
            ).is_valid()
        )

    def test_rule_form_help_and_combined_rule_simulation(self):
        form_response = self.client.get(reverse("regla_nueva"))
        self.assertContains(form_response, "Asunto + contenido")
        self.assertContains(form_response, "alternativas OR literales")
        self.assertContains(form_response, "no en el remitente ni en las cabeceras")

        queue = RoutingQueue.objects.get(slug="facturacion")
        create_response = self.client.post(
            reverse("regla_nueva"),
            {
                "name": "Incidencias urgentes",
                "match_field": "subject_body",
                "match_value": "urgente, caída del servicio",
                "queue": queue.pk,
                "priority": 1,
                "active": "on",
            },
        )

        self.assertRedirects(create_response, reverse("reglas"))
        rule = RoutingRule.objects.get(name="Incidencias urgentes")
        self.assertEqual(rule.match_field, "subject_body")
        self.assertEqual(rule.match_value, "urgente, caída del servicio")

        sender_only_response = self.client.post(
            reverse("simulacion"),
            {
                "sender": "urgente@example.test",
                "subject": "Consulta",
                "body": "Sin coincidencias",
            },
        )
        self.assertContains(
            sender_only_response,
            "Ninguna regla coincidió; no se asignó una cola.",
        )

        body_response = self.client.post(
            reverse("simulacion"),
            {
                "sender": "persona@example.test",
                "subject": "Consulta",
                "body": "La CAÍDA del servicio requiere atención.",
            },
        )
        self.assertContains(body_response, "Facturación")

    def test_decision_audit_contains_only_redacted_identifiers(self):
        queue = RoutingQueue.objects.get(slug="facturacion")
        queue.email_destination = "billing@example.test"
        queue.save()

        response = self.client.post(
            reverse("simulacion"),
            {
                "sender": "person@example.test",
                "subject": "Factura confidencial",
                "body": "texto privado de prueba",
            },
        )

        self.assertContains(response, "Facturación")
        self.assertContains(response, "billing@example.test")
        event = AuditEvent.objects.get(object_type="simulación")
        self.assertEqual(event.snapshot["queue_id"], queue.pk)
        self.assertEqual(len(event.snapshot["configuration_fingerprint"]), 64)
        self.assertNotIn("texto privado", str(event.snapshot))
        self.assertNotIn("person@example.test", str(event.snapshot))
        self.assertNotIn("billing@example.test", str(event.snapshot))

    def test_golden_upload_is_validated_but_not_persisted(self):
        payload = (
            '{"id":"OWN-1","subject":"dato confidencial","body":"texto confidencial",'
            '"expected":{"cola_destino":"facturacion","urgencia":"baja",'
            '"corte_servicio":false,"contiene_pii":false,"riesgo_seguridad":"ninguno"}}'
        )
        upload = SimpleUploadedFile("cases.jsonl", payload.encode("utf-8"))

        response = self.client.post(reverse("golden_set"), {"file": upload})

        self.assertContains(response, "1 casos JSONL válidos")
        event = AuditEvent.objects.get(object_type="golden_set")
        self.assertEqual(event.snapshot, {"case_count": 1})
        self.assertNotIn("confidencial", str(event.snapshot))

    def test_invalid_jsonl_and_oversized_upload_are_rejected_without_persistence(self):
        marker = "private-upload-marker-72cf"
        invalid_upload = SimpleUploadedFile(
            "invalid.jsonl",
            f'{{"id":"{marker}", invalid json}}'.encode("utf-8"),
        )
        invalid_response = self.client.post(
            reverse("golden_set"),
            {"file": invalid_upload},
        )
        self.assertEqual(invalid_response.status_code, 200)
        self.assertContains(invalid_response, "JSON no válido")
        self.assertNotContains(invalid_response, marker)

        valid_case = (
            b'{"id":"LARGE-1","expected":{"cola_destino":"facturacion",'
            b'"urgencia":"baja","corte_servicio":false,"contiene_pii":false,'
            b'"riesgo_seguridad":"ninguno"}}\n'
        )
        large_upload = SimpleUploadedFile(
            "large.jsonl",
            valid_case + b" " * (2 * 1024 * 1024),
        )
        large_response = self.client.post(
            reverse("golden_set"),
            {"file": large_upload},
        )
        self.assertContains(large_response, "no puede superar 2 MiB")
        self.assertEqual(AuditEvent.objects.filter(object_type="golden_set").count(), 0)

    def test_security_headers_and_password_validators_are_active(self):
        response = self.client.get(reverse("inicio"))

        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        with self.assertRaises(ValidationError):
            validate_password("password", self.user)

    def test_audit_ledger_rejects_mutation_and_delete(self):
        event = AuditEvent.objects.create(
            actor="local-admin",
            action="test",
            object_type="test",
            object_id="1",
        )
        event.action = "changed"
        with self.assertRaises(TypeError):
            event.save()
        with self.assertRaises(TypeError):
            AuditEvent.objects.filter(pk=event.pk).update(action="changed")
        with self.assertRaises(TypeError):
            event.delete()
        with self.assertRaises(TypeError):
            AuditEvent.objects.filter(pk=event.pk).delete()

    def test_audit_page_is_read_only_and_available(self):
        response = self.client.get(reverse("auditoria"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ledger de auditoría")
