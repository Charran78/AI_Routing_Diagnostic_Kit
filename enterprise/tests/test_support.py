from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from enterprise.models import (
    Asset,
    AssetReplacement,
    AssetTimelineEvent,
    AuditEvent,
    CustomerInstallation,
    RoutingQueue,
    SupportCase,
)
from enterprise.services import (
    open_support_case,
    record_asset_intervention,
    replace_asset,
)


class SupportModuleTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.manager = user_model.objects.create_user(
            username="support-manager",
            password="strong-support-password",
        )
        self.reader = user_model.objects.create_user(
            username="support-reader",
            password="strong-reader-password",
        )
        self.denied = user_model.objects.create_user(
            username="support-denied",
            password="strong-denied-password",
        )
        Permission.objects.get(
            content_type__app_label="enterprise",
            codename="manage_support_data",
        ).user_set.add(self.manager)
        Permission.objects.get(
            content_type__app_label="enterprise",
            codename="view_support_data",
        ).user_set.add(self.reader)
        self.installation = CustomerInstallation.objects.create(
            customer_name="Cliente de prueba",
            name="Centro Norte",
            location="Madrid",
        )
        self.asset = Asset.objects.create(
            installation=self.installation,
            asset_tag="ASSET-001",
            name="Router principal",
            manufacturer_model="Modelo R",
            serial_number="SN-001",
        )
        self.queue = RoutingQueue.objects.get(slug="soporte-tecnico")
        self.client.force_login(self.manager)

    def make_case(self, *, asset=None, description="Fallo operativo"):
        return open_support_case(
            case=SupportCase(
                installation=self.installation,
                asset=asset,
                reporter_name="Ana Informante",
                reporter_email="ana@example.test",
                affected_name="Luis Afectado",
                affected_email="luis@example.test",
                summary="Conectividad intermitente",
                description=description,
                queue=self.queue,
            ),
            actor=f"user:{self.manager.pk}",
        )

    def test_permissions_separate_read_from_manage(self):
        cases_url = reverse("incidencias")
        create_url = reverse("incidencia_nueva")

        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(cases_url).status_code, 200)
        self.assertEqual(self.client.get(create_url).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("instalacion_nueva"),
                {"customer_name": "No autorizado", "name": "Sede"},
            ).status_code,
            403,
        )

        self.client.force_login(self.denied)
        self.assertEqual(self.client.get(cases_url).status_code, 403)
        self.assertEqual(
            self.client.post(create_url, {}).status_code,
            403,
        )
        self.assertEqual(SupportCase.objects.count(), 0)

        self.client.logout()
        response = self.client.get(cases_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_manager_can_create_and_query_installations_and_assets(self):
        installation_response = self.client.post(
            reverse("instalacion_nueva"),
            {
                "customer_name": "Cliente Nuevo",
                "name": "Planta Este",
                "location": "Valencia",
            },
        )
        self.assertRedirects(installation_response, reverse("instalaciones"))
        installation = CustomerInstallation.objects.get(name="Planta Este")

        asset_response = self.client.post(
            reverse("activo_nuevo"),
            {
                "installation": installation.pk,
                "asset_tag": "ASSET-002",
                "name": "Servidor",
                "manufacturer_model": "",
                "serial_number": "",
                "status": Asset.Status.IN_SERVICE,
            },
        )
        self.assertRedirects(asset_response, reverse("activos"))
        asset = Asset.objects.get(asset_tag="ASSET-002")
        self.assertContains(
            self.client.get(reverse("instalacion_detalle", args=[installation.pk])),
            "ASSET-002",
        )
        self.assertContains(
            self.client.get(reverse("activo_detalle", args=[asset.pk])),
            "Planta Este",
        )
        registration_event = asset.timeline.get()
        self.assertEqual(
            registration_event.event_type,
            AssetTimelineEvent.EventType.REGISTERED,
        )
        self.assertEqual(registration_event.actor, f"user:{self.manager.pk}")
        self.assertEqual(AuditEvent.objects.filter(object_type="activo").count(), 1)

    def test_open_case_records_utc_received_time_and_distinct_declared_people(self):
        response = self.client.post(
            reverse("incidencia_nueva"),
            {
                "installation": self.installation.pk,
                "asset": self.asset.pk,
                "reporter_name": "Quien informa",
                "reporter_email": "reporter@example.test",
                "affected_name": "Persona afectada",
                "affected_email": "affected@example.test",
                "summary": "Pérdida de servicio",
                "description": "Resumen manual, sin cuerpo completo.",
                "occurred_at": "2026-11-28T10:30",
                "priority": SupportCase.Priority.HIGH,
                "queue": self.queue.pk,
            },
        )

        case = SupportCase.objects.get(summary="Pérdida de servicio")
        self.assertRedirects(
            response,
            reverse("incidencia_detalle", args=[case.pk]),
        )
        self.assertNotEqual(case.reporter_email, case.affected_email)
        self.assertEqual(case.created_by, f"user:{self.manager.pk}")
        self.assertTrue(timezone.is_aware(case.received_at))
        self.assertEqual(case.received_at.utcoffset(), timedelta(0))
        self.assertTrue(timezone.is_aware(case.occurred_at))
        case_event = case.timeline.get()
        self.assertEqual(case_event.actor, f"user:{self.manager.pk}")
        self.assertTrue(timezone.is_aware(case_event.created_at))
        self.assertEqual(case_event.created_at.utcoffset(), timedelta(0))
        self.assertContains(
            self.client.get(reverse("incidencia_detalle", args=[case.pk])),
            "no se infiere del remitente",
        )

    def test_open_case_adds_reference_to_asset_without_copying_case_text(self):
        private_text = "Detalle privado que no debe duplicarse"
        case = self.make_case(asset=self.asset, description=private_text)

        event = AssetTimelineEvent.objects.get(asset=self.asset)
        self.assertEqual(event.case, case)
        self.assertEqual(event.event_type, AssetTimelineEvent.EventType.INCIDENT_REFERENCE)
        self.assertEqual(event.note, f"Incidencia asociada: INC-{case.pk}.")
        self.assertNotIn(private_text, event.note)
        self.assertNotIn(private_text, str(AuditEvent.objects.last().snapshot))
        self.assertEqual(case.timeline.get().note, "Incidencia abierta.")

    def test_sensitive_text_is_redacted_before_persistence_and_not_audited(self):
        secret = "secret-marker-93e1"
        case = self.make_case(
            description=f"Servicio no disponible. password={secret}"
        )

        self.assertIn("password=[REDACTADO]", case.description)
        self.assertNotIn(secret, case.description)
        audit_text = str(
            list(
                AuditEvent.objects.values(
                    "actor",
                    "action",
                    "object_type",
                    "object_id",
                    "snapshot",
                )
            )
        )
        self.assertNotIn(secret, audit_text)
        self.assertNotIn("ana@example.test", audit_text)

    def test_support_post_is_redacted_from_debug_exception_reports(self):
        marker = "sensitive-post-marker-751"
        client = Client(raise_request_exception=False)
        client.force_login(self.manager)

        with patch(
            "enterprise.views.open_support_case",
            side_effect=RuntimeError("forced support failure"),
        ):
            response = client.post(
                reverse("incidencia_nueva"),
                {
                    "installation": self.installation.pk,
                    "asset": self.asset.pk,
                    "reporter_name": "Informante",
                    "reporter_email": "reporter@example.test",
                    "affected_name": "Persona afectada",
                    "affected_email": "affected@example.test",
                    "summary": "Incidencia de prueba",
                    "description": f"Detalle confidencial {marker}",
                    "priority": SupportCase.Priority.MEDIUM,
                    "queue": self.queue.pk,
                },
            )

        self.assertEqual(response.status_code, 500)
        self.assertNotContains(response, marker, status_code=500)

    def test_case_form_redacts_credentials_and_rejects_cross_installation_asset(self):
        other_installation = CustomerInstallation.objects.create(
            customer_name="Otro cliente",
            name="Otra sede",
        )
        other_asset = Asset.objects.create(
            installation=other_installation,
            asset_tag="ASSET-OTHER",
            name="Otro equipo",
        )
        response = self.client.post(
            reverse("incidencia_nueva"),
            {
                "installation": self.installation.pk,
                "asset": other_asset.pk,
                "reporter_name": "Informante",
                "reporter_email": "informante@example.test",
                "affected_name": "Afectada",
                "affected_email": "afectada@example.test",
                "summary": "Incidencia de validación",
                "description": "Texto. api_key=topsecret-marker",
                "priority": SupportCase.Priority.MEDIUM,
                "queue": self.queue.pk,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "debe pertenecer a la instalación")
        self.assertContains(response, "api_key=[REDACTADO]")
        self.assertNotContains(response, "topsecret-marker")
        self.assertFalse(SupportCase.objects.filter(summary="Incidencia de validación").exists())
        self.assertFalse(AuditEvent.objects.filter(object_type="incidencia").exists())

    def test_case_updates_append_redacted_operational_event(self):
        case = self.make_case()
        response = self.client.post(
            reverse("incidencia_actualizar", args=[case.pk]),
            {
                "status": SupportCase.Status.IN_PROGRESS,
                "priority": SupportCase.Priority.CRITICAL,
                "queue": self.queue.pk,
                "note": "Intervención asignada. token=case-secret-marker",
            },
        )

        self.assertRedirects(response, reverse("incidencia_detalle", args=[case.pk]))
        case.refresh_from_db()
        self.assertEqual(case.status, SupportCase.Status.IN_PROGRESS)
        self.assertEqual(case.priority, SupportCase.Priority.CRITICAL)
        event = case.timeline.get(event_type="updated")
        self.assertIn("Estado cambiado: Abierta → En curso.", event.note)
        self.assertIn("Prioridad cambiada: Media → Crítica.", event.note)
        self.assertIn("token=[REDACTADO]", event.note)
        self.assertNotIn("case-secret-marker", event.note)

    def test_asset_intervention_updates_both_timelines_and_status(self):
        case = self.make_case(asset=self.asset)

        response = self.client.post(
            reverse("activo_intervencion", args=[self.asset.pk]),
            {
                "case": case.pk,
                "status": Asset.Status.UNDER_REPAIR,
                "note": "Diagnóstico manual. Bearer intervention-secret",
            },
        )

        self.assertRedirects(response, reverse("activo_detalle", args=[self.asset.pk]))
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, Asset.Status.UNDER_REPAIR)
        event = self.asset.timeline.get(
            event_type=AssetTimelineEvent.EventType.INTERVENTION
        )
        self.assertIn("Estado cambiado: En servicio → En reparación.", event.note)
        self.assertIn("[REDACTADO]", event.note)
        self.assertNotIn("intervention-secret", event.note)
        self.assertTrue(case.timeline.filter(event_type="asset_intervention").exists())

    def test_asset_replacement_is_linked_and_creates_both_asset_histories(self):
        case = self.make_case(asset=self.asset)

        response = self.client.post(
            reverse("activo_sustituir", args=[self.asset.pk]),
            {
                "case": case.pk,
                "asset_tag": "ASSET-NEW",
                "name": "Router de sustitución",
                "manufacturer_model": "Modelo S",
                "serial_number": "SN-NEW",
                "note": "Sustitución autorizada.",
            },
        )

        self.assertRedirects(
            response,
            reverse("activo_detalle", args=[self.asset.pk]),
        )
        self.asset.refresh_from_db()
        new_asset = Asset.objects.get(asset_tag="ASSET-NEW")
        replacement = AssetReplacement.objects.get()
        self.assertEqual(self.asset.status, Asset.Status.REPLACED)
        self.assertEqual(new_asset.status, Asset.Status.IN_SERVICE)
        self.assertEqual(
            (replacement.old_asset, replacement.new_asset, replacement.case),
            (self.asset, new_asset, case),
        )
        old_event = self.asset.timeline.get(
            event_type=AssetTimelineEvent.EventType.REPLACED
        )
        new_event = new_asset.timeline.get(
            event_type=AssetTimelineEvent.EventType.REPLACEMENT_RECEIVED
        )
        self.assertEqual(old_event.related_asset, new_asset)
        self.assertEqual(new_event.related_asset, self.asset)
        self.assertEqual(old_event.case, case)
        self.assertEqual(new_event.case, case)
        case_event = case.timeline.get(event_type="asset_replaced")
        self.assertIn("ASSET-001", case_event.note)
        self.assertIn("ASSET-NEW", case_event.note)
        self.assertIn("Sustitución autorizada.", case_event.note)
        audit_event = AuditEvent.objects.get(action="sustituir")
        self.assertEqual(audit_event.object_type, "sustitucion")
        self.assertEqual(audit_event.object_id, str(replacement.pk))

    def test_failed_asset_replacement_rolls_back_all_related_writes(self):
        case = self.make_case(asset=self.asset)
        prior_case_events = case.timeline.count()
        prior_asset_events = self.asset.timeline.count()
        prior_audit_events = AuditEvent.objects.count()

        with patch(
            "enterprise.services._record_support_audit",
            side_effect=RuntimeError("audit backend unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "audit backend unavailable"):
                replace_asset(
                    old_asset_id=self.asset.pk,
                    case_id=case.pk,
                    asset_tag="ASSET-NEW-ROLLBACK",
                    name="Replacement rollback",
                    manufacturer_model="",
                    serial_number="",
                    note="",
                    actor=f"user:{self.manager.pk}",
                )

        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, Asset.Status.IN_SERVICE)
        self.assertEqual(Asset.objects.count(), 1)
        self.assertEqual(AssetReplacement.objects.count(), 0)
        self.assertEqual(case.timeline.count(), prior_case_events)
        self.assertEqual(self.asset.timeline.count(), prior_asset_events)
        self.assertEqual(AuditEvent.objects.count(), prior_audit_events)

    def test_duplicate_asset_tag_is_rejected_before_replacement(self):
        case = self.make_case(asset=self.asset)
        prior_case_events = case.timeline.count()
        prior_asset_events = self.asset.timeline.count()
        prior_audit_events = AuditEvent.objects.count()
        with self.assertRaises(ValidationError):
            replace_asset(
                old_asset_id=self.asset.pk,
                case_id=case.pk,
                asset_tag=self.asset.asset_tag,
                name="Duplicate tag",
                manufacturer_model="",
                serial_number="",
                note="",
                actor=f"user:{self.manager.pk}",
            )

        self.asset.refresh_from_db()
        self.assertEqual(self.asset.status, Asset.Status.IN_SERVICE)
        self.assertEqual(Asset.objects.count(), 1)
        self.assertEqual(AssetReplacement.objects.count(), 0)
        self.assertEqual(case.timeline.count(), prior_case_events)
        self.assertEqual(self.asset.timeline.count(), prior_asset_events)
        self.assertEqual(AuditEvent.objects.count(), prior_audit_events)

    def test_timeline_and_replacement_records_are_append_only(self):
        case = self.make_case(asset=self.asset)
        case_event = case.timeline.get()
        asset_event = self.asset.timeline.get()
        replacement = replace_asset(
            old_asset_id=self.asset.pk,
            case_id=case.pk,
            asset_tag="ASSET-APPEND",
            name="Replacement",
            manufacturer_model="",
            serial_number="",
            note="",
            actor=f"user:{self.manager.pk}",
        )
        events = (case_event, asset_event, self.asset.timeline.last(), replacement)

        for event in events:
            with self.subTest(event=type(event).__name__):
                with self.assertRaises(TypeError):
                    event.delete()
                with self.assertRaises(TypeError):
                    type(event).objects.filter(pk=event.pk).delete()
                with self.assertRaises(TypeError):
                    type(event).objects.filter(pk=event.pk).update(actor="changed")
                event.actor = "changed"
                with self.assertRaises(TypeError):
                    event.save()

    def test_support_posts_enforce_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.manager)
        url = reverse("instalacion_nueva")
        payload = {
            "customer_name": "CSRF",
            "name": "Sede",
            "location": "",
        }

        self.assertEqual(client.get(url).status_code, 200)
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(url, payload).status_code, 403)
        self.assertEqual(
            client.post(url, payload, HTTP_X_CSRFTOKEN=token).status_code,
            302,
        )


