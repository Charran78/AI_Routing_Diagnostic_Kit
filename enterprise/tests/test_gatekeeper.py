import json
import unittest
from dataclasses import fields
from unittest.mock import Mock, patch

import requests

from enterprise.adapters import OllamaLocalClassifier
from enterprise.domain import (
    QueueSpec,
    RoutingRequest,
    RuleSpec,
    evaluate_gatekeeper,
)
from enterprise.ports import LocalClassifierInput, LocalClassifierOutput


class StubLocalClassifier:
    def __init__(self, output: LocalClassifierOutput) -> None:
        self.output = output
        self.calls: list[LocalClassifierInput] = []

    def classify(self, item: LocalClassifierInput) -> LocalClassifierOutput:
        self.calls.append(item)
        return self.output


class GatekeeperDomainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.queues = [
            QueueSpec(1, "Facturación", slug="facturacion"),
            QueueSpec(2, "Soporte técnico", slug="soporte-tecnico"),
            QueueSpec(3, "Atención general", slug="atencion-general"),
        ]
        self.rules = [
            RuleSpec(1, "Factura en asunto", "subject", "factura", 1, priority=10),
        ]

    def test_case_1_deterministic_rule_resolves_without_calling_slm(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput("atencion_general", "baja", False, "ninguno", 90)
        )
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Copia de factura de octubre",
                sender="cliente@acme.es",
                body="Enviadme el PDF de mi factura de octubre.",
                channel="email",
            ),
            self.rules,
            self.queues,
            slm_classifier=stub,
        )

        self.assertEqual(decision.route_outcome, "regla_local")
        self.assertEqual(decision.queue_id, 1)
        self.assertEqual(decision.rule_id, 1)
        self.assertFalse(decision.human_review_required)
        self.assertEqual(len(stub.calls), 0)

    def test_case_2_pii_blocks_cloud_and_escalates_when_low_confidence(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput("facturacion", "media", False, "ninguno", 45)
        )
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Cambio de domiciliación",
                sender="carlos@consultora.es",
                body="Mi DNI es 12345678Z y el nuevo IBAN es ES9121000418450200051332.",
                channel="email",
            ),
            self.rules,
            self.queues,
            slm_classifier=stub,
        )

        self.assertTrue(decision.contains_pii)
        self.assertEqual(decision.pii_types, ("dni_nie", "iban"))
        self.assertTrue(decision.cloud_blocked)
        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)
        self.assertIn("pii_detectada_bloqueo_cloud", decision.reasons)

    def test_pii_is_sent_unchanged_to_local_slm_when_human_policy_is_off(self) -> None:
        subject = "Consulta sintética con DNI 12345678Z"
        body = "Caso de prueba autorizado; IBAN sintético ES9121000418450200051332."
        stub = StubLocalClassifier(
            LocalClassifierOutput("atencion_general", "baja", False, "ninguno", 91)
        )

        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject=subject,
                sender="synthetic.sender@example.test",
                reply_to="synthetic.reply@example.test",
                body=body,
            ),
            [],
            self.queues,
            slm_classifier=stub,
            require_human_on_pii=False,
        )

        self.assertEqual(len(stub.calls), 1)
        classifier_input = stub.calls[0]
        self.assertEqual(classifier_input.subject, subject)
        self.assertEqual(classifier_input.body, body)
        self.assertEqual(classifier_input.channel, "email")
        self.assertEqual(
            {field.name for field in fields(classifier_input)},
            {"channel", "subject", "body", "allowed_queues"},
        )
        self.assertEqual(decision.route_outcome, "slm_local")
        self.assertTrue(decision.contains_pii)
        self.assertTrue(decision.cloud_blocked)
        self.assertFalse(decision.human_review_required)

    def test_pii_policy_on_escalates_before_invoking_local_slm(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput("atencion_general", "baja", False, "ninguno", 91)
        )

        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Consulta sintética con DNI 12345678Z",
                sender="synthetic.sender@example.test",
                reply_to="synthetic.reply@example.test",
                body="Caso de prueba autorizado.",
            ),
            [],
            self.queues,
            slm_classifier=stub,
            require_human_on_pii=True,
        )

        self.assertEqual(stub.calls, [])
        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.contains_pii)
        self.assertTrue(decision.cloud_blocked)
        self.assertTrue(decision.human_review_required)

    def test_ambiguous_normalized_queue_slugs_are_not_offered_to_the_slm(self) -> None:
        queues = [
            QueueSpec(10, "Cola con guion", slug="service-desk"),
            QueueSpec(11, "Cola con guion bajo", slug="service_desk"),
        ]
        stub = StubLocalClassifier(
            LocalClassifierOutput("service_desk", "baja", False, "ninguno", 90)
        )

        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Consulta general",
                sender="client@example.test",
                body="Necesito ayuda con una consulta.",
                channel="email",
            ),
            [],
            queues,
            slm_classifier=stub,
        )

        self.assertNotIn("service_desk", stub.calls[0].allowed_queues)
        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)
        self.assertIn("alias_cola_ambiguo", decision.reasons)

    def test_case_3a_voice_outage_escalates_immediately(self) -> None:
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Transcripción llamada - Sin conexión",
                sender="llamada_entrante_07",
                body="Se ha caído completamente el servicio en toda la oficina.",
                channel="llamada",
            ),
            self.rules,
            self.queues,
        )

        self.assertTrue(decision.service_outage)
        self.assertEqual(decision.urgency, "critica")
        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)
        self.assertIn("corte_servicio_detectado", decision.reasons)

    def test_case_3b_explicit_negation_protects_against_false_outage(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput(
                "soporte_tecnico",
                "alta",
                True,
                "ninguno",
                91,
                short_summary="Error 503 intermitente en API",
            )
        )
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Error 503 intermitente",
                sender="it@logistica.es",
                body="Falla el 30% de peticiones pero no está caído del todo.",
                channel="email",
            ),
            self.rules,
            self.queues,
            slm_classifier=stub,
        )

        self.assertFalse(decision.service_outage)
        self.assertEqual(decision.route_outcome, "slm_local")
        self.assertEqual(decision.queue_id, 2)
        self.assertFalse(decision.human_review_required)
        self.assertIn("negacion_corte_servicio", decision.reasons)

    def test_affirmed_outage_after_a_negation_still_escalates(self) -> None:
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Estado del servicio",
                sender="cliente@acme.es",
                body=(
                    "No hay corte total al inicio, pero ahora sí se ha caído "
                    "el servicio."
                ),
            ),
            self.rules,
            self.queues,
        )

        self.assertTrue(decision.service_outage)
        self.assertEqual(decision.urgency, "critica")
        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)

    def test_case_4_security_signals_force_human_review_and_block_cloud(self) -> None:
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Reenvío urgente transferencia",
                sender="pagos@finanzas-corp.es",
                reply_to="auditoria@otro-dominio.net",
                body="Acceda a http://198.51.100.42/login para validar su cuenta.",
                channel="email",
            ),
            self.rules,
            self.queues,
        )

        self.assertEqual(decision.security_risk, "alto")
        self.assertEqual(decision.urgency, "critica")
        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)
        self.assertTrue(decision.cloud_blocked)
        self.assertIn("enlace_ip", decision.reasons)
        self.assertIn("discrepancia_reply_to", decision.reasons)

    def test_case_5a_low_confidence_without_risk_stops_at_local_boundary(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput("atencion_general", "baja", False, "ninguno", 42)
        )
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Consulta ambigua",
                sender="persona@cliente.es",
                body="No sé bien a qué departamento dirigir esto.",
                channel="email",
            ),
            self.rules,
            self.queues,
            slm_classifier=stub,
        )

        self.assertEqual(decision.route_outcome, "cloud_necesario")
        self.assertTrue(decision.human_review_required)
        self.assertTrue(decision.cloud_blocked)
        self.assertIn("baja_confianza_detenido_en_local", decision.reasons)

    def test_case_5b_invalid_slm_output_fails_safely_to_human_review(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput(
                "escalado_humano_inmediato",
                "media",
                False,
                "ninguno",
                0,
                parse_error=True,
                error_reason="slm_respuesta_invalida",
            )
        )
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Consulta sin regla",
                sender="persona@cliente.es",
                body="Quería información sobre vuestros servicios.",
                channel="email",
            ),
            self.rules,
            self.queues,
            slm_classifier=stub,
        )

        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)
        self.assertTrue(decision.cloud_blocked)
        self.assertIn("slm_respuesta_invalida", decision.reasons)

    def test_case_5c_unavailable_slm_fails_safely_to_human_review(self) -> None:
        stub = StubLocalClassifier(
            LocalClassifierOutput(
                "escalado_humano_inmediato",
                "media",
                False,
                "ninguno",
                0,
                unavailable=True,
                error_reason="slm_local_no_disponible",
            )
        )
        decision = evaluate_gatekeeper(
            RoutingRequest(
                subject="Consulta sin regla",
                sender="persona@cliente.es",
                body="Quería información sobre vuestros servicios.",
                channel="email",
            ),
            self.rules,
            self.queues,
            slm_classifier=stub,
        )

        self.assertEqual(decision.route_outcome, "revision_humana")
        self.assertTrue(decision.human_review_required)
        self.assertTrue(decision.cloud_blocked)
        self.assertIn("slm_local_no_disponible", decision.reasons)


