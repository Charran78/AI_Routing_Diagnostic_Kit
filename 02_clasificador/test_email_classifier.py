import json
import unittest
from unittest.mock import MagicMock, patch

from email_classifier import (
    OUTPUT_SCHEMA,
    apply_governance_guardrails,
    classify_with_ollama,
)


class ClassifyWithOllamaTests(unittest.TestCase):
    @patch("email_classifier.requests.post")
    def test_prompt_matches_schema_and_security_risk_reaches_guardrails(
        self, mock_post: MagicMock
    ) -> None:
        response = mock_post.return_value
        response.json.return_value = {
            "response": json.dumps(
                {
                    "cola_destino": "atencion_general",
                    "urgencia": "media",
                    "corte_servicio": False,
                    "riesgo_seguridad": "alto",
                    "confianza": 90,
                    "resumen_corto": "Posible phishing.",
                }
            )
        }
        item = {"subject": "Verifica tu cuenta", "body": "Enlace sospechoso"}

        result = classify_with_ollama(item, {"computed_risk": "ninguno"})
        request_payload = mock_post.call_args.kwargs["json"]
        prompt = request_payload["prompt"]

        self.assertEqual(request_payload["format"], OUTPUT_SCHEMA)
        self.assertIn("6 claves exactas", prompt)
        for key in OUTPUT_SCHEMA["required"]:
            self.assertIn(f'"{key}"', prompt)

        guarded = apply_governance_guardrails(
            item,
            result,
            [],
            {"computed_risk": "ninguno"},
        )
        self.assertEqual(guarded["riesgo_seguridad"], "alto")
        self.assertEqual(guarded["cola_destino"], "escalado_humano_inmediato")


if __name__ == "__main__":
    unittest.main()
