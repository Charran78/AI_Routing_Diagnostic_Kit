import unittest

from enterprise.services import (
    AuditEntry,
    configuration_fingerprint,
    record_audit,
)


class InMemoryAuditRepository:
    def __init__(self):
        self.entries: list[AuditEntry] = []

    def append(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


class AuditServiceTests(unittest.TestCase):
    def test_configuration_fingerprint_is_stable_and_changes_with_configuration(self):
        original = {"queue_id": 3, "rule_id": 8, "match_value": "factura"}

        fingerprint = configuration_fingerprint(original, "stable-test-key")

        self.assertEqual(
            fingerprint,
            configuration_fingerprint(
                {"match_value": "factura", "rule_id": 8, "queue_id": 3},
                "stable-test-key",
            ),
        )
        self.assertNotEqual(
            fingerprint,
            configuration_fingerprint(
                {**original, "match_value": "soporte"},
                "stable-test-key",
            ),
        )
        self.assertNotEqual(
            fingerprint,
            configuration_fingerprint(original, "other-key"),
        )

    def test_only_allowlisted_metadata_is_added_to_the_ledger(self):
        repository = InMemoryAuditRepository()

        record_audit(
            repository,
            actor="local-admin",
            action="decisión",
            object_type="simulación",
            object_id="event-1",
            snapshot={
                "queue_id": 3,
                "rule_id": 8,
                "configuration_fingerprint": "a" * 64,
                "body": "private email content",
                "email": "person@example.test",
            },
        )

        self.assertEqual(
            repository.entries[0].snapshot,
            {
                "queue_id": 3,
                "rule_id": 8,
                "configuration_fingerprint": "a" * 64,
            },
        )


if __name__ == "__main__":
    unittest.main()
