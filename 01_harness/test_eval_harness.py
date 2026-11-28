import unittest

from eval_harness import validate_result_ids


class ValidateResultIdsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.golden = [{"id": "CASE-001"}, {"id": "CASE-002"}]

    def test_accepts_exactly_matching_ids(self) -> None:
        validate_result_ids(self.golden, [{"id": "CASE-001"}, {"id": "CASE-002"}])

    def test_rejects_results_missing_golden_ids(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing"):
            validate_result_ids(self.golden, [{"id": "CASE-001"}])

    def test_rejects_duplicate_result_ids(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_result_ids(
                self.golden,
                [{"id": "CASE-001"}, {"id": "CASE-001"}, {"id": "CASE-002"}],
            )

    def test_rejects_duplicate_golden_ids(self) -> None:
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_result_ids(
                [{"id": "CASE-001"}, {"id": "CASE-001"}],
                [{"id": "CASE-001"}],
            )

    def test_rejects_unexpected_result_ids(self) -> None:
        with self.assertRaisesRegex(ValueError, "unexpected"):
            validate_result_ids(self.golden, [{"id": "CASE-001"}, {"id": "CASE-999"}])

    def test_rejects_missing_or_empty_ids(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing ID"):
            validate_result_ids(self.golden, [{"id": "CASE-001"}, {}])

    def test_rejects_empty_golden_set(self) -> None:
        with self.assertRaisesRegex(ValueError, "golden set has no records"):
            validate_result_ids([], [])

    def test_rejects_empty_results(self) -> None:
        with self.assertRaisesRegex(ValueError, "results have no records"):
            validate_result_ids(self.golden, [])


if __name__ == "__main__":
    unittest.main()
