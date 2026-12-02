import hmac
import json
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from enterprise.domain import validate_golden_jsonl
from enterprise.evaluation import EvaluatedCase, confusion_metrics, summarize_cases
from enterprise.management.commands.evaluate_golden_set import _is_network_path
from enterprise.models import Department, RoutingQueue
from enterprise.ports import LocalClassifierOutput


class PureEvaluationMetricTests(SimpleTestCase):
    def test_class_without_support_and_undefined_precision_are_not_zero(self):
        result = confusion_metrics([("supported", "supported")], ["unsupported"])
        unsupported = next(
            item
            for item in result["per_class"]
            if item["label"] == "unsupported"
        )

        self.assertEqual(unsupported["support"], 0)
        self.assertEqual(unsupported["support_status"], "sin_soporte")
        self.assertIsNone(unsupported["precision"]["value"])
        self.assertFalse(unsupported["precision"]["available"])
        self.assertEqual(unsupported["specificity"]["value"], 1.0)

    def test_zero_metrics_are_available_values_when_their_denominators_exist(self):
        result = confusion_metrics([("actual", "other")])
        other = next(item for item in result["per_class"] if item["label"] == "other")

        self.assertEqual(other["precision"]["value"], 0.0)
        self.assertTrue(other["precision"]["available"])
        self.assertEqual(other["specificity"]["value"], 0.0)
        self.assertTrue(other["specificity"]["available"])

    def test_route_metrics_use_only_cases_with_expected_route(self):
        cases = [
            EvaluatedCase(
                case_id="case-0001",
                expected_queue="billing",
                expected_urgency="baja",
                expected_risk="ninguno",
                expected_pii=False,
                expected_outage=False,
                expected_route="regla_local",
                predicted_queue="billing",
                predicted_urgency="baja",
                predicted_risk="ninguno",
                predicted_pii=False,
                predicted_outage=False,
                predicted_route="regla_local",
                human_review_required=False,
                cloud_blocked=False,
                latency_ms=1.0,
            ),
            EvaluatedCase(
                case_id="case-0002",
                expected_queue="support",
                expected_urgency="media",
                expected_risk="ninguno",
                expected_pii=False,
                expected_outage=False,
                expected_route=None,
                predicted_queue="support",
                predicted_urgency="media",
                predicted_risk="ninguno",
                predicted_pii=False,
                predicted_outage=False,
                predicted_route="revision_humana",
                human_review_required=True,
                cloud_blocked=True,
                latency_ms=2.0,
            ),
        ]

        summary = summarize_cases(cases, ["billing", "support"])

        self.assertEqual(summary["metrics"]["route"]["sample_count"], 1)
        self.assertEqual(summary["route_distribution"]["revision_humana"]["count"], 1)
        self.assertEqual(summary["escalation"]["sample_count"], 2)
        self.assertEqual(summary["escalation"]["human_review"]["rate"], 0.5)
        self.assertEqual(summary["latency"]["median_ms"], 1.5)
        self.assertEqual(summary["latency"]["p95_ms"], 2.0)

    def test_route_metrics_are_explicitly_unavailable_without_route_labels(self):
        case = EvaluatedCase(
            case_id="case-0001",
            expected_queue="billing",
            expected_urgency="baja",
            expected_risk="ninguno",
            expected_pii=False,
            expected_outage=False,
            expected_route=None,
            predicted_queue="billing",
            predicted_urgency="baja",
            predicted_risk="ninguno",
            predicted_pii=False,
            predicted_outage=False,
            predicted_route="regla_local",
            human_review_required=False,
            cloud_blocked=False,
            latency_ms=1.25,
        )

        summary = summarize_cases([case], ["billing"])

        self.assertFalse(summary["metrics"]["route"]["available"])
        self.assertEqual(
            summary["metrics"]["route"]["reason"],
            "expected.route_not_provided",
        )

    def test_escalation_reasons_are_aggregated_as_safe_codes_only(self):
        case = EvaluatedCase(
            case_id="case-0001",
            expected_queue="billing",
            expected_urgency="baja",
            expected_risk="ninguno",
            expected_pii=True,
            expected_outage=False,
            expected_route=None,
            predicted_queue="human",
            predicted_urgency="alta",
            predicted_risk="ninguno",
            predicted_pii=True,
            predicted_outage=False,
            predicted_route="revision_humana",
            human_review_required=True,
            cloud_blocked=True,
            latency_ms=1.0,
            decision_reasons=(
                "pii_detectada_bloqueo_cloud",
                "private-dynamic-reason",
            ),
        )

        summary = summarize_cases([case], ["billing", "human"])

        self.assertEqual(
            summary["escalation"]["reasons"],
            {"pii_detectada_bloqueo_cloud": 1},
        )


