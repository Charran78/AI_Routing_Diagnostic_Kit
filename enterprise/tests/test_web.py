from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.test import Client
from django.test import TestCase
from django.urls import reverse

from enterprise.forms import QueueForm, RuleForm
from enterprise.models import (
    AuditEvent,
    Department,
    RoutingPolicy,
    RoutingQueue,
    RoutingRule,
)
from enterprise.ports import LocalClassifierOutput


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

    def test_home_describes_optional_local_inference_and_links_policy(self):
        response = self.client.get(reverse("inicio"))

        self.assertContains(
            response,
            "La simulación puede consultar inferencia local opcional de Ollama",
        )
        self.assertContains(response, reverse("politica"))
        self.assertContains(response, "Política")
        self.assertNotContains(response, "no ejecuta inferencia")

    def test_policy_is_editable_from_ui_and_audited(self):
        policy_page = self.client.get(reverse("politica"))
        self.assertContains(policy_page, "antes de reglas o SLM")
        self.assertContains(policy_page, "La salida a cloud siempre queda bloqueada")

        response = self.client.post(
            reverse("politica"),
            {
                "confidence_threshold": 72,
                "require_human_on_pii": "on",
            },
        )

        self.assertRedirects(response, reverse("politica"))
        policy = RoutingPolicy.objects.get(pk=1)
        self.assertEqual(policy.confidence_threshold, 72)
        self.assertTrue(policy.require_human_on_pii)
        self.assertFalse(policy.require_human_on_medium_security)
        event = AuditEvent.objects.get(object_type="politica")
        self.assertEqual(event.snapshot["confidence_threshold"], 72)
        self.assertTrue(event.snapshot["require_human_on_pii"])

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

    def test_gatekeeper_simulation_supports_voice_outage_and_phishing_signals(self):
        voice_response = self.client.post(
            reverse("simulacion"),
            {
                "channel": "llamada",
                "sender": "llamada_entrante_07",
                "subject": "Transcripción llamada - Sin conexión",
                "body": "Se ha caido completamente el servicio en toda la oficina.",
                "use_slm": "on",
            },
        )
        self.assertEqual(voice_response.status_code, 200)
        self.assertContains(voice_response, "Revisión humana obligatoria")
        self.assertContains(voice_response, "Escalado humano inmediato")

        phishing_response = self.client.post(
            reverse("simulacion"),
            {
                "channel": "email",
                "sender": "pagos@finanzas-corp.es",
                "reply_to": "auditoria@otro-dominio.net",
                "auth_status": "fail",
                "subject": "Factura pendiente urgente",
                "body": "Valide en http://198.51.100.42/login su cuenta.",
                "use_slm": "on",
            },
        )
        self.assertEqual(phishing_response.status_code, 200)
        self.assertContains(phishing_response, "Revisión humana obligatoria")
        self.assertContains(phishing_response, "Salida a cloud bloqueada:</strong> Sí")

        latest_audit = AuditEvent.objects.filter(object_type="simulación").first()
        self.assertIsNotNone(latest_audit)
        self.assertEqual(latest_audit.snapshot["route_outcome"], "revision_humana")
        self.assertTrue(latest_audit.snapshot["cloud_blocked"])
        self.assertNotIn("198.51.100.42", str(latest_audit.snapshot))
        self.assertNotIn("finanzas-corp", str(latest_audit.snapshot))

    @patch("enterprise.views.OllamaLocalClassifier")
    def test_pii_simulation_uses_original_subject_and_body_but_never_audits_them(
        self,
        mock_classifier_cls: Mock,
    ) -> None:
        marker = "12345678Z"
        subject = f"Consulta sintética DNI {marker}"
        body = "Mensaje sintético autorizado para prueba: teléfono 612345678."
        mock_classifier_cls.return_value.classify.return_value = LocalClassifierOutput(
            queue_slug="facturacion",
            urgency="baja",
            service_outage=False,
            security_risk="ninguno",
            confidence=91,
            short_summary="Consulta sintética",
        )

        response = self.client.post(
            reverse("simulacion"),
            {
                "sender": "synthetic.sender@example.test",
                "reply_to": "synthetic.reply@example.test",
                "subject": subject,
                "body": body,
                "use_slm": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "SLM local (Ollama)")
        self.assertContains(response, "incluida PII")
        self.assertContains(response, "Revisión humana requerida:</strong> No")
        self.assertContains(response, "Salida a cloud bloqueada:</strong> Sí")
        classifier_input = mock_classifier_cls.return_value.classify.call_args.args[0]
        self.assertEqual(classifier_input.subject, subject)
        self.assertEqual(classifier_input.body, body)
        self.assertFalse(hasattr(classifier_input, "sender"))
        self.assertFalse(hasattr(classifier_input, "reply_to"))

        audit_snapshot = AuditEvent.objects.get(object_type="simulación").snapshot
        self.assertTrue(audit_snapshot["contains_pii"])
        self.assertTrue(audit_snapshot["cloud_blocked"])
        self.assertNotIn(marker, str(audit_snapshot))
        self.assertNotIn("612345678", str(audit_snapshot))
        self.assertNotIn(subject, str(audit_snapshot))
        self.assertNotIn(body, str(audit_snapshot))

    @patch("enterprise.views.OllamaLocalClassifier")
    def test_pii_policy_on_stops_before_slm_in_web_simulation(
        self,
        mock_classifier_cls: Mock,
    ) -> None:
        policy = RoutingPolicy.get_solo()
        policy.require_human_on_pii = True
        policy.save()

        response = self.client.post(
            reverse("simulacion"),
            {
                "sender": "synthetic.sender@example.test",
                "reply_to": "synthetic.reply@example.test",
                "subject": "Consulta sintética DNI 12345678Z",
                "body": "Mensaje sintético autorizado para prueba.",
                "use_slm": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Revisión humana obligatoria")
        self.assertContains(response, "Revisión humana requerida:</strong> Sí")
        mock_classifier_cls.return_value.classify.assert_not_called()
        audit_snapshot = AuditEvent.objects.get(object_type="simulación").snapshot
        self.assertEqual(audit_snapshot["route_outcome"], "revision_humana")
        self.assertTrue(audit_snapshot["contains_pii"])
        self.assertTrue(audit_snapshot["cloud_blocked"])
        self.assertNotIn("12345678Z", str(audit_snapshot))

    def test_simulation_error_report_redacts_submitted_pii(self) -> None:
        client = Client(raise_request_exception=False)
        client.force_login(self.user)
        marker = "12345678Z"
        body = f"Datos sintéticos para prueba con DNI {marker}."

        with patch(
            "enterprise.views.evaluate_gatekeeper",
            side_effect=RuntimeError("synthetic test failure"),
        ):
            response = client.post(
                reverse("simulacion"),
                {
                    "subject": f"Consulta sintética DNI {marker}",
                    "body": body,
                    "use_slm": "on",
                },
            )

        self.assertEqual(response.status_code, 500)
        self.assertNotIn(marker.encode(), response.content)
        self.assertNotIn(body.encode(), response.content)

    @patch("enterprise.views.OllamaLocalClassifier")
    def test_gatekeeper_simulation_uses_slm_and_handles_unavailable_slm(
        self,
        mock_classifier_cls: Mock,
    ):
        mock_classifier_cls.return_value.classify.return_value = LocalClassifierOutput(
            queue_slug="soporte_tecnico",
            urgency="alta",
            service_outage=True,
            security_risk="ninguno",
            confidence=91,
            short_summary="Error 503 intermitente",
        )
        negated_response = self.client.post(
            reverse("simulacion"),
            {
                "channel": "email",
                "sender": "it@logistica.es",
                "subject": "Error 503 intermitente",
                "body": "Falla el 30% pero no esta caido del todo.",
                "use_slm": "on",
            },
        )
        self.assertContains(negated_response, "Soporte técnico")
        self.assertContains(negated_response, "SLM local (Ollama)")
        self.assertContains(negated_response, "Corte de servicio:</strong> No")

        mock_classifier_cls.return_value.classify.return_value = LocalClassifierOutput(
            queue_slug="escalado_humano_inmediato",
            urgency="media",
            service_outage=False,
            security_risk="ninguno",
            confidence=0,
            unavailable=True,
            error_reason="slm_local_no_disponible",
        )
        down_response = self.client.post(
            reverse("simulacion"),
            {
                "channel": "email",
                "sender": "persona@cliente.es",
                "subject": "Consulta sin regla",
                "body": "Necesito ayuda con mi cuenta y DNI 12345678Z.",
                "use_slm": "on",
            },
        )
        self.assertEqual(down_response.status_code, 200)
        self.assertContains(down_response, "SLM local no disponible")
        self.assertContains(down_response, "Contiene PII:</strong> Sí (dni_nie)")