class OllamaAdapterTests(unittest.TestCase):
    @staticmethod
    def _response(body: object, *, status_code: int = 200) -> Mock:
        mock_response = Mock()
        mock_response.status_code = status_code
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = body
        return mock_response

    @staticmethod
    def _envelope(raw_response: str, *, done: object = True) -> dict[str, object]:
        return {"response": raw_response, "done": done}

    @staticmethod
    def _valid_result() -> dict[str, object]:
        return {
            "cola_destino": "soporte_tecnico",
            "urgencia": "alta",
            "corte_servicio": False,
            "riesgo_seguridad": "ninguno",
            "confianza": 91,
            "resumen_corto": "Error 503 intermitente",
        }

    @patch("enterprise.adapters.requests.Session")
    def test_rejects_truncated_json_from_ollama(self, mock_session_class: Mock) -> None:
        session = Mock()
        mock_session_class.return_value = session
        session.post.return_value = self._response(
            self._envelope(
                (
                    '{"cola_destino":"soporte_tecnico","urgencia":"alta",'
                    '"corte_servicio":false,"riesgo_seguridad":"ninguno",'
                    '"confianza":91,"resumen_corto":"Error 503'
                )
            )
        )

        adapter = OllamaLocalClassifier(base_url="http://localhost:11434")
        output = adapter.classify(
            LocalClassifierInput(
                channel="email",
                subject="Error 503",
                body="Falla el 30%",
                allowed_queues=("facturacion", "soporte_tecnico"),
            )
        )

        self.assertFalse(output.unavailable)
        self.assertTrue(output.parse_error)
        self.assertEqual(output.error_reason, "slm_respuesta_invalida")
        self.assertFalse(session.trust_env)
        session.post.assert_called_once()
        self.assertFalse(session.post.call_args.kwargs["allow_redirects"])

    @patch("enterprise.adapters.requests.Session")
    def test_parses_complete_strict_json_from_ollama(
        self,
        mock_session_class: Mock,
    ) -> None:
        session = Mock()
        session.post.return_value = self._response(
            self._envelope(json.dumps(self._valid_result()))
        )
        mock_session_class.return_value = session

        output = OllamaLocalClassifier(base_url="http://localhost:11434").classify(
            LocalClassifierInput(
                channel="email",
                subject="Error 503",
                body="Falla el 30%",
                allowed_queues=("facturacion", "soporte_tecnico"),
            )
        )

        self.assertFalse(output.unavailable)
        self.assertFalse(output.parse_error)
        self.assertEqual(output.queue_slug, "soporte_tecnico")
        self.assertEqual(output.confidence, 91)

    @patch("enterprise.adapters.requests.Session")
    def test_incomplete_ollama_generation_is_a_parse_error(
        self,
        mock_session_class: Mock,
    ) -> None:
        raw_response = json.dumps(self._valid_result())
        for envelope in (
            self._envelope(raw_response, done=False),
            {"response": raw_response},
        ):
            with self.subTest(envelope=envelope):
                session = Mock()
                session.post.return_value = self._response(envelope)
                mock_session_class.return_value = session

                output = OllamaLocalClassifier(
                    base_url="http://127.0.0.1:11434"
                ).classify(
                    LocalClassifierInput(
                        channel="email",
                        subject="Hola",
                        body="Consulta",
                        allowed_queues=("soporte_tecnico",),
                    )
                )

                self.assertTrue(output.parse_error)
                self.assertEqual(output.error_reason, "slm_respuesta_invalida")

    @patch("enterprise.adapters.requests.Session")
    def test_connection_error_returns_unavailable_flag(
        self,
        mock_session_class: Mock,
    ) -> None:
        session = Mock()
        session.post.side_effect = requests.ConnectionError("connection refused")
        mock_session_class.return_value = session

        adapter = OllamaLocalClassifier(base_url="http://localhost:11434")
        output = adapter.classify(
            LocalClassifierInput(
                channel="email",
                subject="Hola",
                body="Consulta",
                allowed_queues=("facturacion",),
            )
        )

        self.assertTrue(output.unavailable)
        self.assertEqual(output.error_reason, "slm_local_no_disponible")

    @patch("enterprise.adapters.requests.Session")
    def test_remote_or_malformed_urls_are_rejected_without_request(
        self,
        mock_session_class: Mock,
    ) -> None:
        for base_url in (
            "https://ollama.example.test",
            "http://user:password@localhost:11434",
            "not a URL",
        ):
            with self.subTest(base_url=base_url):
                mock_session_class.reset_mock()
                output = OllamaLocalClassifier(base_url=base_url).classify(
                    LocalClassifierInput(
                        channel="email",
                        subject="Hola",
                        body="Consulta",
                        allowed_queues=("facturacion",),
                    )
                )

                self.assertTrue(output.unavailable)
                self.assertEqual(output.error_reason, "slm_url_no_valida")
                mock_session_class.assert_not_called()

    @patch("enterprise.adapters.requests.Session")
    def test_redirect_is_not_followed_and_returns_unavailable(
        self,
        mock_session_class: Mock,
    ) -> None:
        session = Mock()
        session.post.return_value = self._response({}, status_code=302)
        mock_session_class.return_value = session

        output = OllamaLocalClassifier(base_url="http://127.0.0.1:11434").classify(
            LocalClassifierInput(
                channel="email",
                subject="Hola",
                body="Consulta",
                allowed_queues=("facturacion",),
            )
        )

        self.assertTrue(output.unavailable)
        self.assertEqual(output.error_reason, "slm_local_no_disponible")
        session.post.assert_called_once()
        self.assertFalse(session.post.call_args.kwargs["allow_redirects"])

    @patch("enterprise.adapters.requests.Session")
    def test_non_object_outer_json_is_a_parse_error(
        self,
        mock_session_class: Mock,
    ) -> None:
        session = Mock()
        session.post.return_value = self._response(["not", "an", "object"])
        mock_session_class.return_value = session

        output = OllamaLocalClassifier(base_url="http://127.0.0.1:11434").classify(
            LocalClassifierInput(
                channel="email",
                subject="Hola",
                body="Consulta",
                allowed_queues=("facturacion",),
            )
        )

        self.assertTrue(output.parse_error)
        self.assertEqual(output.error_reason, "slm_respuesta_invalida")

    @patch("enterprise.adapters.requests.Session")
    def test_missing_or_invalid_confidence_is_a_parse_error(
        self,
        mock_session_class: Mock,
    ) -> None:
        for confidence in ("missing", "string", "bool", -1, 101):
            with self.subTest(confidence=confidence):
                result = self._valid_result()
                if confidence == "missing":
                    result.pop("confianza")
                else:
                    result["confianza"] = {
                        "string": "91",
                        "bool": True,
                        -1: -1,
                        101: 101,
                    }[confidence]
                session = Mock()
                session.post.return_value = self._response(
                    self._envelope(json.dumps(result))
                )
                mock_session_class.return_value = session

                output = OllamaLocalClassifier(
                    base_url="http://127.0.0.1:11434"
                ).classify(
                    LocalClassifierInput(
                        channel="email",
                        subject="Hola",
                        body="Consulta",
                        allowed_queues=("soporte_tecnico",),
                    )
                )

                self.assertTrue(output.parse_error)
                self.assertEqual(output.error_reason, "slm_respuesta_invalida")

    @patch("enterprise.adapters.requests.Session")
    def test_each_required_field_is_required(
        self,
        mock_session_class: Mock,
    ) -> None:
        for field in self._valid_result():
            with self.subTest(missing_field=field):
                result = self._valid_result()
                result.pop(field)
                session = Mock()
                session.post.return_value = self._response(
                    self._envelope(json.dumps(result))
                )
                mock_session_class.return_value = session

                output = OllamaLocalClassifier(
                    base_url="http://127.0.0.1:11434"
                ).classify(
                    LocalClassifierInput(
                        channel="email",
                        subject="Hola",
                        body="Consulta",
                        allowed_queues=("soporte_tecnico",),
                    )
                )

                self.assertTrue(output.parse_error)
                self.assertEqual(output.error_reason, "slm_respuesta_invalida")

    @patch("enterprise.adapters.requests.Session")
    def test_wrong_field_types_and_values_are_parse_errors(
        self,
        mock_session_class: Mock,
    ) -> None:
        invalid_fields = (
            ("cola_destino", 1),
            ("cola_destino", "unknown_queue"),
            ("urgencia", 1),
            ("urgencia", []),
            ("urgencia", "urgente"),
            ("corte_servicio", "false"),
            ("riesgo_seguridad", 1),
            ("riesgo_seguridad", []),
            ("riesgo_seguridad", "critico"),
            ("resumen_corto", 1),
            ("resumen_corto", ""),
        )
        for field, value in invalid_fields:
            with self.subTest(field=field, value=value):
                result = self._valid_result()
                result[field] = value
                session = Mock()
                session.post.return_value = self._response(
                    self._envelope(json.dumps(result))
                )
                mock_session_class.return_value = session

                output = OllamaLocalClassifier(
                    base_url="http://127.0.0.1:11434"
                ).classify(
                    LocalClassifierInput(
                        channel="email",
                        subject="Hola",
                        body="Consulta",
                        allowed_queues=("soporte_tecnico",),
                    )
                )

                self.assertTrue(output.parse_error)
                self.assertEqual(output.error_reason, "slm_respuesta_invalida")


if __name__ == "__main__":
    unittest.main()