class AssetInterventionServiceTests(TestCase):
    def test_rejects_an_incident_unrelated_to_the_asset_without_writes(self):
        first_installation = CustomerInstallation.objects.create(
            customer_name="Cliente Uno",
            name="Sede Uno",
        )
        second_installation = CustomerInstallation.objects.create(
            customer_name="Cliente Dos",
            name="Sede Dos",
        )
        asset = Asset.objects.create(
            installation=first_installation,
            asset_tag="ASSET-CASE-CHECK",
            name="Equipo",
        )
        queue = RoutingQueue.objects.get(slug="soporte-tecnico")
        case = SupportCase.objects.create(
            installation=second_installation,
            reporter_name="Reporta",
            reporter_email="reporta@example.test",
            affected_name="Afectado",
            affected_email="afectado@example.test",
            summary="No relacionado",
            description="Descripción manual.",
            queue=queue,
            created_by="user:1",
        )

        with self.assertRaises(ValueError):
            record_asset_intervention(
                asset_id=asset.pk,
                case_id=case.pk,
                status=Asset.Status.UNDER_REPAIR,
                note="Intervención",
                actor="user:1",
            )

        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.IN_SERVICE)
        self.assertEqual(asset.timeline.count(), 0)
        self.assertEqual(case.timeline.count(), 0)
