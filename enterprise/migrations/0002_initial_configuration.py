from django.db import migrations


def add_initial_configuration(apps, schema_editor):
    Department = apps.get_model("enterprise", "Department")
    RoutingQueue = apps.get_model("enterprise", "RoutingQueue")
    RoutingRule = apps.get_model("enterprise", "RoutingRule")

    customer_care, _ = Department.objects.get_or_create(
        slug="atencion-cliente",
        defaults={
            "name": "Atención al cliente",
            "description": "Consultas generales de clientes.",
        },
    )
    finance, _ = Department.objects.get_or_create(
        slug="administracion",
        defaults={
            "name": "Administración",
            "description": "Facturación y gestión administrativa.",
        },
    )
    technology, _ = Department.objects.get_or_create(
        slug="tecnologia",
        defaults={
            "name": "Tecnología",
            "description": "Soporte técnico e incidencias.",
        },
    )

    billing, _ = RoutingQueue.objects.get_or_create(
        slug="facturacion",
        defaults={"name": "Facturación", "department": finance},
    )
    RoutingQueue.objects.get_or_create(
        slug="atencion-general",
        defaults={"name": "Atención general", "department": customer_care},
    )
    RoutingQueue.objects.get_or_create(
        slug="soporte-tecnico",
        defaults={"name": "Soporte técnico", "department": technology},
    )
    RoutingRule.objects.get_or_create(
        name="Asunto relacionado con facturas",
        queue=billing,
        defaults={
            "match_field": "subject",
            "match_value": "factura",
            "priority": 10,
        },
    )


class Migration(migrations.Migration):
    dependencies = [("enterprise", "0001_initial")]

    operations = [
        migrations.RunPython(add_initial_configuration, migrations.RunPython.noop),
    ]
