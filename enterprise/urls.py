from django.contrib.auth import views as auth_views
from django.urls import path
from django.views.generic import RedirectView

from enterprise import views


urlpatterns = [
    path("", RedirectView.as_view(pattern_name="inicio", permanent=False)),
    path(
        "acceso/",
        auth_views.LoginView.as_view(template_name="enterprise/login.html"),
        name="login",
    ),
    path("salir/", auth_views.LogoutView.as_view(), name="logout"),
    path("inicio/", views.HomeView.as_view(), name="inicio"),
    path(
        "soporte/instalaciones/",
        views.InstallationListView.as_view(),
        name="instalaciones",
    ),
    path(
        "soporte/instalaciones/nueva/",
        views.InstallationCreateView.as_view(),
        name="instalacion_nueva",
    ),
    path(
        "soporte/instalaciones/<int:pk>/",
        views.InstallationDetailView.as_view(),
        name="instalacion_detalle",
    ),
    path("soporte/activos/", views.AssetListView.as_view(), name="activos"),
    path("soporte/activos/nuevo/", views.AssetCreateView.as_view(), name="activo_nuevo"),
    path(
        "soporte/activos/<int:pk>/",
        views.AssetDetailView.as_view(),
        name="activo_detalle",
    ),
    path(
        "soporte/activos/<int:pk>/intervencion/",
        views.AssetInterventionView.as_view(),
        name="activo_intervencion",
    ),
    path(
        "soporte/activos/<int:pk>/sustituir/",
        views.AssetReplacementView.as_view(),
        name="activo_sustituir",
    ),
    path("soporte/incidencias/", views.SupportCaseListView.as_view(), name="incidencias"),
    path(
        "soporte/incidencias/nueva/",
        views.SupportCaseCreateView.as_view(),
        name="incidencia_nueva",
    ),
    path(
        "soporte/incidencias/<int:pk>/",
        views.SupportCaseDetailView.as_view(),
        name="incidencia_detalle",
    ),
    path(
        "soporte/incidencias/<int:pk>/actualizar/",
        views.SupportCaseUpdateView.as_view(),
        name="incidencia_actualizar",
    ),
    path("departamentos/", views.DepartmentListView.as_view(), name="departamentos"),
    path(
        "departamentos/nuevo/",
        views.DepartmentCreateView.as_view(),
        name="departamento_nuevo",
    ),
    path(
        "departamentos/<int:pk>/editar/",
        views.DepartmentUpdateView.as_view(),
        name="departamento_editar",
    ),
    path("colas/", views.QueueListView.as_view(), name="colas"),
    path("colas/nueva/", views.QueueCreateView.as_view(), name="cola_nueva"),
    path("colas/<int:pk>/editar/", views.QueueUpdateView.as_view(), name="cola_editar"),
    path("reglas/", views.RuleListView.as_view(), name="reglas"),
    path("reglas/nueva/", views.RuleCreateView.as_view(), name="regla_nueva"),
    path(
        "reglas/<int:pk>/editar/",
        views.RuleUpdateView.as_view(),
        name="regla_editar",
    ),
    path("simulacion/", views.DecisionView.as_view(), name="simulacion"),
    path("golden-set/", views.GoldenSetView.as_view(), name="golden_set"),
    path("auditoria/", views.AuditListView.as_view(), name="auditoria"),
    path("boveda/", views.SecretVaultView.as_view(), name="boveda"),
]
