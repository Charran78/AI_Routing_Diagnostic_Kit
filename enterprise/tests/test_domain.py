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
