import unittest

from enterprise.domain import (
    QueueSpec,
    RoutingRequest,
    RuleSpec,
    evaluate_rules,
    validate_golden_jsonl,
)


class RoutingDomainTests(unittest.TestCase):
    def test_selects_lowest_priority_matching_rule_case_insensitively(self):
        result = evaluate_rules(
            RoutingRequest("FACTURA pendiente", "persona@example.test", ""),
            [
                RuleSpec(1, "Later", "subject", "factura", 2, priority=20),
                RuleSpec(2, "First", "subject", "factura", 1, priority=10),
            ],
            [QueueSpec(1, "Facturación", destination_configured=True), QueueSpec(2, "General")],
        )

        self.assertEqual((result.queue_id, result.rule_id), (1, 2))
        self.assertTrue(result.destination_configured)

    def test_existing_match_fields_still_route(self):
        requests = {
            "subject": RoutingRequest("factura", "", ""),
            "sender": RoutingRequest("", "factura", ""),
            "body": RoutingRequest("", "", "factura"),
        }

        for match_field, request in requests.items():
            with self.subTest(match_field=match_field):
                result = evaluate_rules(
                    request,
                    [RuleSpec(1, "Existing", match_field, "factura", 1)],
                    [QueueSpec(1, "Facturación")],
                )

                self.assertEqual((result.queue_id, result.rule_id), (1, 1))

    def test_inactive_rule_or_queue_never_routes(self):
        result = evaluate_rules(
            RoutingRequest("factura", "", ""),
            [RuleSpec(1, "Rule", "subject", "factura", 1)],
            [QueueSpec(1, "Inactive", active=False)],
        )

        self.assertIsNone(result.queue_id)
        self.assertIsNone(result.rule_id)

    def test_invalid_rule_field_fails_closed_without_crashing(self):
        result = evaluate_rules(
            RoutingRequest("factura", "", ""),
            [RuleSpec(1, "Corrupt rule", "unknown", "factura", 1)],
            [QueueSpec(1, "Facturación")],
        )

        self.assertIsNone(result.queue_id)
        self.assertIsNone(result.rule_id)

    def test_comma_separated_terms_are_literal_case_insensitive_or_alternatives(self):
        result = evaluate_rules(
            RoutingRequest(
                "Consulta general",
                "persona@example.test",
                "Por favor, revisar el AVISO urgente.",
            ),
            [RuleSpec(1, "Urgente", "body", "  factura, aviso urgente ,, ", 1)],
            [QueueSpec(1, "Facturación")],
        )

        self.assertEqual((result.queue_id, result.rule_id), (1, 1))

    def test_match_terms_are_literal_not_patterns(self):
        result = evaluate_rules(
            RoutingRequest("La facturaX llegó", "", ""),
            [RuleSpec(1, "Literal", "subject", "factura.", 1)],
            [QueueSpec(1, "Facturación")],
        )

        self.assertIsNone(result.queue_id)
        self.assertIsNone(result.rule_id)

    def test_combined_field_checks_only_subject_and_body(self):
        ignored_sender = evaluate_rules(
            RoutingRequest("Consulta", "frase secreta", "Sin coincidencias"),
            [RuleSpec(1, "Combined", "subject_body", "frase secreta", 1)],
            [QueueSpec(1, "Facturación")],
        )
        matched_subject = evaluate_rules(
            RoutingRequest("FRASE secreta", "persona@example.test", "Consulta"),
            [RuleSpec(2, "Combined", "subject_body", "frase secreta", 1)],
            [QueueSpec(1, "Facturación")],
        )
        matched_body = evaluate_rules(
            RoutingRequest("Consulta", "persona@example.test", "FRASE secreta"),
            [RuleSpec(3, "Combined", "subject_body", "frase secreta", 1)],
            [QueueSpec(1, "Facturación")],
        )

        self.assertIsNone(ignored_sender.queue_id)
        self.assertEqual((matched_subject.queue_id, matched_subject.rule_id), (1, 2))
        self.assertEqual((matched_body.queue_id, matched_body.rule_id), (1, 3))

    def test_empty_comma_separated_terms_never_match(self):
        result = evaluate_rules(
            RoutingRequest("anything", "", "anything"),
            [RuleSpec(1, "Empty", "subject_body", " ,  , ", 1)],
            [QueueSpec(1, "Facturación")],
        )

        self.assertIsNone(result.queue_id)
        self.assertIsNone(result.rule_id)


class GoldenSetDomainTests(unittest.TestCase):
    def test_accepts_a_valid_case_without_returning_its_content(self):
        result = validate_golden_jsonl(
            '{"id":"CASE-1","subject":"private phrase","body":"private body",'
            '"expected":{"cola_destino":"facturacion","urgencia":"baja",'
            '"corte_servicio":false,"contiene_pii":false,"riesgo_seguridad":"ninguno"}}'
        )

        self.assertTrue(result.is_valid)
        self.assertEqual(result.case_count, 1)
        self.assertNotIn("private", repr(result))

    def test_rejects_duplicate_ids_and_invalid_json(self):
        row = (
            '{"id":"CASE-1","expected":{"cola_destino":"facturacion","urgencia":"baja",'
            '"corte_servicio":false,"contiene_pii":false,"riesgo_seguridad":"ninguno"}}'
        )
        result = validate_golden_jsonl(f"{row}\n{row}\nnot json")

        self.assertFalse(result.is_valid)
        self.assertTrue(any("duplicado" in error for error in result.errors))
        self.assertTrue(any("JSON no válido" in error for error in result.errors))


if __name__ == "__main__":
    unittest.main()
