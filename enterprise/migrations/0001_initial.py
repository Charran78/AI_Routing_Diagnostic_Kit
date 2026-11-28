import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Department",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100, unique=True, verbose_name="nombre")),
                ("slug", models.SlugField(max_length=100, unique=True, verbose_name="identificador")),
                ("description", models.CharField(blank=True, max_length=240, verbose_name="descripción")),
                ("active", models.BooleanField(default=True, verbose_name="activo")),
            ],
            options={
                "verbose_name": "departamento",
                "verbose_name_plural": "departamentos",
                "ordering": ("name",),
            },
        ),
        migrations.CreateModel(
            name="RoutingQueue",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100, verbose_name="nombre")),
                ("slug", models.SlugField(max_length=100, unique=True, verbose_name="identificador")),
                ("email_destination", models.EmailField(blank=True, max_length=254, verbose_name="destino de correo")),
                ("active", models.BooleanField(default=True, verbose_name="activa")),
                (
                    "department",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="queues",
                        to="enterprise.department",
                        verbose_name="departamento",
                    ),
                ),
            ],
            options={
                "verbose_name": "cola",
                "verbose_name_plural": "colas",
                "ordering": ("department__name", "name"),
            },
        ),
        migrations.CreateModel(
            name="RoutingRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100, verbose_name="nombre")),
                (
                    "match_field",
                    models.CharField(
                        choices=[
                            ("subject", "Asunto"),
                            ("sender", "Remitente"),
                            ("body", "Contenido (se evalúa sin guardar)"),
                        ],
                        default="subject",
                        max_length=12,
                        verbose_name="campo",
                    ),
                ),
                ("match_value", models.CharField(max_length=100, verbose_name="contiene")),
                ("priority", models.PositiveIntegerField(default=100, verbose_name="prioridad (menor primero)")),
                ("active", models.BooleanField(default=True, verbose_name="activa")),
                (
                    "queue",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="rules",
                        to="enterprise.routingqueue",
                        verbose_name="cola de destino",
                    ),
                ),
            ],
            options={
                "verbose_name": "regla",
                "verbose_name_plural": "reglas",
                "ordering": ("priority", "id"),
            },
        ),
        migrations.CreateModel(
            name="AuditEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("actor", models.CharField(max_length=150, verbose_name="actor")),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True, verbose_name="fecha")),
                ("action", models.CharField(max_length=40, verbose_name="acción")),
                ("object_type", models.CharField(max_length=40, verbose_name="tipo de objeto")),
                ("object_id", models.CharField(max_length=80, verbose_name="identificador de objeto")),
                ("snapshot", models.JSONField(default=dict, verbose_name="snapshot redactado")),
            ],
            options={
                "verbose_name": "evento de auditoría",
                "verbose_name_plural": "eventos de auditoría",
                "ordering": ("-created_at", "-id"),
            },
        ),
    ]