class GoldenSetEvaluationCommandTests(TestCase):
    @staticmethod
    def _record(
        *,
        source_id: str,
        subject: str,
        body: str,
        queue: str = "facturacion",
        route: str | None = None,
        contains_pii: bool = False,
    ) -> dict[str, object]:
        expected: dict[str, object] = {
            "cola_destino": queue,
            "urgencia": "baja",
            "corte_servicio": False,
            "contiene_pii": contains_pii,
            "riesgo_seguridad": "ninguno",
        }
        if route is not None:
            expected["route"] = route
        return {
            "id": source_id,
            "canal": "email",
            "from": "source-sender-private@example.test",
            "reply_to": "source-reply-private@example.test",
            "subject": subject,
            "body": body,
            "expected": expected,
        }

    @staticmethod
    def _jsonl(*records: dict[str, object]) -> bytes:
        return (
            "\n".join(json.dumps(record) for record in records) + "\n"
        ).encode("utf-8")

    def _run_command(
        self,
        directory: str,
        content: bytes,
        *,
        use_slm: bool = False,
    ) -> tuple[Path, str]:
        input_path = Path(directory) / "golden.jsonl"
        output_path = Path(directory) / "report.json"
        input_path.write_bytes(content)
        call_command(
            "evaluate_golden_set",
            input=str(input_path),
            output=str(output_path),
            use_slm=use_slm,
        )
        return output_path, output_path.read_text(encoding="utf-8")

    def test_incomplete_and_duplicate_datasets_fail_without_partial_report(self):
        invalid_records = (
            b'{"id":"DUPLICATE","expected":{"cola_destino":"facturacion",'
            b'"urgencia":"baja","corte_servicio":false,"contiene_pii":false,'
            b'"riesgo_seguridad":"ninguno"}}\n'
            b'{"id":"DUPLICATE","expected":{"cola_destino":"facturacion",'
            b'"urgencia":"baja","corte_servicio":false,"contiene_pii":false,'
            b'"riesgo_seguridad":"ninguno"}}\n'
        )
        incomplete = b'{"id":"INCOMPLETE","subject":"private"}\n'

        with tempfile.TemporaryDirectory() as directory:
            for payload in (invalid_records, incomplete):
                input_path = Path(directory) / "invalid.jsonl"
                output_path = Path(directory) / "invalid-report.json"
                input_path.write_bytes(payload)
                with self.subTest(payload=payload), self.assertRaises(CommandError):
                    call_command(
                        "evaluate_golden_set",
                        input=str(input_path),
                        output=str(output_path),
                    )
                self.assertFalse(output_path.exists())

    def test_dataset_byte_and_case_limits_fail_without_partial_report(self):
        valid_record = self._record(
            source_id="limit-source-id",
            subject="Consulta",
            body="Caso sintético.",
        )
        valid_line = json.dumps(valid_record).encode("utf-8") + b"\n"
        too_many_cases = valid_line * 501
        too_many_bytes = valid_line + b" " * (2 * 1024 * 1024)

        with tempfile.TemporaryDirectory() as directory:
            for payload in (too_many_cases, too_many_bytes):
                input_path = Path(directory) / "oversized.jsonl"
                output_path = Path(directory) / "oversized-report.json"
                input_path.write_bytes(payload)
                with self.subTest(size=len(payload)), self.assertRaises(CommandError):
                    call_command(
                        "evaluate_golden_set",
                        input=str(input_path),
                        output=str(output_path),
                    )
                self.assertFalse(output_path.exists())

    def test_report_uses_pseudonyms_and_excludes_source_content_and_ids(self):
        records = (
            self._record(
                source_id="source-id-private-281",
                subject="private-subject-marker",
                body="private-body-marker",
            ),
            self._record(
                source_id="another-source-id-private-723",
                subject="another-private-subject",
                body="another-private-body",
                queue="atencion_general",
            ),
        )
        payload = self._jsonl(*records)

        with tempfile.TemporaryDirectory() as directory:
            output_path, report_text = self._run_command(directory, payload)
            report = json.loads(report_text)
            self.assertTrue(output_path.is_file())

        for private_value in (
            "source-id-private-281",
            "another-source-id-private-723",
            "source-sender-private@example.test",
            "source-reply-private@example.test",
            "private-subject-marker",
            "private-body-marker",
            "another-private-subject",
            "another-private-body",
        ):
            self.assertNotIn(private_value, report_text)
        self.assertEqual([case["case_id"] for case in report["cases"]], [
            "case-0001",
            "case-0002",
        ])
        self.assertEqual(
            report["dataset"]["fingerprint_hmac_sha256"],
            hmac.new(
                settings.SECRET_KEY.encode("utf-8"),
                payload,
                "sha256",
            ).hexdigest(),
        )
        self.assertTrue(report["privacy"]["source_ids_in_report"] is False)

    def test_dataset_digest_is_reproducible_across_runs(self):
        payload = self._jsonl(
            self._record(
                source_id="digest-source-id",
                subject="Consulta sin regla",
                body="Texto sintético para el digest.",
            )
        )
        with tempfile.TemporaryDirectory() as first_dir:
            first_path, _ = self._run_command(first_dir, payload)
            first_report = json.loads(first_path.read_text())
        with tempfile.TemporaryDirectory() as second_dir:
            second_path, _ = self._run_command(second_dir, payload)
            second_report = json.loads(second_path.read_text())

        self.assertEqual(
            first_report["dataset"]["fingerprint_hmac_sha256"],
            second_report["dataset"]["fingerprint_hmac_sha256"],
        )
        self.assertEqual(
            first_report["configuration"]["fingerprint_hmac_sha256"],
            second_report["configuration"]["fingerprint_hmac_sha256"],
        )

    @patch(
        "enterprise.management.commands.evaluate_golden_set.OllamaLocalClassifier"
    )
    def test_use_slm_calls_the_classifier_and_reports_no_prompt_or_summary(
        self,
        classifier_class: Mock,
    ):
        classifier_class.return_value.model = "synthetic-test-model"
        classifier_class.return_value.classify.return_value = LocalClassifierOutput(
            queue_slug="atencion_general",
            urgency="baja",
            service_outage=False,
            security_risk="ninguno",
            confidence=90,
            short_summary="private-generated-summary",
        )
        payload = self._jsonl(
            self._record(
                source_id="slm-source-id",
                subject="private-slm-subject DNI sintético 12345678Z",
                body="private-slm-body con teléfono sintético 612345678.",
                queue="atencion_general",
                route="slm_local",
                contains_pii=True,
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            _, report_text = self._run_command(directory, payload, use_slm=True)

        classifier_class.return_value.classify.assert_called_once()
        call_input = classifier_class.return_value.classify.call_args.args[0]
        self.assertEqual(
            call_input.subject,
            "private-slm-subject DNI sintético 12345678Z",
        )
        self.assertEqual(
            call_input.body,
            "private-slm-body con teléfono sintético 612345678.",
        )
        self.assertFalse(hasattr(call_input, "sender"))
        self.assertFalse(hasattr(call_input, "reply_to"))
        self.assertIn('"contiene_pii": true', report_text)
        self.assertIn('"cloud_blocked": true', report_text)
        self.assertNotIn("private-slm-subject", report_text)
        self.assertNotIn("private-slm-body", report_text)
        self.assertNotIn("12345678Z", report_text)
        self.assertNotIn("612345678", report_text)
        self.assertNotIn("private-generated-summary", report_text)

    @patch(
        "enterprise.management.commands.evaluate_golden_set.OllamaLocalClassifier"
    )
    def test_default_mode_does_not_instantiate_or_call_slm(
        self,
        classifier_class: Mock,
    ):
        payload = self._jsonl(
            self._record(
                source_id="no-slm-source-id",
                subject="Consulta sin regla",
                body="Texto sintético no enviado a un modelo.",
            )
        )

        with tempfile.TemporaryDirectory() as directory:
            _, report_text = self._run_command(directory, payload)

        classifier_class.assert_not_called()
        self.assertIn('"enabled": false', report_text)

    def test_existing_output_and_project_output_are_rejected(self):
        record = self._record(
            source_id="safe-output-source",
            subject="Factura",
            body="Caso sintético.",
        )
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "golden.jsonl"
            input_path.write_bytes(self._jsonl(record))
            output_path = Path(directory) / "exists.json"
            output_path.write_text("keep", encoding="utf-8")

            with self.assertRaises(CommandError):
                call_command(
                    "evaluate_golden_set",
                    input=str(input_path),
                    output=str(output_path),
                )
            self.assertEqual(output_path.read_text(encoding="utf-8"), "keep")

            project_output = Path(__file__).resolve().parents[2] / "unsafe-report.json"
            with self.assertRaises(CommandError):
                call_command(
                    "evaluate_golden_set",
                    input=str(input_path),
                    output=str(project_output),
                )

    def test_ambiguous_queue_slug_aliases_fail_before_writing_report(self):
        department = Department.objects.create(
            name="Departamento alternativo",
            slug="departamento-alternativo",
        )
        RoutingQueue.objects.create(
            name="Soporte con alias",
            slug="soporte_tecnico",
            department=department,
        )
        record = self._record(
            source_id="collision-source",
            subject="Consulta sintética",
            body="Caso para validar la colisión.",
            queue="soporte_tecnico",
        )

        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "golden.jsonl"
            output_path = Path(directory) / "report.json"
            input_path.write_bytes(self._jsonl(record))

            with self.assertRaisesMessage(CommandError, "slugs de cola ambiguos"):
                call_command(
                    "evaluate_golden_set",
                    input=str(input_path),
                    output=str(output_path),
                )

            self.assertFalse(output_path.exists())

    @patch("enterprise.management.commands.evaluate_golden_set.os.name", "nt")
    @patch("enterprise.management.commands.evaluate_golden_set.ctypes.WinDLL")
    def test_mapped_network_drive_is_not_treated_as_local(
        self,
        win_dll: Mock,
    ):
        win_dll.return_value.GetDriveTypeW.return_value = 4

        self.assertTrue(_is_network_path(Path("Z:\\reports\\result.json")))
        win_dll.return_value.GetDriveTypeW.assert_called_once_with("Z:\\")


class GoldenSetValidationExtensionTests(SimpleTestCase):
    def test_route_is_optional_and_rejects_unknown_or_non_text_labels(self):
        valid = (
            '{"id":"CASE-1","expected":{"cola_destino":"facturacion",'
            '"urgencia":"baja","corte_servicio":false,"contiene_pii":false,'
            '"riesgo_seguridad":"ninguno"}}'
        )
        with_route = valid.replace(
            '"riesgo_seguridad":"ninguno"}',
            '"riesgo_seguridad":"ninguno","route":"regla_local"}',
        )
        invalid_route = valid.replace(
            '"riesgo_seguridad":"ninguno"}',
            '"riesgo_seguridad":"ninguno","route":[]} ',
        )

        self.assertTrue(validate_golden_jsonl(valid).is_valid)
        self.assertTrue(validate_golden_jsonl(with_route).is_valid)
        self.assertFalse(validate_golden_jsonl(invalid_route).is_valid)
